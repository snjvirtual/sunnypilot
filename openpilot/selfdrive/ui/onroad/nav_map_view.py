"""
snjvirtual/sp: the full-screen navigation map (Settings > Display > Full-Screen Navigation Map).

Replaces the camera picture while a route is active: map tiles from the cache `maptiled` fills (Mapbox or OpenStreetMap, as chosen in
Settings > Display > Map Source; stored on the device, so the map is there offline and after an update), turned so the heading is up,
with the route, the car and the destination. With the switch off, or with no route, the normal camera view stays (AugmentedRoadView
asks `show()` every frame). The HUD (speeds, alerts) is drawn over it as usual: the alerts (emergency braking, take control, ...)
and the coloured border are drawn after the map by AugmentedRoadView, so nothing on the map can hide them.

Looks like Google Maps / Android Auto: a light "day" map by day and a dark "night" map after dark (nav_theme: the sun at the car), a
green maneuver card (arrow, distance, street or exit, and "Then ..." when the next maneuver follows soon) on the left under the
set-speed box, an arrival card (arrival time, minutes and distance left) bottom left, a compass top right, a blue route line and a
blue car arrow. The tiles are flat (raster): no tilt, no 3D buildings, no traffic lights or road shields.

Drawing is done here; the maths is in sunnypilot/navd/map_view.py and the files in sunnypilot/navd/tile_cache.py.

snjvirtual C3XL: a swipe left opens this map anywhere (offroad, parked, driving), even with the switch off or no route; a swipe right
closes it (sunnypilot/navd/nav_screen.py). Opened with no destination it lists the places saved on the phone page as tiles to tap;
with no internet it says "No Internet" and what the GPS is doing.
"""
import math
import queue
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np
import raylib_nb as rl

from openpilot.common.time_helpers import system_time_trusted
from openpilot.selfdrive.navigation.helpers import latest_gps_source
from openpilot.selfdrive.ui.onroad.hud_renderer import UI_CONFIG
from openpilot.selfdrive.ui.onroad.nav_text import CjkText, ascii_only, has_cjk
from openpilot.selfdrive.ui.onroad.navigation import format_distance
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.sunnypilot.navd import map_view
from openpilot.sunnypilot.navd.map_view import Route, Tile
from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR
from openpilot.sunnypilot.navd.nav_screen import (InternetStatus, Place, choose_place, gps_status_text, hit_tile, is_tap,
                                                  load_places, nav_view_choice, tile_grid)
from openpilot.sunnypilot.navd.nav_theme import DAY, NIGHT, pick_theme, theme_setting, tile_style
from openpilot.sunnypilot.navd.status import read_status
from openpilot.sunnypilot.navd.tile_cache import TileStore
from openpilot.sunnypilot.navd.tile_sources import OSM, attribution, effective_source, night_filter
from openpilot.system.ui.lib.application import FontWeight, TextAlignmentVertical
from openpilot.system.ui.lib.polygon import draw_polygon
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import gui_label


@dataclass(frozen=True)
class Look:
  """Colours of one look. The maneuver card is green in both, as in Google Maps and Android Auto."""
  background: rl.Color
  route_fill: rl.Color
  route_outline: rl.Color
  car_fill: rl.Color
  car_halo: rl.Color
  scrim_alpha: int  # the dark band under the speed readouts at the top: white text needs it on a light map
  card: rl.Color  # the arrival card and the compass
  card_text: rl.Color
  card_muted: rl.Color


NIGHT_LOOK = Look(rl.Color(15, 21, 27, 255), rl.Color(77, 148, 255, 255), rl.Color(8, 40, 110, 255), rl.Color(46, 140, 255, 255),
                  rl.Color(46, 140, 255, 60), 90, rl.Color(32, 33, 36, 238), rl.WHITE, rl.Color(176, 182, 190, 255))
DAY_LOOK = Look(rl.Color(233, 235, 238, 255), rl.Color(66, 133, 244, 255), rl.Color(18, 62, 160, 255), rl.Color(26, 115, 232, 255),
                rl.Color(26, 115, 232, 50), 175, rl.Color(255, 255, 255, 240), rl.Color(32, 33, 36, 255), rl.Color(95, 99, 104, 255))
LOOKS = {DAY: DAY_LOOK, NIGHT: NIGHT_LOOK}

BANNER = rl.Color(11, 106, 82, 245)
BANNER_THEN = rl.Color(7, 78, 60, 245)
MUTED = rl.Color(196, 226, 214, 255)
PIN_RED = rl.Color(255, 59, 48, 255)
COMPASS_NORTH = rl.Color(234, 67, 53, 255)
COMPASS_SOUTH = rl.Color(154, 160, 166, 255)

