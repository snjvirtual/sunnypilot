"""
snjvirtual C3XL: the objects drawn on the driving screen with Road Camera View "Off" (selfdrive/ui/onroad/object_renderer.py draws
them). Kept apart from the drawing so it can be tested off the device.

Sources: the radar's points (radarTracks: up to 32 objects on the nav-radar branch with the CAN FD tracks on; on other builds only
what the car's radar interface gives) and the driving model's lead. Nothing on the device tells a car from a scooter or a cone, so
every object is one kind of shape; what is known is how it moves: same way, stopped, or oncoming.

  * only the current lane and the lanes either side: the side offset is measured from the model's path at the object's distance,
    so a bend doesn't push the objects out of their lanes
  * smoothed: each object's position and speed follow a critically damped filter, so a jumpy radar point glides instead of jumping
  * held: an object that disappears is kept for HOLD_S (coasting with its last relative speed) unless another one takes its place;
    a new track that appears where a held one is takes over its smoothed position (the radar renumbers its tracks)
"""
import math
from dataclasses import dataclass

LANE_W = 3.6  # m
MAX_SIDE = 1.5 * LANE_W  # current lane and the lanes either side
MIN_D, MAX_D = 0.0, 120.0  # m ahead
HOLD_S = 3.0  # a vanished object stays this long
FADE_S = 0.6  # ... fading out over the last part
OVERLAP_D, OVERLAP_Y = 6.0, 1.6  # m: two objects this close are the same one
SMOOTH_TAU = 0.35  # s: the position filter's time constant
STOPPED_V = 1.5  # m/s over the ground: slower is "stopped"
ONCOMING_V = -2.0  # m/s over the ground: faster towards us is "oncoming"
MODEL_LEAD_PROB = 0.5
WALKING_V = 1.5  # m/s (~5 km/h): below it, stopped cars beside our lane are shown too (waiting at a light or in a jam)

MOVING, STOPPED, ONCOMING = "moving", "stopped", "oncoming"


@dataclass
class Detection:
  key: str
  d: float  # m ahead
  y: float  # m, left positive (openpilot's yRel)
  v_rel: float  # m/s, + = pulling away


@dataclass
class ShownObject:
  key: str
  d: float
  y: float
  v_rel: float
  dv: float = 0.0  # filter velocities (m/s) of d and y
  yv: float = 0.0
  last_seen: float = 0.0
  lane: int = 0  # -1 right, 0 ours, 1 left
  motion: str = MOVING
  alpha: float = 1.0  # 1 shown, fading to 0 while held
  lead: bool = False  # the one openpilot follows


def path_y(path_x, path_y_pts, d: float) -> float:
  """The model path's side position at distance d (0 without a path)."""
  if not path_x or len(path_x) != len(path_y_pts):
    return 0.0
  if d <= path_x[0]:
    return float(path_y_pts[0])
  for i in range(1, len(path_x)):
    if d <= path_x[i]:
      x0, x1 = path_x[i - 1], path_x[i]
      t = 0.0 if x1 == x0 else (d - x0) / (x1 - x0)
      return float(path_y_pts[i - 1] + t * (path_y_pts[i] - path_y_pts[i - 1]))
  return float(path_y_pts[-1])


TOWARD_EXTRA_LANES = 2  # turning or changing lanes toward a side: that many more lanes shown there (the oncoming ones)


def lane_of(offset: float, extra_left: int = 0, extra_right: int = 0) -> int | None:
  """-1 / 0 / 1 for the lane right / ours / left of the path (and further out on a side the car turns or moves toward), None
  beyond."""
  if offset > MAX_SIDE + extra_left * LANE_W or offset < -(MAX_SIDE + extra_right * LANE_W):
    return None
  return max(-1 - extra_right, min(1 + extra_left, round(offset / LANE_W)))


def toward_sides(left_blinker: bool, right_blinker: bool, lane_change_dir: str, desire_state, path_x=(), path_y_pts=()) -> tuple[int, int]:
  """(extra lanes left, extra lanes right): the side the car is turning or moving toward, from the turn signal, the lane change,
  the model's turn / lane change desire (even before the move starts) or a path that bends that way."""
  ds = list(desire_state or ())
  p = lambda i: ds[i] if len(ds) > i else 0.0  # noqa: E731  (none, turnLeft, turnRight, laneChangeLeft, laneChangeRight, ...)
  bend = path_y(list(path_x), list(path_y_pts), 40.0)
  left = left_blinker or lane_change_dir == "left" or p(1) > 0.3 or p(3) > 0.3 or bend > 2.5
  right = right_blinker or lane_change_dir == "right" or p(2) > 0.3 or p(4) > 0.3 or bend < -2.5
  return (TOWARD_EXTRA_LANES if left else 0, TOWARD_EXTRA_LANES if right else 0)


def motion_of(v_rel: float, v_ego: float) -> str:
  v = v_ego + v_rel
  if v < ONCOMING_V:
    return ONCOMING
  return STOPPED if abs(v) < STOPPED_V else MOVING


