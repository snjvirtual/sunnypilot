"""
snjvirtual C3XL: where the car is on the route, held there through GPS noise, and what the route says lies ahead.

Upstream navd places the car with each raw GPS fix and calls it off the route after 3 s more than 25 m from the current
step. In a city canyon, beside a parallel road or in a tunnel that re-routes for nothing, and a GPS jump onto the frontage
road changes the speed limit from 100 to 50 km/h in a second. Here the car is *followed* along the route:

  * progress (metres along the route) is predicted with the wheel speed (carState.vEgo) every update and only nudged
    toward each GPS fix, by how good that fix is (its horizontalAccuracy); a fix is searched for only near the predicted
    progress, so it cannot jump to another part of the route or to a road beside it
  * the car's heading is the GPS bearing at speed, carried through gaps by the yaw rate (deviceMotion's gyro, else the steering
    wheel angle through a bicycle model)
  * off the route = the fix stays well clear of the route (beyond 2.5x its accuracy, at least 25 m) *and* the heading leaves
    the route's bearing, for seconds and tens of metres. On a motorway that is accepted only near a junction where the
    route can be left (an exit, a fork): elsewhere the car can only be on the motorway, so a far-off fix is GPS error (it
    takes 20 s of strong evidence to override that, for a route that is plainly wrong)
  * no usable GPS (a tunnel, an underpass, a car park; and always inside a tunnel the route itself marks): dead reckoning
    along the route with the wheel speed; nothing is
    re-routed, and when the GPS comes back it is matched in a window that has grown with the blind distance; its first
    seconds don't count as evidence of leaving the route (fixes are poor right out of a tunnel)

RouteModel also gives what the route knows ahead: the speed limit (Mapbox's maxspeed annotation, per segment; on an exit
ramp with none, the limit of the road the ramp leads to), the speed each curve and ramp allows (lateral acceleration), the
next maneuver, the motorway and tunnel stretches. Pure maths: tested off the device.
"""
import math
from dataclasses import dataclass

import numpy as np

from openpilot.selfdrive.navigation.route import cumulative_distance, local_meters, nearest_segment

KPH = 1 / 3.6
MPH = 0.44704

# matching
GPS_USABLE_ACCURACY = 50.0  # m: a worse fix is no fix (dead reckoning)
GPS_MAX_AGE = 2.0  # s
WINDOW_BEHIND, WINDOW_AHEAD = 30.0, 50.0  # m around the predicted progress where a fix is looked for (+ its accuracy)
REACQUIRE_GROWTH = 0.15  # the window grows by this share of the distance driven blind
REACQUIRE_SETTLE_S = 5.0  # after a gap, fixes this fresh are matched but not taken as evidence of leaving the route
MIN_OFF_LATERAL = 25.0  # m
OFF_ACCURACY_FACTOR = 2.5
MAX_OFF_LATERAL = 120.0
HEADING_OFF_DEG = 25.0  # the heading leaves the route's bearing by this much
WRONG_WAY_DEG = 150.0
OFF_EVIDENCE_S = 3.0
OFF_MIN_DISTANCE = 40.0  # m driven while off
WRONG_WAY_S = 5.0
MOTORWAY_OFF_EVIDENCE_S = 20.0  # away from any junction on a motorway: only a long, strong signal
JUNCTION_BEFORE, JUNCTION_AFTER = 100.0, 600.0  # m: leaving the motorway is plausible from just before a junction to this far after it
MIN_MOVING_SPEED = 2.0  # m/s
HEADING_GPS_GAIN = 0.5
HEADING_MIN_GPS_SPEED = 4.0

