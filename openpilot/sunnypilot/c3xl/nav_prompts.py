"""
snjvirtual C3XL: when to chime for the next exit or turn of the navigation route (the beeper plays it, see beep.py).

One chime per maneuver: 3 km before an exit on a motorway or freeway, 400 m before a turn on other roads. No messages are added: the
beeper process reads navInstruction (and the car's speed) and asks this class. Pure logic, no hardware, no clock.
"""
HIGHWAY_DISTANCE_M = 3000.0
STREET_DISTANCE_M = 400.0
HIGHWAY_SPEED_MS = 80 / 3.6  # at or above this speed (or on a road signed for it) the road counts as a motorway
FORK_HIGHWAY_SPEED_MS = 60 / 3.6  # a fork is a motorway matter only when driving this fast
NO_PROMPT = {"", "depart", "arrive", "notification", "continue", "new name", "merge"}  # nothing the driver has to prepare for
NEW_STEP_JUMP_M = 150.0  # the distance to the maneuver grew this much: it's the next maneuver
ARRIVED_M = 100.0  # ...or by even a little after we were this close to the last one (two turns in a row look alike)
ARRIVED_JUMP_M = 40.0


def is_highway_maneuver(maneuver_type: str, v_ego: float, speed_limit: float) -> bool:
  """An exit of a motorway: Mapbox's 'off ramp', or any maneuver while driving (or signed for) motorway speed, a fork from 60 km/h."""
  if maneuver_type == "off ramp":
    return True
  return v_ego >= HIGHWAY_SPEED_MS or speed_limit >= HIGHWAY_SPEED_MS or (maneuver_type == "fork" and v_ego >= FORK_HIGHWAY_SPEED_MS)


class NavPrompter:
  def __init__(self):
    self.key: tuple | None = None
    self.last_distance: float | None = None
    self.chimed = False

  def update(self, valid: bool, distance: float, maneuver_type: str, modifier: str, text: str, v_ego: float = 0.0,
             speed_limit: float = 0.0) -> str | None:
    """Call with every navInstruction. Returns "highway" or "street" when the chime should play now, else None."""
    if not valid:
      self.key = self.last_distance = None
      self.chimed = False
      return None
    key = (maneuver_type, modifier, text)
    last = self.last_distance
    self.last_distance = distance
    if last is None or key != self.key or distance > last + NEW_STEP_JUMP_M or (last < ARRIVED_M and distance > last + ARRIVED_JUMP_M):
      self.key, self.chimed = key, False
    if maneuver_type in NO_PROMPT or self.chimed:
      return None
    highway = is_highway_maneuver(maneuver_type, v_ego, speed_limit)
    if distance <= (HIGHWAY_DISTANCE_M if highway else STREET_DISTANCE_M):
      self.chimed = True
      return "highway" if highway else "street"
    return None