MAX_TEXTURES = 48
UPLOADS_PER_FRAME = 1
ABSENT_RECHECK_S = 1.0
BAD_TILE_RETRY_S = 30.0
GPS_GRACE_S = 15.0
NAV_GRACE_S = 30.0
ZOOM_TAU_S = 2.5
BEARING_TAU_S = 0.35
MAX_COORD = 2600.0  # the route is cut this many pixels from the car (the screen's far corner is 1330): beyond adds nothing, and is a risk for the rasteriser
ROUTE_AHEAD_M = 6000.0
STATUS_CHECK_S = 2.0
THEME_CHECK_S = 5.0
SOURCE_SWITCH_WAIT_S = 10.0  # after another map source is chosen: the old map stays this long, until the new one's tiles are in
THEN_GAP_M = 800.0  # "Then ..." is shown when the maneuver after the next one comes this soon after it, as Google does
LEFT_MARGIN = 60.0  # the HUD's left edge (the set-speed box)
CARD_WIDTH = 720.0
CARD_HEIGHT = 176.0
CAMERA_BADGE_SPACE = 220.0  # the speed-camera badge sits where the maneuver card does: the card moves down below it
PLACES_CHECK_S = 5.0
CHOSEN_SHOW_S = 8.0  # "Routing to ..." after a tile is tapped
TILE = rl.Color(32, 33, 36, 235)
TILE_PRESSED = rl.Color(11, 106, 82, 245)
TILE_MUTED = rl.Color(176, 182, 190, 255)
NO_INTERNET = rl.Color(234, 67, 53, 255)
LANE_BOX = rl.Color(7, 78, 60, 245)
LANE_OFF = rl.Color(120, 150, 140, 255)
LANE_MODIFIERS = {"left": "left", "right": "right", "straight": "straight", "slightLeft": "slight left", "slightRight": "slight right",
                  "none": "straight"}
MAX_LANES = 8
SCRIM = rl.Color(0, 0, 0, 150)


def should_show_map(enabled: bool, navigation_enabled: bool, destination_set: bool, route_points: int, gps_age_s: float,
                    nav_age_s: float) -> bool:
  """The map replaces the camera only while there is a route to show and a position to show it at. A short GPS or navigation
  gap (a tunnel, a reroute) keeps the map; a long one gives the camera back."""
  return (enabled and navigation_enabled and destination_set and route_points >= 2
          and gps_age_s <= GPS_GRACE_S and nav_age_s <= NAV_GRACE_S)


def map_view_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
  """Great-circle distance (m), for the "12 km away" on a place tile."""
  p1, p2 = math.radians(lat1), math.radians(lat2)
  a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
  return 2 * 6_371_000.0 * math.asin(min(1.0, math.sqrt(a)))


def night_after_dark(source: str, theme: str) -> bool:
  """OpenStreetMap is one light picture: after dark it is darkened when decoded. Mapbox has its own night tiles."""
  return source == OSM and theme == NIGHT


def decode_tile(path) -> np.ndarray | None:
  """A cached tile file as RGB pixels, or None when it isn't a readable image."""
  try:
    from PIL import Image
    with Image.open(path) as image:
      return np.ascontiguousarray(np.asarray(image.convert("RGB"), dtype=np.uint8))
  except Exception:
    return None