# ahead of the car
CURVE_STEP = 10.0  # m between samples of the route for its curvature
CURVE_WINDOW = 3  # samples on each side: the turn over +-30 m
CURVE_A_LAT = 2.0  # m/s^2: the curve speed (mapd's turn speed uses about the same)
CURVE_MIN_V = 20 * KPH
CURVE_MAX_V = 40.0  # m/s: faster than this is no target at all
RAMP_ENTRY_V = 70 * KPH  # at the start of an exit ramp, unless its own limit is lower
RAMP_TYPES = ("off ramp",)
LIMIT_FILL_MAX = 3000.0  # m: how far past an exit ramp to look for the limit of the road it leads to
RAMP_STEP_TYPES = ("off ramp", "on ramp")  # spiral ramps: a gentler curve speed
RAMP_A_LAT = 1.6  # m/s^2: with the default curve limit (CURVE_A_LAT) a ramp takes 0.8 of it; Settings > Steering > Ramp Speed sets the share
END_OF_ROAD_V = 20 * KPH  # a T-junction or dead end on the route: down to this (the planner's floor); a full stop is the model's
SIGHT_MAX = 150.0  # m: a junction this far along a straight approach is in view
SIGHT_TURN_DEG = 30.0  # the road turning this much before a junction hides it
SIGHT_DECEL = 2.5  # m/s^2: slow enough to stop from where it comes into view (a queue or a red light just round the corner)
TURN_TYPES = ("turn", "end of road")
EXIT_TYPES = ("off ramp", "fork", "on ramp")  # leaving the road for a ramp, a fork, or taking the ramp onto a motorway
MERGE_TYPE = "merge"
TURN_MODIFIERS = ("left", "right", "sharp left", "sharp right")
NONE_DISTANCE = 10000.0  # "none" in navRouteSP's distances


def maxspeed_ms(entry) -> float:
  """A Mapbox maxspeed annotation entry ({"speed": 100, "unit": "km/h"}, {"unknown": true}, {"none": true}) in m/s; nan when not a
  number (unknown, or no limit at all)."""
  if not isinstance(entry, dict) or not isinstance(entry.get("speed"), (int, float)) or entry["speed"] <= 0:
    return math.nan
  return float(entry["speed"]) * (MPH if entry.get("unit") == "mph" else KPH)


def angle_diff(a: float, b: float) -> float:
  """|a - b| in degrees, 0..180."""
  return abs((a - b + 180.0) % 360.0 - 180.0)


def _float(value) -> float:
  return float(value) if isinstance(value, (int, float)) else math.nan


def branch_sides(inter: dict) -> tuple[bool, bool]:
  """(a road the car may take leaves to the left, ... to the right) at a Mapbox intersection, relative to the direction the route
  arrives from (its `in` bearing, reversed). The departure point (no `in`) has none."""
  bearings, entries, came_in = inter.get('bearings') or [], inter.get('entry') or [], inter.get('in')
  if not isinstance(came_in, int) or not 0 <= came_in < len(bearings) or len(entries) != len(bearings):
    return False, False
  travel = (bearings[came_in] + 180.0) % 360.0
  left = right = False
  for i, (b, enterable) in enumerate(zip(bearings, entries, strict=True)):
    if i == came_in or not enterable:
      continue
    rel = (b - travel + 540.0) % 360.0 - 180.0
    left |= -150.0 <= rel <= -30.0
    right |= 30.0 <= rel <= 150.0
  return left, right


def leg_steps(legs) -> list:
  """The steps of all legs in driving order, dropping the "arrive" step that ends each leg but the last (as navd follows them)."""
  steps = []
  for index, leg in enumerate(legs):
    leg_steps_ = list(leg['steps'])
    if index != len(legs) - 1 and leg_steps_ and leg_steps_[-1].get('maneuver', {}).get('type') == 'arrive':
      leg_steps_ = leg_steps_[:-1]
    steps.extend(leg_steps_)
  return steps


@dataclass
class StepInfo:
  start: float  # m along the route
  end: float
  maneuver_type: str
  modifier: str
  motorway: bool
  name: str
  duration: float
  bearing_before: float = math.nan  # Mapbox's maneuver bearings (deg)
  bearing_after: float = math.nan


@dataclass
class GpsFix:
  latitude: float
  longitude: float
  accuracy: float  # m
  bearing: float  # deg
  speed: float  # m/s
  age: float  # s since it arrived


@dataclass
class MatchResult:
  progress: float
  on_route: bool
  dead_reckoning: bool
  lateral: float
  off_confidence: float
  latitude: float
  longitude: float
  bearing: float
  motorway: bool
  tunnel: bool
  settling: bool


