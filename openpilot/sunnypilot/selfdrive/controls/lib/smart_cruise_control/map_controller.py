import json
import math
import platform
import time

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom
from openpilot.common.gps import get_gps_location_service
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.car.cruise import V_CRUISE_UNSET
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD
from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.sunnypilot.navd.helpers import Coordinate
from openpilot.sunnypilot.navd.route_slot import route_curve_targets
from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control import MIN_V

MapState = VisionState = custom.LongitudinalPlanSP.SmartCruiseControl.MapState

ACTIVE_STATES = (MapState.turning, )
ENABLED_STATES = (MapState.enabled, MapState.overriding, *ACTIVE_STATES)

R = 6373000.0  # approximate radius of earth in meters
TO_RADIANS = math.pi / 180
TO_DEGREES = 180 / math.pi
TARGET_JERK = -0.6  # m/s^3 There's some jounce limits that are not consistent so we're fudging this some
TARGET_ACCEL = -1.2  # m/s^2 should match up with the long planner limit
TARGET_OFFSET = 1.0  # seconds - This controls how soon before the curve you reach the target velocity. It also helps
                     # reach the target velocity when inaccuracies in the distance modeling logic would cause overshoot.
                     # The value is multiplied against the target velocity to determine the additional distance. This is
                     # done to keep the distance calculations consistent but results in the offset actually being less
                     # time than specified depending on how much of a speed differential there is between v_ego and the
                     # target velocity.
ROUTE_TARGET_PASSED = 15.0  # m: a route target stays applied until the car is this far past it
NO_TARGET = 100.0  # m/s: what update_calculations leaves when nothing ahead needs slowing for


def velocities_from_param(param: str, params: Params):
  if params is None:
    params = Params()

  json_str = params.get(param)
  if json_str is None:
    return None

  velocities = json.loads(json_str)

  return velocities


def calculate_accel(t, target_jerk, a_ego):
  return a_ego + target_jerk * t


def calculate_velocity(t, target_jerk, a_ego, v_ego):
  return v_ego + a_ego * t + target_jerk/2 * (t ** 2)


def calculate_distance(t, target_jerk, a_ego, v_ego):
  return t * v_ego + a_ego/2 * (t ** 2) + target_jerk/6 * (t ** 3)


# points should be in radians
# output is meters
def distance_to_point(ax, ay, bx, by):
  a = math.sin((bx-ax)/2)*math.sin((bx-ax)/2) + math.cos(ax) * math.cos(bx)*math.sin((by-ay)/2)*math.sin((by-ay)/2)
  c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

  return R * c  # in meters


