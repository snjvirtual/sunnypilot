"""
snjvirtual C3XL: the logic behind the full-screen navigation screen, kept apart from the drawing (selfdrive/ui/onroad/nav_map_view.py,
selfdrive/ui/layouts/main.py) so it can be tested off the device.

  * SwipeDetector: a quick horizontal finger flick. Right-to-left ("swipe left") opens the full-screen navigation map, left-to-right
    ("swipe right") goes back to the normal view: the camera when driving or parked, the home screen offroad.
  * NavViewChoice: what the driver picked with the last swipe (AUTO until the first swipe: the Settings > Display switch decides).
    MAP shows the map whatever that switch says, with or without a route or a GPS fix.
  * Saved places: the ones saved on the phone page (NavLocal.json, local_server.py), as tiles to tap when no destination is set.
  * gps_status_text: what the GPS is doing, shown with "No Internet" and while there is no fix.
"""
import json
import threading
import time
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

SWIPE_MIN_PX = 160.0  # horizontal travel of a swipe
SWIPE_SLOPE = 0.6  # |dy| at most this share of |dx|: a mostly horizontal movement
SWIPE_MAX_S = 1.0  # longer is a drag, not a swipe
TAP_MAX_PX = 40.0  # a release this close to the press is a tap
LEFT, RIGHT = "left", "right"

MAX_TILES = 12


class SwipeDetector:
  """Fed the touch events of one finger (slot 0); says LEFT or RIGHT when a finger lifts at the end of a swipe."""

  def __init__(self):
    self._start: tuple[float, float, float] | None = None
    self.last_move_px = 0.0  # how far the last finger travelled, press to release (a tap is a short one)

  def feed(self, slot: int, x: float, y: float, pressed: bool, released: bool, t: float) -> str | None:
    if slot != 0:
      return None
    if pressed:
      self._start = (x, y, t)
      return None
    if not released or self._start is None:
      return None
    x0, y0, t0 = self._start
    self._start = None
    dx, dy = x - x0, y - y0
    self.last_move_px = (dx * dx + dy * dy) ** 0.5
    if abs(dx) >= SWIPE_MIN_PX and abs(dy) <= SWIPE_SLOPE * abs(dx) and t - t0 <= SWIPE_MAX_S:
      return LEFT if dx < 0 else RIGHT
    return None

  def reset(self) -> None:
    self._start = None


def is_tap(press: tuple[float, float] | None, release: tuple[float, float]) -> bool:
  """A release close to where the finger went down (not the end of a swipe)."""
  if press is None:
    return False
  return ((release[0] - press[0]) ** 2 + (release[1] - press[1]) ** 2) ** 0.5 <= TAP_MAX_PX


class NavView(IntEnum):
  AUTO = 0  # no swipe yet: the map shows only when Full-Screen Navigation Map is on and a route is active (driving)
  MAP = 1  # swiped left: the full-screen map, onroad and offroad, whatever the switch
  NORMAL = 2  # swiped right: the camera (onroad) or the home screen (offroad), even with the switch on


class NavViewChoice:
  """The last swipe, shared by the onroad view and the home screen (one per UI process)."""

  def __init__(self):
    self.mode = NavView.AUTO
    self.changed_at = 0.0

  def swipe(self, direction: str | None, now: float | None = None) -> bool:
    """Apply a swipe; True when the choice changed."""
    if direction == LEFT:
      new = NavView.MAP
    elif direction == RIGHT:
      new = NavView.NORMAL
    else:
      return False
    changed = new != self.mode
    self.mode = new
    self.changed_at = time.monotonic() if now is None else now
    return changed

  def show_map(self, auto: bool) -> bool:
    """auto: what the switch and the route alone would show."""
    if self.mode == NavView.MAP:
      return True
    if self.mode == NavView.NORMAL:
      return False
    return auto

  @property
  def forced(self) -> bool:
    return self.mode == NavView.MAP