class TileTextures:
  """Tile pictures as GPU textures. Files are decoded off the drawing thread; at most UPLOADS_PER_FRAME reach the GPU per frame."""

  def __init__(self, store: TileStore, decode=decode_tile, threaded: bool = True):
    self.store = store
    self._decode = decode
    self._textures: OrderedDict[Tile, tuple[object, int, int]] = OrderedDict()
    self._pending: set[Tile] = set()
    self._absent: dict[Tile, float] = {}
    self._bad: dict[Tile, float] = {}
    self._requests: queue.Queue = queue.Queue()
    self._decoded: queue.SimpleQueue = queue.SimpleQueue()
    self._generation = 0  # raised by reset(): pictures decoded for the old style are thrown away
    self._night = False  # decode with the night filter (OpenStreetMap after dark)
    self._threaded = threaded
    self._thread: threading.Thread | None = None
    if threaded:
      self._thread = threading.Thread(target=self._work, name="map-tiles", daemon=True)
      self._thread.start()

  def _work(self) -> None:
    while True:
      item = self._requests.get()
      if item is None:
        return
      generation, tile, path = item
      self._decoded.put((generation, tile, self._decode_one(path)))

  def request(self, tile: Tile, now: float) -> None:
    if tile in self._textures or tile in self._pending:
      return
    if now - self._absent.get(tile, -1e9) < ABSENT_RECHECK_S or now - self._bad.get(tile, -1e9) < BAD_TILE_RETRY_S:
      return
    if not self.store.has(tile):
      self._absent[tile] = now
      return
    self._pending.add(tile)
    path = self.store.path(tile)
    if self._threaded:
      self._requests.put((self._generation, tile, path))
    else:
      self._decoded.put((self._generation, tile, self._decode_one(path)))

  def _decode_one(self, path) -> np.ndarray | None:
    rgb = self._decode(path)
    return night_filter(rgb) if rgb is not None and self._night else rgb

  def pump(self, now: float) -> None:
    """Move decoded tiles to the GPU (call once per frame)."""
    for _ in range(UPLOADS_PER_FRAME):
      try:
        generation, tile, rgb = self._decoded.get_nowait()
      except queue.Empty:
        return
      if generation != self._generation:
        continue
      self._pending.discard(tile)
      if rgb is None:
        self._bad[tile] = now
        self.store.discard(tile)  # a damaged file: fetched again
        continue
      height, width = rgb.shape[:2]
      texture = rl.load_texture_from_image(rl.Image(None, width, height, 1, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8))
      rl.update_texture(texture, rgb)
      rl.set_texture_filter(texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
      self._textures[tile] = (texture, width, height)

  def get(self, tile: Tile):
    """(texture, width, height) or None; marks the tile as used now."""
    entry = self._textures.get(tile)
    if entry is not None:
      self._textures.move_to_end(tile)
    return entry

  def trim(self, keep: set[Tile]) -> None:
    """Free the least recently used textures beyond the limit (never one in use this frame)."""
    for tile in list(self._textures):
      if len(self._textures) <= MAX_TEXTURES:
        break
      if tile not in keep:
        rl.unload_texture(self._textures.pop(tile)[0])

  def reset(self, night: bool = False) -> None:
    """Forget every picture (the store now shows another style, or the night filter changes): the textures are freed, what is still
    being decoded is dropped."""
    self._night = night  # before the generation: a picture decoded from now on is for the new look
    self._generation += 1
    for texture, _, _ in self._textures.values():
      rl.unload_texture(texture)
    self._textures.clear()
    self._pending.clear()
    self._absent.clear()
    self._bad.clear()

  def close(self) -> None:
    if self._thread is not None:
      self._requests.put(None)
    for texture, _, _ in self._textures.values():
      rl.unload_texture(texture)
    self._textures.clear()


def arrow_shape(modifier: str) -> list[tuple[float, float]]:
  """The maneuver arrow (the panel's one): straight up for 'straight', else a turn toward the modifier's side."""
  flip = -1 if 'left' in modifier else 1
  if modifier in ('straight', ''):
    return [(0, 14), (0, -12), (-6, -5), (0, -12), (6, -5)]
  return [(-flip * 9, 14), (-flip * 9, -4), (-flip * 2, -9), (flip * 9, -9), (flip * 3, -15), (flip * 9, -9), (flip * 3, -3)]


class NavMapView(Widget):
  def __init__(self, store: TileStore | None = None, textures: TileTextures | None = None):
    super().__init__()
    self._source_setting = effective_source(c3xl_settings.nav_map_source())  # the choice, or OpenStreetMap at Mapbox's monthly limit
    self._source = self._source_setting  # the map source on screen (the setting, once the new one's tiles are in: see _update_theme)
    self._store = store or TileStore(style=tile_style(NIGHT, source=self._source))
    self._theme = NIGHT  # the look on screen (follows the store's style: see _update_theme)
    self._filtered = False  # the textures are made with the night filter (OpenStreetMap after dark)
    self._source_change_since: float | None = None
    self._textures = textures or TileTextures(self._store)
    self._cjk = CjkText()
    self._route = Route()
    self._route_frame = -1
    self._fix: tuple[float, float, float, float] | None = None  # lat, lon, speed, bearing at the last fix
    self._fix_time = -1e9
    self._nav_time = -1e9
    self._bearing = 0.0
    self._zoom = map_view.view_zoom_for_speed(0.0)
    self._tile_zoom: int | None = None
    self._enabled_checked = -1e9
    self._enabled = False
    self._style_checked = -1e9
    self._status_checked = -1e9
    self._status_text = ""
    self._last_draw = time.monotonic()
    # snjvirtual C3XL: the swipe-opened screen (saved places, internet and GPS status)
    self._forced = False
    self._internet: InternetStatus | None = None
    self._places: list[Place] = []
    self._places_checked = -1e9
    self._tile_rects: list[tuple[float, float, float, float]] = []
    self._press: tuple[float, float] | None = None
    self._chosen: tuple[str, float] | None = None
    self.consumed_tap = False  # a tile took this tap: the onroad view must not also toggle the sidebar

  # ------------------------------------------------------------------ state, once per frame (also while the camera shows)

  def show(self) -> bool:
    """Update from the messages and say whether the map should be on screen now: the last swipe (left = map, right = camera), else
    the switch and the route."""
    now = time.monotonic()
    sm = ui_state.sm
    if now - self._enabled_checked > 0.5:
      self._enabled_checked = now
      self._enabled = c3xl_settings.nav_fullscreen_enabled()
      self._source_setting = effective_source(c3xl_settings.nav_map_source())
    self._forced = nav_view_choice.forced
    if not self._enabled and not self._forced:
      return False
    if not ui_state.nav_destination_set:
      self._route = Route()
    elif sm.updated['navRoute']:
      coords = sm['navRoute'].coordinates
      self._route = Route([c.latitude for c in coords], [c.longitude for c in coords])
    if sm.valid['navInstruction'] and sm.alive['navInstruction']:
      self._nav_time = now
    source = latest_gps_source(sm)
    if source is not None and (sm.updated[source] or self._fix is None):
      gps = sm[source]
      bearing = gps.bearingDeg if gps.speed > 2.0 else (self._fix[3] if self._fix else gps.bearingDeg)
      self._fix = (float(gps.latitude), float(gps.longitude), float(gps.speed), float(bearing))
      self._fix_time = now
    auto = self._enabled and should_show_map(True, ui_state.navigation_enabled, ui_state.nav_destination_set, len(self._route),
                                             now - self._fix_time, now - self._nav_time)
    return nav_view_choice.show_map(auto)

  def _position(self, now: float) -> tuple[float, float, float, float]:
    """(lat, lon, speed, bearing) now: the last fix moved on by the speed since it (a fix comes every 0.1 s, a frame every 0.05 s)."""
    lat, lon, speed, bearing = self._fix
    ahead = min(max(now - self._fix_time, 0.0), 1.0) * speed if speed > 2.0 else 0.0
    th = math.radians(bearing)
    lat += ahead * math.cos(th) / 111_320.0
    lon += ahead * math.sin(th) / (111_320.0 * max(math.cos(math.radians(lat)), 0.01))
    return lat, lon, speed, bearing

  # ------------------------------------------------------------------ drawing

  def _render(self, rect: rl.Rectangle):
    now = time.monotonic()
    dt = min(max(now - self._last_draw, 0.001), 0.25)
    self._last_draw = now
    self.consumed_tap = False
    self._tile_rects = []
    if self._fix is None:
      if self._forced:  # swiped open with no GPS fix yet: no map to draw, but the places and the status
        rl.draw_rectangle_rec(rect, LOOKS[self._theme].background if self._theme in LOOKS else NIGHT_LOOK.background)
        self._draw_screen_overlay(rect, now, LOOKS.get(self._theme, NIGHT_LOOK))
      return
    lat, lon, speed, bearing = self._position(now)
    self._bearing = map_view.smooth_angle(self._bearing, bearing, dt, BEARING_TAU_S)
    target = map_view.view_zoom_for_speed(speed)
    self._zoom += (target - self._zoom) * (1.0 - math.exp(-dt / ZOOM_TAU_S))
    self._tile_zoom = map_view.pick_tile_zoom(self._zoom, self._tile_zoom)
    anchor = (rect.x + rect.width * map_view.ANCHOR[0], rect.y + rect.height * map_view.ANCHOR[1])
    self._update_theme(now, rect, lat, lon)
    look = LOOKS[self._theme]

    rl.draw_rectangle_rec(rect, look.background)
    drawn = self._draw_tiles(rect, lat, lon, anchor, now)
    self._draw_route(rect, lat, lon, anchor, look)
    self._draw_car(anchor, look)
    if not drawn:
      self._draw_loading(rect, now, look)
    rl.draw_rectangle_gradient_v(int(rect.x), int(rect.y), int(rect.width), 330, rl.Color(0, 0, 0, look.scrim_alpha), rl.Color(0, 0, 0, 0))
    self._draw_banner(rect)
    self._draw_eta(rect, look)
    self._draw_compass(rect, look)
    self._draw_attribution(rect, look)
    if self._forced:
      self._draw_screen_overlay(rect, now, look)

  # ------------------------------------------------------------------ snjvirtual C3XL: the swipe-opened screen

  def _gps_text(self, now: float) -> str:
    sm = ui_state.sm
    best = None
    for service in ('gpsLocationExternal', 'gpsLocation'):
      if sm.seen[service] and (best is None or sm.recv_time[service] > sm.recv_time[best]):
        best = service
    if best is None:
      return gps_status_text(False, 0.0, 0, None)
    gps = sm[best]
    return gps_status_text(bool(gps.hasFix), float(gps.horizontalAccuracy), int(gps.satelliteCount), now - sm.recv_time[best])

  def _online(self) -> bool | None:
    if self._internet is None:
      self._internet = InternetStatus()
    return self._internet.online

  def _draw_screen_overlay(self, rect, now: float, look: Look) -> None:
    """With no destination: the saved places as tiles (online), or "No Internet" and the GPS (offline). With one: a "No Internet"
    pill while offline, and "Waiting for GPS" until there is a position."""
    online = self._online()
    gps = self._gps_text(now)
    destination = ui_state.nav_destination_set
    if self._chosen is not None and now - self._chosen[1] > CHOSEN_SHOW_S:
      self._chosen = None
    if destination or self._chosen is not None:
      lines = []
      if online is False:
        lines.append(("No Internet", NO_INTERNET))
      if self._fix is None:
        lines.append(("Waiting for GPS", rl.WHITE))
      if self._chosen is not None and not self._routing():
        lines.append((f"Routing to {self._chosen[0]}...", rl.WHITE))
      if not ui_state.navigation_enabled:
        lines.append(("Navigation is off (Settings > Developer > Navigation)", rl.WHITE))
      if lines:
        self._draw_pill(rect, [text for text, _ in lines] + [gps], [color for _, color in lines] + [TILE_MUTED])
      return

    rl.draw_rectangle_rec(rect, SCRIM)
    x, top = rect.x + LEFT_MARGIN, rect.y + 45 + UI_CONFIG.set_speed_height + 40  # under the set-speed box
    width = rect.width - 2 * LEFT_MARGIN
    if online is False:
      self._text("No Internet", x, rect.y + rect.height * 0.36, width, 96, NO_INTERNET, FontWeight.BOLD)
      self._text(gps, x, rect.y + rect.height * 0.36 + 120, width, 44, rl.WHITE)
      self._text("Routing needs the internet: connect Wi-Fi or a hotspot.", x, rect.y + rect.height * 0.36 + 180, width, 34, TILE_MUTED)
      return
    if now - self._places_checked > PLACES_CHECK_S:
      self._places_checked = now
      self._places = load_places(EXTRA_PARAMS_DIR / "NavLocal.json")
    self._text("Where to?", x, top, width * 0.6, 64, rl.WHITE, FontWeight.BOLD)
    self._text(gps if online else f"Checking the internet... {gps}", x + width * 0.45, top + 20, width * 0.55, 32, TILE_MUTED)
    if not self._places:
      self._text("No saved places yet: save some on the phone page (http://<device>:8099).", x, top + 110, width, 38, rl.WHITE)
      return
    self._tile_rects = tile_grid(len(self._places), x, top + 100, width, rect.y + rect.height - (top + 100) - 40)
    pressed = self._press
    for (tx, ty, tw, th), place in zip(self._tile_rects, self._places, strict=False):
      down = pressed is not None and tx <= pressed[0] <= tx + tw and ty <= pressed[1] <= ty + th and self.is_pressed
      rl.draw_rectangle_rounded(rl.Rectangle(tx, ty, tw, th), 0.18, 10, TILE_PRESSED if down else TILE)
      self._text(place.name, tx + 28, ty + 26, tw - 56, 44, rl.WHITE, FontWeight.BOLD)
      self._text(self._place_detail(place), tx + 28, ty + 90, tw - 56, 30, TILE_MUTED)

  def _place_detail(self, place: Place) -> str:
    stops = len(place.destination.get("waypoints") or [])
    via = f" · via {stops} stop{'s' if stops > 1 else ''}" if stops else ""
    if self._fix is None:
      return f"Tap to navigate{via}"
    km = map_view_distance_m(self._fix[0], self._fix[1], place.destination["latitude"], place.destination["longitude"]) / 1000
    return f"{km:.1f} km away{via}" if km < 100 else f"{km:.0f} km away{via}"

  def _draw_pill(self, rect, lines: list[str], colors) -> None:
    width = min(rect.width - 2 * LEFT_MARGIN, 900.0)
    height = 30.0 + 48.0 * len(lines)
    x, y = rect.x + (rect.width - width) / 2, rect.y + rect.height * 0.30
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, width, height), 0.2, 12, rl.Color(20, 20, 22, 225))
    for i, (line, color) in enumerate(zip(lines, colors, strict=True)):
      self._text(line, x + 30, y + 18 + 48 * i, width - 60, 36, color, FontWeight.BOLD if i == 0 else FontWeight.MEDIUM)

  def _handle_mouse_press(self, pos) -> None:
    self._press = (pos.x, pos.y)

  def _handle_mouse_release(self, pos) -> None:
    press, self._press = self._press, None
    if not self._tile_rects or not is_tap(press, (pos.x, pos.y)):
      return
    i = hit_tile(self._tile_rects, pos.x, pos.y)
    if i is None or i >= len(self._places) or hit_tile(self._tile_rects, *press) != i:
      return
    place = self._places[i]
    self.consumed_tap = True
    try:
      choose_place(place, ui_state.params)
      self._chosen = (place.name, time.monotonic())
      ui_state.nav_destination_set = True  # at once: the params are read again only every few seconds
      ui_state.navigation_enabled = True
    except Exception:
      from openpilot.common.swaglog import cloudlog
      cloudlog.exception("nav map: could not set the saved place")

  def _update_theme(self, now: float, rect, lat: float, lon: float) -> None:
    """Day or night (nav_theme: the sun at the car) and the map source (the setting). The other look, or the other source, comes only
    once the tiles for what is on screen are in the cache, so the map never goes empty at dusk or at a switch (a switch of source
    waits at most SOURCE_SWITCH_WAIT_S); the tiles are another folder, so the pictures in memory are dropped at the switch."""
    source = self._source_setting
    changing = source != self._source
    if now - self._style_checked < (0.5 if changing else THEME_CHECK_S):
      return
    self._style_checked = now
    theme = pick_theme(theme_setting(), lat, lon, time.time(), system_time_trusted())  # noqa: TID251  (the sun's position: wall clock)
    style = tile_style(theme, source=source)
    if changing:
      if self._source_change_since is None:
        self._source_change_since = now
      if (now - self._source_change_since < SOURCE_SWITCH_WAIT_S and not self._tiles_ready(style, rect, lat, lon)
          and self._tiles_ready(self._store.style, rect, lat, lon)):
        return  # still coming: the map on screen stays
    elif style != self._store.style and not self._tiles_ready(style, rect, lat, lon) and self._tiles_ready(self._store.style, rect, lat, lon):
      return
    self._source_change_since = None
    filtered = night_after_dark(source, theme)
    if style != self._store.style or filtered != self._filtered or changing:
      self._store.style = style
      self._filtered = filtered
      self._textures.reset(filtered)
    self._source, self._theme = source, theme

  def _tiles_ready(self, style: str, rect, lat: float, lon: float) -> bool:
    store = TileStore(self._store.root, style)
    tile_zoom = self._tile_zoom if self._tile_zoom is not None else map_view.pick_tile_zoom(self._zoom)
    tiles = map_view.visible_tiles(lat, lon, self._bearing, self._zoom, tile_zoom, rect.width, rect.height)
    return all(store.has(tile) for tile in tiles)

  def _draw_tiles(self, rect, lat, lon, anchor, now) -> int:
    self._textures.pump(now)
    tiles = map_view.visible_tiles(lat, lon, self._bearing, self._zoom, self._tile_zoom, rect.width, rect.height)
    scale = map_view.tile_scale(self._zoom, self._tile_zoom)
    size = map_view.TILE_PX * scale
    car_x, car_y = map_view.world_px(lat, lon, self._zoom)
    used: set[Tile] = set()
    drawn = 0
    for tile in tiles:
      z, x, y = tile
      self._textures.request(tile, now)
      source = None
      entry = self._textures.get(tile)
      if entry is not None:
        used.add(tile)
        source = (entry[0], rl.Rectangle(0, 0, entry[1], entry[2]))
      elif z > map_view.MIN_TILE_ZOOM:  # not here yet: the coarser tile above it, enlarged (blurred, but not a hole)
        parent = (z - 1, x >> 1, y >> 1)
        self._textures.request(parent, now)
        entry = self._textures.get(parent)
        if entry is not None:
          used.add(parent)
          half_w, half_h = entry[1] / 2, entry[2] / 2
          source = (entry[0], rl.Rectangle((x & 1) * half_w, (y & 1) * half_h, half_w, half_h))
      if source is None:
        continue
      dx, dy = x * size - car_x, y * size - car_y  # the tile's top-left from the car, north up
      overscan = 0.75  # a hair over each edge: no seams between turned tiles
      dst = rl.Rectangle(anchor[0], anchor[1], size + 2 * overscan, size + 2 * overscan)
      rl.draw_texture_pro(source[0], source[1], dst, rl.Vector2(-dx + overscan, -dy + overscan), -self._bearing, rl.WHITE)
      drawn += 1
    self._textures.trim(used)
    return drawn

  def _draw_route(self, rect, lat, lon, anchor, look: Look) -> None:
    if len(self._route) < 2:
      return
    route_lat, route_lon = self._route.ahead(lat, lon, self._bearing, ROUTE_AHEAD_M)
    if len(route_lat) < 1:
      return
    x, y = map_view.to_screen(route_lat, route_lon, lat, lon, self._bearing, self._zoom, anchor)
    points = np.vstack([np.array([anchor]), np.stack([x, y], axis=1)])
    points = map_view.thin(map_view.cut_at_radius(points, anchor, MAX_COORD), 5.0)
    width = max(14.0, min(26.0, 6.0 / map_view.meters_per_px(lat, self._zoom)))  # about a lane's width, within sensible limits
    draw_polygon(rect, map_view.ribbon(points, width + 8.0), look.route_outline)
    draw_polygon(rect, map_view.ribbon(points, width), look.route_fill)
    destination = self._destination(lat, lon, anchor)
    if destination is not None:
      rl.draw_circle_v(rl.Vector2(*destination), 26, rl.WHITE)
      rl.draw_circle_v(rl.Vector2(*destination), 20, PIN_RED)
      rl.draw_circle_v(rl.Vector2(*destination), 7, rl.WHITE)

  def _destination(self, lat, lon, anchor) -> tuple[float, float] | None:
    end_lat, end_lon = self._route.lat[-1], self._route.lon[-1]
    x, y = map_view.to_screen(end_lat, end_lon, lat, lon, self._bearing, self._zoom, anchor)
    if math.hypot(x - anchor[0], y - anchor[1]) > MAX_COORD:
      return None
    return float(x), float(y)

  def _draw_car(self, anchor, look: Look) -> None:
    rl.draw_circle_v(rl.Vector2(*anchor), 46, look.car_halo)

    def shape(scale):
      return np.array([[anchor[0], anchor[1] - 36 * scale], [anchor[0] - 25 * scale, anchor[1] + 26 * scale],
                       [anchor[0], anchor[1] + 12 * scale], [anchor[0] + 25 * scale, anchor[1] + 26 * scale]], dtype=np.float32)
    draw_polygon(self._rect, shape(1.28), rl.WHITE)
    draw_polygon(self._rect, shape(1.0), look.car_fill)

  def _text(self, text: str, x: float, y: float, width: float, size: int, color, weight=FontWeight.MEDIUM) -> None:
    """Latin text, or Chinese through the CJK font (as the panel does): never ?????."""
    if not text:
      return
    if has_cjk(text):
      if self._cjk.draw(text, x, y, width, size, color):
        return
      text = ascii_only(text)
    gui_label(rl.Rectangle(x, y, width, size + 8), text, size, color, weight, alignment_vertical=TextAlignmentVertical.TOP)

  def _routing(self) -> bool:
    return ui_state.sm.valid['navInstruction'] and ui_state.sm.alive['navInstruction']

  def _camera_badge(self) -> bool:
    """The blue speed-camera badge (a HUD part) is on screen: it sits below the set-speed box, where the card would go."""
    data = ui_state.sm.data
    return 'speedCameraSP' in data and bool(data['speedCameraSP'].active) and bool(ui_state.sm.alive['speedCameraSP'])

  @staticmethod
  def _maneuvers(instruction) -> list[tuple[float, str, str]]:
    """(distance from now, type, modifier) of the maneuvers ahead, nearest first; [] where navd doesn't say."""
    try:
      return [(float(m.distance), m.type, m.modifier) for m in instruction.allManeuvers]
    except (AttributeError, KeyError):
      return []

  def _glyph(self, cx: float, cy: float, k: float, modifier: str, kind: str = '', color=rl.WHITE) -> None:
    """The maneuver symbol: the turn arrow, or a pin for the arrival."""
    if kind == 'arrive':
      rl.draw_circle_v(rl.Vector2(cx, cy), 15 * k, PIN_RED)
      rl.draw_circle_v(rl.Vector2(cx, cy), 6 * k, rl.WHITE)
      return
    points = [rl.Vector2(cx + k * px, cy + k * py) for px, py in arrow_shape(modifier)]
    for a, b in zip(points[:-1], points[1:], strict=True):
      rl.draw_line_ex(a, b, 4.8 * k, color)
    for point in points:
      rl.draw_circle_v(point, 2.4 * k, color)

  @staticmethod
  def _lanes(instruction) -> list[tuple[str, bool]]:
    """(direction, the route uses this lane) of each lane, left to right, from navd's banner lanes; [] when Mapbox gives none."""
    try:
      lanes = []
      for lane in instruction.lanes:
        direction = str(lane.activeDirection) if lane.active and str(lane.activeDirection) != 'none' else \
          (str(lane.directions[0]) if len(lane.directions) else 'none')
        lanes.append((direction, bool(lane.active)))
      return lanes[:MAX_LANES]
    except (AttributeError, KeyError, IndexError):
      return []

  def _draw_lanes(self, x: float, y: float, lanes: list[tuple[str, bool]]) -> None:
    """snjvirtual C3XL: lane guidance under the card, as Google Maps shows it: the lanes the route uses bright, the others dim."""
    box_w, box_h, gap = 70.0, 76.0, 8.0
    width = len(lanes) * (box_w + gap) + gap
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, width, box_h + 2 * gap), 0.25, 10, LANE_BOX)
    for i, (direction, active) in enumerate(lanes):
      cx = x + gap + i * (box_w + gap) + box_w / 2
      self._glyph(cx, y + gap + box_h / 2, 1.6, LANE_MODIFIERS.get(direction, "straight"), color=rl.WHITE if active else LANE_OFF)

  def _draw_banner(self, rect) -> None:
    """Google-style, left under the set-speed box: a green card with the arrow, the distance and the street or exit; under it, when
    the next maneuver follows soon after, a darker "Then (arrow) 300 m"."""
    if not self._routing():
      return
    instruction = ui_state.sm['navInstruction']
    x, y = rect.x + LEFT_MARGIN, rect.y + 45 + UI_CONFIG.set_speed_height + 30
    if self._camera_badge():
      y += CAMERA_BADGE_SPACE
    width = min(CARD_WIDTH, rect.width * 0.36)
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, width, CARD_HEIGHT), 0.16, 12, BANNER)
    self._glyph(x + 80, y + CARD_HEIGHT / 2, 2.6, instruction.maneuverModifier, instruction.maneuverType)
    text_x, text_w = x + 160, width - 180
    self._text(format_distance(max(0, instruction.maneuverDistance)), text_x, y + 14, text_w, 64, rl.WHITE, FontWeight.BOLD)
    self._text(instruction.maneuverPrimaryText or '', text_x, y + 88, text_w, 36, rl.WHITE, FontWeight.BOLD)
    self._text(instruction.maneuverSecondaryText or '', text_x, y + 128, text_w, 30, MUTED)

    maneuvers = self._maneuvers(instruction)
    below = y + CARD_HEIGHT + 10
    lanes = self._lanes(instruction)
    if len(lanes) >= 2 and any(active for _, active in lanes):
      self._draw_lanes(x, below, lanes)
      below += 76.0 + 16.0 + 10
    if len(maneuvers) >= 2 and 0 <= maneuvers[1][0] - maneuvers[0][0] < THEN_GAP_M:
      gap, kind, modifier = maneuvers[1][0] - maneuvers[0][0], maneuvers[1][1], maneuvers[1][2]
      pill = rl.Rectangle(x, below, min(width, 380.0), 70)
      rl.draw_rectangle_rounded(pill, 0.5, 12, BANNER_THEN)
      self._text("Then", pill.x + 28, pill.y + 17, 90, 34, rl.WHITE, FontWeight.BOLD)
      self._glyph(pill.x + 156, pill.y + pill.height / 2, 1.3, modifier, kind)
      self._text(format_distance(gap), pill.x + 200, pill.y + 19, pill.width - 220, 32, MUTED)

  def _draw_eta(self, rect, look: Look) -> None:
    """Bottom left (the driver-monitoring icon is further left): the arrival time, then the minutes and the distance left."""
    if not self._routing():
      return
    instruction = ui_state.sm['navInstruction']
    minutes = max(1, round(max(0.0, instruction.timeRemaining) / 60))
    left = f"{minutes} min · {format_distance(max(0, instruction.distanceRemaining))}"
    if system_time_trusted():
      arrival = time.localtime(time.time() + max(0.0, instruction.timeRemaining))  # noqa: TID251  (a clock time: wall clock)
      big, label, small = f"{arrival.tm_hour:02d}:{arrival.tm_min:02d}", "arrival", left
    else:
      big, label, small = str(minutes), "min left", format_distance(max(0, instruction.distanceRemaining))
    try:
      from openpilot.selfdrive.ui.sunnypilot.onroad.developer_ui import get_bottom_dev_ui_offset
      lift = get_bottom_dev_ui_offset()
    except Exception:
      lift = 0
    width, height = 560.0, 132.0
    x, y = rect.x + 250, rect.y + rect.height - height - 28 - lift
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, width, height), 0.28, 12, look.card)
    self._text(big, x + 32, y + 12, 220, 60, look.card_text, FontWeight.BOLD)
    self._text(label, x + 32 + 33 * len(big) + 22, y + 33, 220, 32, look.card_muted)  # right after the big text (60 px digits)
    self._text(small, x + 32, y + 82, width - 60, 34, look.card_muted)

  def _draw_compass(self, rect, look: Look) -> None:
    """Top right: where north is, turning with the map (the map is heading up)."""
    cx, cy, radius = rect.x + rect.width - 110, rect.y + 135, 46.0
    rl.draw_circle_v(rl.Vector2(cx, cy), radius + 4, rl.Color(0, 0, 0, 70))
    rl.draw_circle_v(rl.Vector2(cx, cy), radius, look.card)
    theta = -math.radians(self._bearing)
    ux, uy = math.sin(theta), -math.cos(theta)  # north, on the screen
    px, py = -uy * radius * 0.28, ux * radius * 0.28
    tip = radius * 0.78
    for sign, color in ((-1, COMPASS_SOUTH), (1, COMPASS_NORTH)):
      points = np.array([[cx + sign * ux * tip, cy + sign * uy * tip], [cx + px, cy + py], [cx - px, cy - py]], dtype=np.float32)
      draw_polygon(self._rect, points, color)

  def _draw_attribution(self, rect, look: Look) -> None:
    """Bottom right: where the map comes from (OpenStreetMap's licence asks for it, and so does Mapbox's)."""
    text = attribution(self._source)
    try:
      from openpilot.selfdrive.ui.sunnypilot.onroad.developer_ui import get_bottom_dev_ui_offset
      lift = get_bottom_dev_ui_offset()
    except Exception:
      lift = 0
    width, height = 12.0 * len(text) + 28, 34.0
    x, y = rect.x + rect.width - width - 14, rect.y + rect.height - height - 10 - lift
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, width, height), 0.4, 8, rl.Color(look.card.r, look.card.g, look.card.b, 190))
    self._text(text, x + 14, y + 5, width - 20, 21, look.card_muted)

  def _draw_loading(self, rect, now, look: Look) -> None:
    if now - self._status_checked > STATUS_CHECK_S:
      self._status_checked = now
      state, text = read_status(EXTRA_PARAMS_DIR / "MapTiles.json")
      self._status_text = "Map service not running" if state == "not_running" else text
    self._text("Loading the map...", rect.x + 40, rect.y + rect.height * 0.40, rect.width - 80, 54, look.card_text, FontWeight.BOLD)
    self._text(self._status_text, rect.x + 40, rect.y + rect.height * 0.40 + 70, rect.width - 80, 32, look.card_muted)

  def close(self) -> None:
    self._textures.close()
    self._cjk.close()