class RouteModel:
  def __init__(self, points, seg_limits=None, steps: list[StepInfo] | None = None, junctions=(), tunnels=()):
    self.points = np.asarray(points, dtype=np.float64).reshape((-1, 2))  # (longitude, latitude)
    if len(self.points) < 2:
      raise ValueError("a route needs two points")
    self.origin = self.points[0]
    self.xy = local_meters(self.points, self.origin)
    self.s = cumulative_distance(self.points)
    self.length = float(self.s[-1])
    n = len(self.points) - 1
    self.seg_limit = np.full(n, np.nan) if seg_limits is None else np.asarray(seg_limits, dtype=np.float64)
    if len(self.seg_limit) != n:
      self.seg_limit = np.full(n, np.nan)
    self.steps = steps or [StepInfo(0.0, self.length, "", "", False, "", 0.0)]
    self.junctions = np.sort(np.asarray(list(junctions), dtype=np.float64))
    self.tunnels = list(tunnels)
    self.branches: list[tuple[float, bool, bool]] = []  # (s, a road leaves to the left, ... to the right)
    self.signals = np.empty(0)
    self.stop_signs = np.empty(0)
    self._fill_ramp_limits()

  # ------------------------------------------------------------------ building from Mapbox

  @classmethod
  def from_legs(cls, legs) -> "RouteModel":
    """The route of a Mapbox Directions answer (its legs, with steps, intersections and the maxspeed annotation). The steps are
    those navd follows (leg_steps), in the same order, so a step index means the same in both."""
    points: list[tuple[float, float]] = []
    limits: list[float] = []
    infos: list[StepInfo] = []
    step_ranges: list[tuple[int, int, dict]] = []
    junction_locations: list[tuple[int, int, tuple[float, float]]] = []
    tunnel_locations: list[tuple[int, int, tuple[float, float]]] = []
    all_locations: list[tuple[int, int, tuple[float, float]]] = []  # every intersection: where a tunnel stretch ends
    branch_locations: list[tuple[int, int, tuple[float, float], bool, bool]] = []
    signal_locations: list[tuple[int, int, tuple[float, float]]] = []
    stop_locations: list[tuple[int, int, tuple[float, float]]] = []

    for leg_index, leg in enumerate(legs):
      leg_start = max(len(points) - 1, 0)
      kept = leg_steps([leg]) if leg_index == len(legs) - 1 else leg_steps([leg, {'steps': []}])
      for step in kept:
        coords = [tuple(map(float, c)) for c in (step.get('geometry') or {}).get('coordinates') or []]
        start = max(len(points) - 1, 0)
        while coords and points and coords[0] == points[-1]:
          coords = coords[1:]
        points.extend(coords)
        end = max(len(points) - 1, 0)
        step_ranges.append((start, end, step))
        motorway = False
        for k, inter in enumerate(step.get('intersections') or []):
          classes = inter.get('classes') or []
          if k == 0 and 'motorway' in classes:
            motorway = True
          location = inter.get('location')
          if not location:
            continue
          all_locations.append((start, end, tuple(location)))
          entries = inter.get('entry')
          exits = sum(1 for e in entries if e) if entries else len(inter.get('bearings') or []) - 1
          if exits >= 2:
            junction_locations.append((start, end, tuple(location)))
          if 'tunnel' in classes:
            tunnel_locations.append((start, end, tuple(location)))
          left, right = branch_sides(inter)
          if left or right:
            branch_locations.append((start, end, tuple(location), left, right))
          if inter.get('traffic_signal'):
            signal_locations.append((start, end, tuple(location)))
          if inter.get('stop_sign'):
            stop_locations.append((start, end, tuple(location)))
        maneuver = step.get('maneuver') or {}
        infos.append(StepInfo(0.0, 0.0, maneuver.get('type') or '', maneuver.get('modifier') or '', motorway, step.get('name') or '',
                              float(step.get('duration') or 0.0), _float(maneuver.get('bearing_before')),
                              _float(maneuver.get('bearing_after'))))
      leg_end = len(points) - 1
      annotation = (leg.get('annotation') or {}).get('maxspeed') or []
      segments = leg_end - leg_start
      values = [maxspeed_ms(e) for e in annotation] if len(annotation) == segments else [math.nan] * segments
      limits.extend(values)

    if len(points) < 2:
      raise ValueError("no route geometry")
    model = cls.__new__(cls)
    model.points = np.asarray(points, dtype=np.float64)
    model.origin = model.points[0]
    model.xy = local_meters(model.points, model.origin)
    model.s = cumulative_distance(model.points)
    model.length = float(model.s[-1])
    n = len(model.points) - 1
    model.seg_limit = np.asarray(limits, dtype=np.float64) if len(limits) == n else np.full(n, np.nan)
    for info, (start, end, _) in zip(infos, step_ranges, strict=True):
      info.start, info.end = float(model.s[start]), float(model.s[end])
    model.steps = infos

    def s_of(start, end, location):
      p = local_meters(location, model.origin)
      lo, hi = start, max(end, start + 1)
      d = np.linalg.norm(model.xy[lo:hi + 1] - p, axis=1)
      return float(model.s[lo + int(d.argmin())])
    model.junctions = np.sort(np.array([s_of(*j) for j in junction_locations] + [i.start for i in infos[1:]], dtype=np.float64))
    tunnels = []
    for start, end, location in tunnel_locations:  # a tunnel runs from its intersection to the next intersection or step end
      s0 = s_of(start, end, location)
      later = [s for s in (s_of(a, b, loc) for a, b, loc in all_locations if a == start) if s > s0 + 1]
      tunnels.append((s0, min(later) if later else float(model.s[end])))
    model.tunnels = tunnels
    model.branches = sorted((s_of(a, b, loc), left, right) for a, b, loc, left, right in branch_locations)
    model.signals = np.sort(np.array([s_of(*x) for x in signal_locations], dtype=np.float64))
    model.stop_signs = np.sort(np.array([s_of(*x) for x in stop_locations], dtype=np.float64))
    model._fill_ramp_limits()
    return model

  def _fill_ramp_limits(self) -> None:
    """An exit ramp Mapbox has no limit for takes the limit of the road it leads to (the first one known after it)."""
    seg_mid = (self.s[:-1] + self.s[1:]) / 2
    for step in self.steps:
      if step.maneuver_type not in RAMP_TYPES:
        continue
      on_ramp = (seg_mid >= step.start) & (seg_mid < step.end)
      if not on_ramp.any() or not np.isnan(self.seg_limit[on_ramp]).any():
        continue
      after = np.flatnonzero((seg_mid >= step.end) & (seg_mid < step.end + LIMIT_FILL_MAX) & ~np.isnan(self.seg_limit))
      if len(after):
        fill = self.seg_limit[after[0]]
        self.seg_limit[on_ramp & np.isnan(self.seg_limit)] = fill

  # ------------------------------------------------------------------ queries

  def segment_at(self, s: float) -> int:
    return int(np.clip(np.searchsorted(self.s, s, side='right') - 1, 0, len(self.s) - 2))

  def pose(self, s: float) -> tuple[float, float, float]:
    """(longitude, latitude, bearing) on the route at s; the bearing is that of the +-20 m chord."""
    ends = np.clip([s - 20.0, s, s + 20.0], 0, self.length)
    (lon0, lon, lon1), (lat0, lat, lat1) = (np.interp(ends, self.s, self.points[:, axis]) for axis in (0, 1))
    if lon0 == lon1 and lat0 == lat1:
      i = self.segment_at(s)
      (lon0, lat0), (lon1, lat1) = self.points[i], self.points[i + 1]
    bearing = math.degrees(math.atan2((lon1 - lon0) * math.cos(math.radians(lat0)), lat1 - lat0)) % 360
    return float(lon), float(lat), float(bearing)

  def locate(self, longitude: float, latitude: float, s_lo: float = -math.inf, s_hi: float = math.inf) -> tuple[float, float]:
    """(s, distance from the route) of the nearest spot on the route between s_lo and s_hi."""
    near = np.flatnonzero((self.s[1:] >= s_lo) & (self.s[:-1] <= s_hi))
    if not len(near):
      near = np.arange(len(self.s) - 1)
    p = local_meters([longitude, latitude], self.origin)
    seg, t, d = nearest_segment(self.xy[near], self.xy[near + 1], p)
    i = near[seg]
    return float(self.s[i] + t * (self.s[i + 1] - self.s[i])), d

  def step_at(self, s: float) -> int:
    for i, step in enumerate(self.steps):
      if s < step.end:
        return i
    return len(self.steps) - 1

  def motorway_at(self, s: float) -> bool:
    return self.steps[self.step_at(s)].motorway

  def junction_near(self, s: float, before: float = JUNCTION_BEFORE, after: float = JUNCTION_AFTER) -> bool:
    """A junction (an exit, a fork, any maneuver) from `before` m ahead of s to `after` m behind it."""
    if not len(self.junctions):
      return False
    return bool(((self.junctions >= s - after) & (self.junctions <= s + before)).any())

  def in_tunnel(self, s: float, margin: float = 50.0) -> bool:
    return any(a - margin <= s <= b + margin for a, b in self.tunnels)

  def limit_at(self, s: float) -> float:
    """The route's speed limit at s (m/s), 0 when unknown."""
    v = self.seg_limit[self.segment_at(s)]
    return 0.0 if np.isnan(v) else float(v)

  def next_limit(self, s: float, horizon: float = 3000.0) -> tuple[float, float]:
    """(the next different known limit along the route, metres to where it starts), (0, 0) when none within the horizon."""
    i = self.segment_at(s)
    here = self.seg_limit[i]
    for j in range(i + 1, len(self.seg_limit)):
      start = self.s[j]
      if start - s > horizon:
        break
      v = self.seg_limit[j]
      if not np.isnan(v) and (np.isnan(here) or abs(v - here) > 0.1):
        return float(v), float(start - s)
    return 0.0, 0.0

  def branch_distance(self, s: float, side: str, behind: float = 20.0, ahead: float = 300.0) -> float:
    """Metres to the nearest junction with a road off to `side` ("left"/"right") from `behind` m back to `ahead` m on; NONE_DISTANCE
    when there is none."""
    best = NONE_DISTANCE
    for at, left, right in self.branches:
      if (left if side == "left" else right) and -behind <= at - s <= ahead and abs(at - s) < abs(best):
        best = at - s
    return best

  @staticmethod
  def _next(points: np.ndarray, s: float, behind: float = 10.0) -> float:
    ahead = points[points >= s - behind] - s if len(points) else points
    return float(ahead.min()) if len(ahead) else NONE_DISTANCE

  def signal_distance(self, s: float) -> float:
    """Metres to the next traffic light on the route (Mapbox's traffic_signal), NONE_DISTANCE when it has none ahead."""
    return self._next(self.signals, s)

  def stop_sign_distance(self, s: float) -> float:
    return self._next(self.stop_signs, s)

  def _turns(self, s: float, behind: float, ahead: float) -> list[tuple[float, str, float]]:
    """(signed metres, modifier, angle deg right positive) of the route's left/right turns in range, in route order."""
    found = []
    for step in self.steps:
      if step.maneuver_type in TURN_TYPES and step.modifier in TURN_MODIFIERS and -behind <= step.start - s <= ahead:
        angle = (step.bearing_after - step.bearing_before + 540.0) % 360.0 - 180.0 if not (
          math.isnan(step.bearing_after) or math.isnan(step.bearing_before)) else (90.0 if 'right' in step.modifier else -90.0)
        found.append((step.start - s, step.modifier, angle))
    return found

  def _exits(self, s: float, behind: float, ahead: float) -> list[tuple[float, str]]:
    return [(step.start - s, step.modifier) for step in self.steps
            if step.maneuver_type in EXIT_TYPES and ("left" in step.modifier or "right" in step.modifier)
            and -behind <= step.start - s <= ahead]

  def nearest_turn(self, s: float, behind: float = 50.0, ahead: float = 500.0) -> tuple[float, str, float] | None:
    """(signed metres to it, modifier, angle turned in deg, right positive) of the route's next left/right turn, None. Reported from
    `ahead` m before it (the Turn Signal Assist signals up to 450 m ahead; it was 80 m). A turn just passed (up to 15 m) is kept
    while the next one is still more than 30 m away; with a quick second turn (the other way, a few tens of metres on) that one is
    reported instead, so the signal and the turn desire switch in time."""
    found = self._turns(s, behind, ahead)
    upcoming = min((t for t in found if t[0] >= 0), default=None, key=lambda t: t[0])
    passed = max((t for t in found if t[0] < 0), default=None, key=lambda t: t[0])
    if upcoming is not None and passed is not None and passed[0] >= -15.0 and upcoming[0] > 30.0:
      return passed
    return upcoming or passed

  def following_turn(self, s: float, after: float, ahead: float = 1500.0) -> tuple[float, str, float] | None:
    """The route's left/right turn after the one `after` m from s (the nearest one further on), None."""
    later = [t for t in self._turns(s, 0.0, ahead) if t[0] > after + 1.0]
    return min(later, key=lambda t: t[0]) if later else None

  def nearest_exit(self, s: float, behind: float = 150.0, ahead: float = 600.0, quick_fork: float = 500.0) -> tuple[float, str] | None:
    """(signed metres to it, modifier) of the route's next exit ramp or fork (from `behind` m after it), None. A ramp often forks
    again soon: while the car is still past the first one (negative distance), a second one within `quick_fork` m ahead is reported
    instead, so the signal can switch sides in time."""
    found = self._exits(s, behind, ahead)
    if not found:
      return None
    if found[0][0] < 0:
      for distance, modifier in found[1:]:
        if 0 <= distance <= quick_fork:
          return distance, modifier
    return found[0]

  def nearest_merge(self, s: float, behind: float = 60.0, ahead: float = 600.0) -> tuple[float, str] | None:
    """(signed metres to it, modifier) of the route's next merge onto another road (Mapbox "merge" with a left or right side:
    the end of an on-ramp, a lane that ends), None."""
    found = [(step.start - s, step.modifier) for step in self.steps
             if step.maneuver_type == MERGE_TYPE and ("left" in step.modifier or "right" in step.modifier)
             and -behind <= step.start - s <= ahead]
    upcoming = [m for m in found if m[0] >= 0]
    return min(upcoming) if upcoming else (max(found) if found else None)

  def following_exit(self, s: float, after: float, ahead: float = 1500.0) -> tuple[float, str] | None:
    """The route's exit or fork after the one `after` m from s, None."""
    later = [e for e in self._exits(s, 0.0, ahead) if e[0] > after + 1.0]
    return min(later, key=lambda e: e[0]) if later else None

  def sight_distance(self, at: float) -> float:
    """How far before `at` the road runs straight enough to see it (up to SIGHT_MAX): the road turning more than SIGHT_TURN_DEG
    before a junction means it is round a bend."""
    start = max(0.0, at - SIGHT_MAX)
    if at - start < 2 * CURVE_STEP:
      return at - start
    samples = np.arange(at, start - 1e-6, -CURVE_STEP)[::-1]
    x = np.interp(samples, self.s, self.xy[:, 0])
    y = np.interp(samples, self.s, self.xy[:, 1])
    heading = np.degrees(np.arctan2(np.diff(x), np.diff(y)))
    ref = heading[-1]
    for k in range(len(heading) - 1, -1, -1):
      if angle_diff(heading[k], ref) > SIGHT_TURN_DEG:
        return float(at - samples[k + 1])
    return float(at - samples[0])

  def curve_targets(self, s: float, horizon: float = 2000.0, a_lat: float = CURVE_A_LAT,
                    ramp_factor: float = RAMP_A_LAT / CURVE_A_LAT) -> list[tuple[float, float]]:
    """(metres ahead, speed m/s) the route's curves allow, and the entry of each exit ramp: the low points only, nearest first.
    a_lat: the sideways acceleration curves may use; spiral ramps use ramp_factor of it."""
    end = min(self.length, s + horizon)
    if end - s < 3 * CURVE_STEP:
      return []
    start = max(0.0, s - CURVE_WINDOW * CURVE_STEP)
    samples = np.arange(start, end + 1e-6, CURVE_STEP)
    x = np.interp(samples, self.s, self.xy[:, 0])
    y = np.interp(samples, self.s, self.xy[:, 1])
    heading = np.unwrap(np.arctan2(np.diff(y), np.diff(x)))  # per chord
    w = CURVE_WINDOW
    targets: list[tuple[float, float]] = []
    if len(heading) > 2 * w:
      turn = np.abs(heading[2 * w:] - heading[:-2 * w])  # over 2w chords centred on each sample
      curvature = turn / (2 * w * CURVE_STEP)
      at = samples[w:w + len(curvature)] + CURVE_STEP / 2
      on_ramp = np.zeros(len(at), dtype=bool)
      for step in self.steps:
        if step.maneuver_type in RAMP_STEP_TYPES:
          on_ramp |= (at >= step.start) & (at <= step.end)
      v = np.sqrt(np.where(on_ramp, a_lat * ramp_factor, a_lat) / np.maximum(curvature, 1e-6))
      v = np.maximum(v, CURVE_MIN_V)
      for k in range(len(v)):
        if v[k] >= CURVE_MAX_V or at[k] < s:
          continue
        lo, hi = max(0, k - 5), min(len(v), k + 6)
        if v[k] <= v[lo:hi].min() + 1e-9 and (k == 0 or v[k - 1] > v[k] + 1e-6):  # a low point within +-50 m (a plateau's first)
          targets.append((float(at[k] - s), float(v[k])))
    for step in self.steps:
      if step.maneuver_type in RAMP_TYPES and s - 50.0 <= step.start <= end:
        ramp_limit = self.limit_at(step.start + 1.0)
        v_ramp = min(RAMP_ENTRY_V, ramp_limit) if ramp_limit > 0 else RAMP_ENTRY_V
        targets.append((max(0.0, step.start - s), v_ramp))
      if step.maneuver_type == "end of road" and s <= step.start <= end:
        targets.append((step.start - s, END_OF_ROAD_V))  # a T-junction: the route turns where the road ends
    # a traffic light, a stop sign or a T-junction round a bend: slow enough to stop from where it comes into view
    blind = list(self.signals) + list(self.stop_signs) + [st.start for st in self.steps if st.maneuver_type == "end of road"]
    for at in blind:
      if not s < at <= end:
        continue
      sight = self.sight_distance(at)
      if sight >= SIGHT_MAX:
        continue
      v_sight = max(CURVE_MIN_V, math.sqrt(2.0 * SIGHT_DECEL * sight))
      if v_sight < CURVE_MAX_V:
        targets.append((max(0.0, at - sight - s), v_sight))
    targets = [(float(d), float(v)) for d, v in targets]  # numpy numbers (a light round a bend) are refused by capnp
    targets.sort()
    return targets[:32]