nav_view_choice = NavViewChoice()


# ---------------------------------------------------------------------------------------------------- saved places

@dataclass(frozen=True)
class Place:
  slug: str
  name: str
  destination: dict


def load_places(path: Path) -> list[Place]:
  """The saved places of NavLocal.json, by name (the phone page's order). [] when there are none or the file is unreadable."""
  try:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return []
  places = data.get("places") if isinstance(data, dict) else None
  if not isinstance(places, dict):
    return []
  out = []
  for slug, p in places.items():
    if not isinstance(p, dict) or not isinstance(p.get("destination"), dict):
      continue
    d = p["destination"]
    if not isinstance(d.get("latitude"), (int, float)) or not isinstance(d.get("longitude"), (int, float)):
      continue
    out.append(Place(str(slug), str(p.get("name") or slug)[:40], d))
  out.sort(key=lambda place: place.name.lower())
  return out[:MAX_TILES]


def tile_grid(count: int, x: float, y: float, width: float, height: float, gap: float = 24.0,
              min_tile_w: float = 300.0, tile_h: float = 150.0) -> list[tuple[float, float, float, float]]:
  """Rectangles (x, y, w, h) for `count` tiles in rows inside the area; as many columns as fit (1 to 4), cut where rows run out."""
  if count <= 0 or width <= 0 or height <= 0:
    return []
  cols = max(1, min(4, int((width + gap) // (min_tile_w + gap)), count))
  tile_w = (width - gap * (cols - 1)) / cols
  rows_fit = max(1, int((height + gap) // (tile_h + gap)))
  rects = []
  for i in range(min(count, cols * rows_fit)):
    r, c = divmod(i, cols)
    rects.append((x + c * (tile_w + gap), y + r * (tile_h + gap), tile_w, tile_h))
  return rects


def hit_tile(rects, px: float, py: float) -> int | None:
  for i, (x, y, w, h) in enumerate(rects):
    if x <= px <= x + w and y <= py <= y + h:
      return i
  return None


def choose_place(place: Place, params, log=None) -> None:
  """Navigate to a tapped tile: the destination param (navd routes it) and Navigation on (navd and the map only run with it)."""
  from openpilot.sunnypilot.navd.waypoints import DESTINATION_PARAM
  try:
    old = params.get(DESTINATION_PARAM)
  except Exception:
    old = None
  params.put(DESTINATION_PARAM, place.destination, block=True)
  if not params.get_bool("NavigationEnabled"):
    params.put_bool("NavigationEnabled", True)
  if log is None:
    from openpilot.sunnypilot.navd.local_server import log_destination_change
    log = log_destination_change
  log(f"saved place {place.name!r} (map screen tile)", "screen", old, place.destination)


# ---------------------------------------------------------------------------------------------------- status

def gps_status_text(has_fix: bool, accuracy_m: float, satellites: int, age_s: float | None) -> str:
  """One line about the GPS: a fix and how good it is, still searching, or nothing at all."""
  if age_s is None or age_s > 10.0:
    return "GPS: no signal"
  sats = f", {satellites} satellites" if satellites > 0 else ""
  if has_fix:
    quality = "good" if accuracy_m <= 10 else ("fair" if accuracy_m <= 30 else "weak")
    return f"GPS: {quality} fix (±{accuracy_m:.0f} m{sats})"
  return f"GPS: searching{sats}"


class InternetStatus:
  """Is the internet reachable (not just Wi-Fi up)? sourcelogd's TCP check to Mapbox in a background thread; None until known."""

  def __init__(self, start: bool = True):
    from openpilot.sunnypilot.navd.sourcelogd import OnlineCheck
    self._check = OnlineCheck()
    self._thread = None
    if start:
      self._thread = threading.Thread(target=self._check.run, name="nav-online", daemon=True)
      self._thread.start()

  @property
  def online(self) -> bool | None:
    return self._check.online
