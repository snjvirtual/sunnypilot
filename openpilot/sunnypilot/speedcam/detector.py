"""
snjvirtual/sp: which speed camera applies to the car right now, and when to warn. Pure Python (unit-testable, used by
speedcamd on the device and by tools/speedcam_replay.py on recorded drives).

A camera applies when it is ahead (bearing to it within AHEAD_DEG of the heading), faces our direction of travel
(one of its headings within DIRECTION_DEG; unknown direction only with a tighter road match), lies on our road (cross-
track offset from the line ahead under CROSS_TRACK_M, CROSS_TRACK_UNKNOWN_M for unknown direction) and isn't passed.
Warn (beep) when the speed exceeds its limit by more than margin, within max(MIN_WARN_M, WARN_SECONDS * speed);
again after REPEAT_S if still over.
"""
import math

EARTH_R = 6371000.0
LOOKAHEAD_M = 800.0
AHEAD_DEG = 25.0
DIRECTION_DEG = 45.0
CROSS_TRACK_M = 30.0
CROSS_TRACK_UNKNOWN_M = 15.0
MIN_WARN_M = 200.0
WARN_SECONDS = 8.0
REPEAT_S = 5.0
MARGIN_KMH = 9.0
MIN_SPEED = 2.0  # m/s: below this the GPS heading is unreliable


def angle_diff(a: float, b: float) -> float:
  return abs((a - b + 180.0) % 360.0 - 180.0)


def local_xy(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
  """metres east, north of (lat0, lon0)."""
  x = math.radians(lon - lon0) * EARTH_R * math.cos(math.radians(lat0))
  y = math.radians(lat - lat0) * EARTH_R
  return x, y


def relation(lat: float, lon: float, heading: float, cam: dict) -> tuple[float, float, float]:
  """(distance m, bearing to camera deg, cross-track m from the line through the car along heading)."""
  x, y = local_xy(lat, lon, cam["lat"], cam["lon"])
  distance = math.hypot(x, y)
  bearing = math.degrees(math.atan2(x, y)) % 360.0
  h = math.radians(heading)
  cross = abs(x * math.cos(h) - y * math.sin(h))
  return distance, bearing, cross


def applies(lat: float, lon: float, heading: float, cam: dict) -> tuple[bool, float]:
  """(camera applies to us, distance)."""
  distance, bearing, cross = relation(lat, lon, heading, cam)
  if distance > LOOKAHEAD_M:
    return False, distance
  if distance > 25.0 and angle_diff(bearing, heading) > AHEAD_DEG:
    return False, distance
  headings = cam.get("headings")
  if headings is None:
    return cross <= CROSS_TRACK_UNKNOWN_M, distance
  if not any(angle_diff(h, heading) <= DIRECTION_DEG for h in headings):
    return False, distance
  return cross <= CROSS_TRACK_M, distance


class SpeedCamDetector:
  def __init__(self, index, margin_kmh: float = MARGIN_KMH):
    self.index = index
    self.margin_kmh = margin_kmh
    self.camera: dict | None = None
    self.distance = 0.0
    self.over = False
    self.beep = False
    self.beep_count = 0
    self._last_distance: dict[int, float] = {}
    self._passed: set[int] = set()
    self._last_beep_at: dict[int, float] = {}

  def update(self, now: float, lat: float, lon: float, heading: float, gps_speed: float, v_cluster: float) -> None:
    """One step. heading/gps_speed from GPS, v_cluster (m/s) the speedometer speed used against the limit."""
    self.beep = False
    self.camera, self.over = None, False
    if gps_speed < MIN_SPEED:
      return
    best = None
    seen = set()
    for cam in self.index.near(lat, lon):
      key = id(cam)
      ok, distance = applies(lat, lon, heading, cam)
      if distance <= LOOKAHEAD_M:
        seen.add(key)
        last = self._last_distance.get(key)
        if last is not None and distance > last + 3.0 and last < 60.0:
          self._passed.add(key)  # closest point is behind us
        self._last_distance[key] = distance
      if ok and key not in self._passed and (best is None or distance < best[1]):
        best = (cam, distance)
    for key in list(self._last_distance):
      if key not in seen:  # out of range: forget, so the same camera warns again on a later pass
        self._last_distance.pop(key, None)
        self._passed.discard(key)
    if best is None:
      return
    cam, distance = best
    self.camera, self.distance = cam, distance
    speed_kmh = v_cluster * 3.6
    self.over = speed_kmh > cam["limit_kmh"] + self.margin_kmh
    if self.over and distance <= max(MIN_WARN_M, WARN_SECONDS * gps_speed):
      last = self._last_beep_at.get(id(cam))
      if last is None or now - last >= REPEAT_S:
        self._last_beep_at[id(cam)] = now
        self.beep = True
        self.beep_count += 1
