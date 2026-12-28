"""
snjvirtual C3XL: has the driving model picked up a stop at a traffic light (or stop line) ahead and decided to stop for it?

The model does not report the colour of a light. What it does report is its plan: modelV2.velocity.x falls to ~0 at
some distance ahead. With no lead car to stop behind, that planned stop is a light or a stop line (upstream's mici
StopPoint uses the same test). So the UI shows:

  AMBER  the car is moving and the plan ends in a stop ahead (approaching a red or amber light)
  RED    the car came to a halt at that stop and the plan still holds it there (waiting at the red light)

RED only follows AMBER, so a car parked or held behind a lead never glows red. Pure logic, no raylib: the UI
(selfdrive/ui/onroad/augmented_road_view.py) draws the glow.
"""
from enum import IntEnum

STOP_SPEED = 1.0  # m/s, planned speed that counts as stopping
RADAR_TO_CAMERA = 1.52  # m, selfdrive/controls/radard.py
STOP_LEAD_MARGIN = 15.0  # m, a lead this close past the stop is what the car is stopping for
APPROACH_RANGE = (3.0, 150.0)  # m, where a planned stop ahead counts as one being approached
SIGNAL_RANGE = 200.0  # snjvirtual C3XL: a traffic light the navigation route knows is this close ahead...
SIGNAL_ON = 0.45  # ...so a planned stop counts sooner (the light is expected there), and further out
MOVING_SPEED = 2.0  # m/s
STANDSTILL_SPEED = 0.5  # m/s
RELEASE_SPEED = 3.0  # m/s, moving off again ends the red hold
FILTER_TAU = 0.3  # s
ON, OFF = 0.6, 0.2  # hysteresis on the filtered "plan ends in a stop"


class StopGlow(IntEnum):
  NONE = 0
  AMBER = 1
  RED = 2


def radar_lead_distances(radar_state) -> list[float]:
  """dRel of radarState's leads that are there. The field is `present` (LeadData has no `status`: reading that raised on
  every onroad frame and crash-looped the UI)."""
  return [float(lead.dRel) for lead in (radar_state.leadOne, radar_state.leadTwo) if lead.present]


def planned_stop_distance(velocity_x, position_x) -> float | None:
  """Distance (m) at which the model's plan has slowed below STOP_SPEED, None when it doesn't stop."""
  vx, px = list(velocity_x), list(position_x)
  if not vx or len(vx) != len(px):
    return None
  for i, v in enumerate(vx):
    if v < STOP_SPEED:
      if i == 0:
        return 0.0
      v0, v1 = vx[i - 1], v
      frac = (v0 - STOP_SPEED) / (v0 - v1) if v0 != v1 else 1.0
      return float(px[i - 1] + frac * (px[i] - px[i - 1]))
  return None


def hysteresis(x: float, state: bool, on: float, off: float) -> bool:
  return x > on or (state and x > off)


class TrafficStopDetector:
  def __init__(self):
    self.planned_d: float | None = None
    self.d = 0.0  # m to the stop, carried forward with the car's speed between model frames
    self.planning = False
    self._planning_f = 0.0
    self.behind_lead = False
    self._lead_f = 0.0
    self.state = StopGlow.NONE

  def _filter(self, value: float, x: float, dt: float) -> float:
    alpha = dt / (FILTER_TAU + dt) if dt > 0 else 1.0
    return value + alpha * (x - value)

  def update(self, dt: float, v_ego: float, model_velocity_x=None, model_position_x=None,
             lead_distances: tuple[float, ...] | list[float] = (), active: bool = True, signal_ahead: float | None = None) -> StopGlow:
    """dt: s since the last call. model_*: the new modelV2 plan, or None when no new model frame arrived.
    lead_distances: dRel of the radar leads that have status. active: onroad and in drive (not parked). signal_ahead: metres to the
    next traffic light on the navigation route, None without one."""
    if not active:
      self.__init__()
      return self.state

    self.d = max(self.d - v_ego * dt, 0.0)
    if model_velocity_x is not None and model_position_x is not None:
      self.planned_d = planned_stop_distance(model_velocity_x, model_position_x)
      if self.planned_d is not None:
        self.d = self.d + 0.3 * (self.planned_d - self.d) if self.state != StopGlow.NONE else self.planned_d

    signal_near = signal_ahead is not None and -20.0 <= signal_ahead <= SIGNAL_RANGE
    self._planning_f = self._filter(self._planning_f, float(self.planned_d is not None), dt)
    self.planning = hysteresis(self._planning_f, self.planning, SIGNAL_ON if signal_near else ON, OFF)
    behind = any(d < self.d + RADAR_TO_CAMERA + STOP_LEAD_MARGIN for d in lead_distances)
    self._lead_f = self._filter(self._lead_f, float(behind), dt)
    self.behind_lead = hysteresis(self._lead_f, self.behind_lead, ON, 0.1)

    stop_ahead = self.planning and not self.behind_lead
    if not stop_ahead:
      self.state = StopGlow.NONE
    elif self.state == StopGlow.NONE:
      if v_ego > MOVING_SPEED and APPROACH_RANGE[0] < self.d < (SIGNAL_RANGE if signal_near else APPROACH_RANGE[1]):
        self.state = StopGlow.AMBER
    elif self.state == StopGlow.AMBER:
      if v_ego < STANDSTILL_SPEED:
        self.state = StopGlow.RED
    elif self.state == StopGlow.RED:
      if v_ego > RELEASE_SPEED:
        self.state = StopGlow.AMBER if self.d > APPROACH_RANGE[0] else StopGlow.NONE
    return self.state


def glow_alpha(state: StopGlow, t: float) -> float:
  """0..1 pulse of the glow: amber pulses quickly while approaching, red breathes slowly while held."""
  import math
  if state == StopGlow.AMBER:
    return 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * 2 * math.pi * 1.6))
  if state == StopGlow.RED:
    return 0.65 + 0.35 * (0.5 + 0.5 * math.sin(t * 2 * math.pi * 0.6))
  return 0.0