def _damp(x: float, v: float, target: float, dt: float, tau: float = SMOOTH_TAU) -> tuple[float, float]:
  """One step of a critically damped spring towards target: smooth, no overshoot, no lag that grows with speed."""
  w = 2.0 / tau
  k = 1.0 + w * dt + 0.48 * (w * dt) ** 2 + 0.235 * (w * dt) ** 3
  e = 1.0 / k
  change = x - target
  temp = (v + w * change) * dt
  v = (v - w * temp) * e
  x = target + (change + temp) * e
  return x, v


def _same(a, b) -> bool:
  return abs(a.d - b.d) < OVERLAP_D and abs(a.y - b.y) < OVERLAP_Y


class ObjectView:
  def __init__(self):
    self.objects: dict[str, ShownObject] = {}
    self._t: float | None = None

  def update(self, now: float, detections: list[Detection], v_ego: float, path_x=(), path_y_pts=(),
             lead_key: str | None = None, toward: tuple[int, int] = (0, 0)) -> list[ShownObject]:
    dt = 0.05 if self._t is None else min(max(now - self._t, 0.0), 0.5)
    self._t = now
    # this frame's detections in our lanes, without duplicates (the radar's own lead and the model's lead are often the same car)
    fresh: list[Detection] = []
    for det in sorted(detections, key=lambda x: (x.key.startswith("model"), x.d)):  # radar first: better distance
      if not (MIN_D < det.d < MAX_D) or lane_of(det.y - path_y(path_x, path_y_pts, det.d), *toward) is None:
        continue
      if any(_same(det, f) for f in fresh):
        continue
      fresh.append(det)

    seen = set()
    for det in fresh:
      obj = self.objects.get(det.key)
      if obj is None:
        # a new track where a shown one is (the radar renumbered it, or the model saw it first): it takes over that one
        old = next((o for k, o in self.objects.items() if k not in seen and _same(o, det)), None)
        if old is not None:
          del self.objects[old.key]
          obj = ShownObject(det.key, old.d, old.y, old.v_rel, old.dv, old.yv)
        else:
          obj = ShownObject(det.key, det.d, det.y, det.v_rel)
        self.objects[det.key] = obj
      obj.d, obj.dv = _damp(obj.d, obj.dv, det.d, dt)
      obj.y, obj.yv = _damp(obj.y, obj.yv, det.y, dt)
      obj.v_rel += (det.v_rel - obj.v_rel) * min(1.0, dt / SMOOTH_TAU)
      obj.last_seen, obj.alpha = now, 1.0
      seen.add(det.key)

    for key in list(self.objects):
      obj = self.objects[key]
      if key in seen:
        continue
      age = now - obj.last_seen
      covered = any(_same(obj, self.objects[k]) for k in seen)
      if age > HOLD_S or covered:
        del self.objects[key]
        continue
      obj.d += obj.v_rel * dt  # coasting: where it would be by now
      obj.dv = obj.yv = 0.0
      obj.alpha = min(1.0, (HOLD_S - age) / FADE_S)

    shown = []
    for obj in self.objects.values():
      lane = lane_of(obj.y - path_y(path_x, path_y_pts, obj.d), *toward)
      if lane is None or not (MIN_D < obj.d < MAX_D):
        continue
      obj.lane, obj.motion, obj.lead = lane, motion_of(obj.v_rel, v_ego), obj.key == lead_key
      if obj.motion == STOPPED and not obj.lead and lane != 0 and v_ego >= WALKING_V:
        # beside our lane, parked cars, barriers and guardrails look the same to the radar: not shown (still followed, so one that
        # pulls away keeps its place). In our own lane, stopped cars are (a queue ahead); the lead always is; and when we are
        # below walking speed ourselves, the cars waiting beside us are too
        continue
      shown.append(obj)
    return sorted(shown, key=lambda o: -o.d)  # far first: near ones are drawn over them


def detections_from(radar_points, model_leads, lead_one=None, v_ego: float = 0.0) -> tuple[list[Detection], str | None]:
  """radarTracks points (dRel, yRel, vRel, trackId), the model's leadsV3 (its v is the lead's own speed) and radarState.leadOne
  -> detections, and the key of the lead openpilot follows."""
  dets = []
  for p in radar_points or ():
    dets.append(Detection(f"r{int(p.trackId)}", float(p.dRel), float(p.yRel), float(p.vRel)))
  for i, lead in enumerate(list(model_leads or ())[:1]):
    if lead.prob > MODEL_LEAD_PROB and len(lead.x) and len(lead.y) and len(lead.v):
      dets.append(Detection(f"model{i}", float(lead.x[0]), float(lead.y[0]), float(lead.v[0]) - v_ego))
  lead_key = None
  if lead_one is not None and (getattr(lead_one, "present", False) or getattr(lead_one, "status", False)):
    best = None
    for det in dets:
      dist = math.hypot(det.d - lead_one.dRel, det.y - lead_one.yRel)
      if dist < 3.0 and (best is None or dist < best[0]):
        best = (dist, det.key)
    if best is None:
      dets.append(Detection("lead", float(lead_one.dRel), float(lead_one.yRel), float(lead_one.vRel)))
      lead_key = "lead"
    else:
      lead_key = best[1]
  return dets, lead_key