class RouteMatcher:
  """Follows the car along one route (a new route: a new matcher)."""

  def __init__(self, model: RouteModel):
    self.model = model
    self.progress: float | None = None
    self.heading: float | None = None
    self.lateral = 0.0
    self.off_evidence = 0.0
    self.off_distance = 0.0
    self.wrong_way = 0.0
    self.off_route = False
    self.dead_reckoning = False
    self.blind_distance = 0.0
    self.settle_left = 0.0
    self.result: MatchResult | None = None

  def _required_evidence(self, s: float) -> float:
    if self.model.motorway_at(s) and not self.model.junction_near(s):
      return MOTORWAY_OFF_EVIDENCE_S
    return OFF_EVIDENCE_S

  def update(self, dt: float, v_ego: float | None, bearing_rate: float | None, gps: GpsFix | None) -> MatchResult:
    """dt: s since the last update. v_ego: wheel speed (m/s), None when the car isn't talking (offroad). bearing_rate: how fast the
    heading turns, rad/s, clockwise (to the right) positive like a compass bearing; None when unknown. gps: the freshest fix, None
    when there is none."""
    model = self.model
    dt = max(0.0, min(dt, 5.0))
    usable = gps is not None and gps.age < GPS_MAX_AGE and 0 < gps.accuracy <= GPS_USABLE_ACCURACY
    speed = v_ego if v_ego is not None else (gps.speed if gps is not None else 0.0)
    speed = max(0.0, speed)

    # heading: the yaw rate carries it, the GPS bearing at speed pulls it back
    if self.heading is not None and bearing_rate is not None:
      self.heading = (self.heading + math.degrees(bearing_rate) * dt) % 360
    if usable and gps.speed >= HEADING_MIN_GPS_SPEED:
      if self.heading is None:
        self.heading = gps.bearing % 360
      else:
        err = (gps.bearing - self.heading + 180) % 360 - 180
        self.heading = (self.heading + HEADING_GPS_GAIN * err) % 360

    # progress: predicted with the speed, then nudged toward the fix
    predicted = None if self.progress is None else min(model.length, self.progress + speed * dt)
    if usable and predicted is not None and model.in_tunnel(predicted, margin=20.0):
      usable = False  # inside a tunnel Mapbox marks on the route: a "fix" there is multipath or the fuser's own guess
    if usable:
      if self.dead_reckoning:  # back from a gap: give the first fixes time to settle
        self.settle_left = REACQUIRE_SETTLE_S if self.blind_distance > 50.0 else 0.0
      if predicted is None:
        measured, lateral = model.locate(gps.longitude, gps.latitude)
      else:
        grow = REACQUIRE_GROWTH * self.blind_distance if self.dead_reckoning else 0.0
        measured, lateral = model.locate(gps.longitude, gps.latitude, predicted - WINDOW_BEHIND - gps.accuracy - grow,
                                         predicted + WINDOW_AHEAD + gps.accuracy + grow)
      self.lateral = lateral
      gate = max(MIN_OFF_LATERAL, OFF_ACCURACY_FACTOR * gps.accuracy)
      if predicted is None:
        self.progress = measured
      elif lateral <= gate:
        gain = float(np.clip(1.0 / (1.0 + (gps.accuracy / 10.0) ** 2), 0.2, 1.0))
        self.progress = predicted + gain * (measured - predicted)
      else:
        self.progress = predicted  # off to the side: keep following, the evidence below decides
      self.dead_reckoning = False
      self.blind_distance = 0.0
    else:
      if predicted is not None:
        self.progress = predicted
      self.dead_reckoning = True
      self.blind_distance += speed * dt
    if self.progress is None:
      self.result = None
      return MatchResult(0.0, False, True, 0.0, 0.0, float(model.points[0][1]), float(model.points[0][0]), 0.0, False, False, False)
    self.progress = float(np.clip(self.progress, 0.0, model.length))
    if usable and self.off_route:
      self._rejoin(gps)

    # off the route?
    lon, lat, route_bearing = model.pose(self.progress)
    required = self._required_evidence(self.progress)
    if usable and self.settle_left <= 0 and speed >= MIN_MOVING_SPEED:
      gate = min(MAX_OFF_LATERAL, max(MIN_OFF_LATERAL, OFF_ACCURACY_FACTOR * gps.accuracy))
      heading_off = self.heading is not None and angle_diff(self.heading, route_bearing) > HEADING_OFF_DEG
      strong = self.lateral > 2 * gate
      if self.lateral > gate and (heading_off or strong):
        if required == MOTORWAY_OFF_EVIDENCE_S and not strong:
          pass  # beside the motorway with no exit near: GPS error, not a diversion
        else:
          self.off_evidence += dt
          self.off_distance += speed * dt
      else:
        self.off_evidence = max(0.0, self.off_evidence - 2 * dt)
        if self.off_evidence == 0.0:
          self.off_distance = 0.0
      if self.heading is not None and angle_diff(self.heading, route_bearing) > WRONG_WAY_DEG and speed > 5.0:
        self.wrong_way += dt
      else:
        self.wrong_way = 0.0
    if usable and self.settle_left > 0:
      self.settle_left = max(0.0, self.settle_left - dt)
    self.off_route = (self.off_evidence >= required and self.off_distance >= OFF_MIN_DISTANCE) or self.wrong_way >= WRONG_WAY_S

    self.result = MatchResult(
      progress=self.progress, on_route=not self.off_route, dead_reckoning=self.dead_reckoning, lateral=self.lateral,
      off_confidence=min(1.0, self.off_evidence / required), latitude=lat, longitude=lon, bearing=route_bearing,
      motorway=model.motorway_at(self.progress), tunnel=model.in_tunnel(self.progress), settling=self.settle_left > 0)
    return self.result


  def _rejoin(self, gps: GpsFix) -> None:
    """Off the route (only lasts while there is no internet for a new one): back on it anywhere, heading its way, counts as on it."""
    measured, lateral = self.model.locate(gps.longitude, gps.latitude)
    _, _, route_bearing = self.model.pose(measured)
    gate = min(MAX_OFF_LATERAL, max(MIN_OFF_LATERAL, OFF_ACCURACY_FACTOR * gps.accuracy))
    if lateral > gate or (self.heading is not None and angle_diff(self.heading, route_bearing) > HEADING_OFF_DEG):
      return
    self.progress, self.lateral = float(measured), lateral
    self.off_evidence = self.off_distance = self.wrong_way = 0.0
    self.off_route = False


def bearing_rate_estimate(gyro_z_down: float | None, steering_deg: float | None, v_ego: float, steer_ratio: float = 15.0,
                          wheelbase: float = 2.7) -> float | None:
  """How fast the car's bearing turns (rad/s, clockwise positive): deviceMotion's angular velocity about the device's z axis (which
  points down, so a right turn is positive, as gps_fuser uses it), else the steering wheel angle (left positive in openpilot)
  through a bicycle model."""
  if gyro_z_down is not None:
    return gyro_z_down
  if steering_deg is not None and v_ego > 0.5:
    return -v_ego * math.tan(math.radians(steering_deg) / steer_ratio) / wheelbase
  return None