class SmartCruiseControlMap:
  v_target: float = 0
  a_target: float = 0.
  v_ego: float = 0.
  a_ego: float = 0.
  output_v_target: float = V_CRUISE_UNSET
  output_a_target: float = 0.

  def __init__(self):
    self.params = Params()
    self.mem_params = Params("/dev/shm/params") if platform.system() != "Darwin" else self.params
    self.enabled = self.params.get_bool("SmartCruiseControlMap")
    self.long_enabled = False
    self.long_override = False
    self.is_enabled = False
    self.is_active = False
    self.state = MapState.disabled
    self.v_cruise = 0
    self.target_lat = 0.0
    self.target_lon = 0.0
    self.frame = -1

    self.gps_location_service = get_gps_location_service(self.params)
    self.last_position = Coordinate(0.0, 0.0)
    self.target_velocities = velocities_from_param("MapTargetVelocities", self.mem_params) or []
    # snjvirtual C3XL: mapd follows the road the car is on; the route (navRouteSP) also knows the exit ramp it takes and its curves
    self.mapd_v_target = 0.0
    self.route_v_target = NO_TARGET
    self.route_id: int | None = None
    self.route_latched: dict[float, float] = {}  # where along the route -> speed, applied until passed
    self.offset_kph = c3xl_settings.map_curve_offset_kph()  # Settings > Steering > Map Curve Offset, added to mapd's and the route's speeds

  def get_v_target_from_control(self) -> float:
    if self.is_active:
      return max(self.v_target, MIN_V)

    return V_CRUISE_UNSET

  def get_a_target_from_control(self) -> float:
    return self.a_ego

  def update_params(self):
    if self.frame % int(PARAMS_UPDATE_PERIOD / DT_MDL) == 0:
      self.enabled = self.params.get_bool("SmartCruiseControlMap")
      self.offset_kph = c3xl_settings.map_curve_offset_kph()

  def offset_speed(self, tv: float) -> float:
    """A curve or ramp speed from mapd or the route, raised by the Map Curve Offset setting."""
    return c3xl_settings.offset_curve_speed(tv, self.offset_kph)

  def update_calculations(self, sm: messaging.SubMaster) -> None:
    gps = sm[self.gps_location_service]
    self.last_position = Coordinate(gps.latitude, gps.longitude)
    lat = self.last_position.latitude
    lon = self.last_position.longitude

    self.target_velocities = velocities_from_param("MapTargetVelocities", self.mem_params) or []

    if self.last_position is None or self.target_velocities is None:
      return

    min_dist = 1000
    min_idx = 0
    distances = []

    # find our location in the path
    for i in range(len(self.target_velocities)):
      target_velocity = self.target_velocities[i]
      tlat = target_velocity["latitude"]
      tlon = target_velocity["longitude"]
      d = distance_to_point(lat * TO_RADIANS, lon * TO_RADIANS, tlat * TO_RADIANS, tlon * TO_RADIANS)
      distances.append(d)
      if d < min_dist:
        min_dist = d
        min_idx = i

    # only look at values from our current position forward
    forward_points = self.target_velocities[min_idx:]
    forward_distances = distances[min_idx:]

    # find velocities that we are within the distance we need to adjust for
    valid_velocities = []
    for i in range(len(forward_points)):
      target_velocity = forward_points[i]
      tlat = target_velocity["latitude"]
      tlon = target_velocity["longitude"]
      tv = self.offset_speed(target_velocity["velocity"])
      if tv > self.v_ego:
        continue

      d = forward_distances[i]

      max_d = self.reach_distance(tv)
      if max_d is None:
        continue

      if d < max_d + tv * TARGET_OFFSET:
        valid_velocities.append((float(tv), tlat, tlon))

    # Find the smallest velocity we need to adjust for
    min_v = 100.0
    target_lat = 0.0
    target_lon = 0.0
    for tv, lat, lon in valid_velocities:
      if tv < min_v:
        min_v = tv
        target_lat = lat
        target_lon = lon

    if self.mapd_v_target < min_v and not (self.target_lat == 0 and self.target_lon == 0):
      for i in range(len(forward_points)):
        target_velocity = forward_points[i]
        tlat = target_velocity["latitude"]
        tlon = target_velocity["longitude"]
        tv = self.offset_speed(target_velocity["velocity"])
        if tv > self.v_ego:
          continue

        if tlat == self.target_lat and tlon == self.target_lon and tv == self.mapd_v_target:
          return

      # not found so let's reset
      self.mapd_v_target = 0.0
      self.target_lat = 0.0
      self.target_lon = 0.0

    self.mapd_v_target = min_v
    self.target_lat = target_lat
    self.target_lon = target_lon

  def reach_distance(self, tv: float) -> float | None:
    """How far ahead a target speed tv must be for slowing to it to start now (jerk-limited, then TARGET_ACCEL); None when the
    jerk profile has no solution."""
    a_diff = (self.a_ego - TARGET_ACCEL)
    accel_t = abs(a_diff / TARGET_JERK)
    min_accel_v = calculate_velocity(accel_t, TARGET_JERK, self.a_ego, self.v_ego)

    max_d = 0
    if tv > min_accel_v:
      # calculate time needed based on target jerk
      a = 0.5 * TARGET_JERK
      b = self.a_ego
      c = self.v_ego - tv
      t_a = -1 * ((b**2 - 4 * a * c) ** 0.5 + b) / (2 * a)
      t_b = ((b**2 - 4 * a * c) ** 0.5 - b) / (2 * a)
      if not isinstance(t_a, complex) and t_a > 0:
        t = t_a
      else:
        t = t_b
      if isinstance(t, complex):
        return None

      max_d = max_d + calculate_distance(t, TARGET_JERK, self.a_ego, self.v_ego)
    else:
      t = accel_t
      max_d = calculate_distance(t, TARGET_JERK, self.a_ego, self.v_ego)

      # calculate additional time needed based on target accel
      t = abs((min_accel_v - tv) / TARGET_ACCEL)
      max_d += calculate_distance(t, 0, TARGET_ACCEL, min_accel_v)
    return max_d

  def update_route_targets(self, sm, now: float | None = None) -> None:
    """snjvirtual C3XL: the curves and the exit ramp on the route ahead (navRouteSP, while on the route). A target is applied once
    it is within reach (as mapd's) and then held until the car has passed it, so the car doesn't speed up again on the ramp
    while still slower than its target."""
    route = route_curve_targets(sm, self.v_ego, time.monotonic() if now is None else now)
    if route is None:
      self.route_latched.clear()
      self.route_id = None
      self.route_v_target = NO_TARGET
      return
    route_id, progress, targets = route
    if route_id != self.route_id:
      self.route_latched.clear()
      self.route_id = route_id
    for where, d, tv in targets:
      tv = self.offset_speed(tv)
      key = round(where, -1)  # the same target from one message to the next (10 m)
      if key in self.route_latched or tv > self.v_ego or d < 0:
        continue
      max_d = self.reach_distance(tv)
      if max_d is not None and d < max_d + tv * TARGET_OFFSET:
        self.route_latched[key] = tv
    for key in [k for k in self.route_latched if progress - k > ROUTE_TARGET_PASSED]:
      del self.route_latched[key]
    self.route_v_target = min(self.route_latched.values(), default=NO_TARGET)

  def _update_state_machine(self) -> tuple[bool, bool]:
    # ENABLED, TURNING
    if self.state != MapState.disabled:
      if not self.long_enabled or not self.enabled:
        self.state = MapState.disabled
      elif self.long_override:
        self.state = MapState.overriding

      else:
        # ENABLED
        if self.state == MapState.enabled:
          if self.v_cruise > self.v_target != 0:
            self.state = MapState.turning

        # TURNING
        elif self.state == MapState.turning:
          if self.v_cruise <= self.v_target or self.v_target == 0:
            self.state = MapState.enabled

        # OVERRIDING
        elif self.state == MapState.overriding:
          if not self.long_override:
            if self.v_cruise > self.v_target != 0:
              self.state = MapState.turning
            else:
              self.state = MapState.enabled

    # DISABLED
    elif self.state == MapState.disabled:
      if self.long_enabled and self.enabled:
        if self.long_override:
          self.state = MapState.overriding
        else:
          self.state = MapState.enabled

    enabled = self.state in ENABLED_STATES
    active = self.state in ACTIVE_STATES

    return enabled, active

  def update(self, sm: messaging.SubMaster, long_enabled: bool, long_override: bool, v_ego, a_ego, v_cruise) -> None:
    self.long_enabled = long_enabled
    self.long_override = long_override
    self.v_ego = v_ego
    self.a_ego = a_ego
    self.v_cruise = v_cruise

    self.update_params()
    self.update_calculations(sm)
    self.update_route_targets(sm)
    # the lower of mapd's (the road the car is on) and the route's (where the car is going); 0 from mapd means none yet
    self.v_target = min(self.mapd_v_target if self.mapd_v_target > 0 else NO_TARGET, self.route_v_target)

    self.is_enabled, self.is_active = self._update_state_machine()

    self.output_v_target = self.get_v_target_from_control()
    self.output_a_target = self.get_a_target_from_control()

    self.frame += 1
