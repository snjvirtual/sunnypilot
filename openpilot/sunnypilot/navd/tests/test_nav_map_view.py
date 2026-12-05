"""The full-screen navigation map widget, run for real (its own show/render code, the real HUD-facing hook in AugmentedRoadView and the
real settings row) against the PC stand-ins for raylib and the message bus: when it shows, what it draws, and what it never does."""
import math
import time
from types import SimpleNamespace as NS

import numpy as np
import pytest
import raylib_nb as rl

from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.sunnypilot.navd import map_view as mv
from openpilot.sunnypilot.navd import tile_cache as tc

nmv = pytest.importorskip("openpilot.selfdrive.ui.onroad.nav_map_view")
log_capnp = pytest.importorskip("openpilot.cereal").log
ui_state = nmv.ui_state

CAR = (25.0330, 121.5654)
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 300
RECT = rl.Rectangle(0, 0, 2160, 1080)


def make_instruction(maneuvers=((420.0, "turn", "right"), (620.0, "turn", "left"))):
  """A real navInstruction (the schema's own types), as navd sends it."""
  instruction = log_capnp.Event.new_message().init("navInstruction")
  instruction.maneuverDistance = 420.0
  instruction.maneuverType = "turn"
  instruction.maneuverModifier = "right"
  instruction.maneuverPrimaryText = "Exit 35"
  instruction.maneuverSecondaryText = "Zhongshan Fwy"
  instruction.timeRemaining = 900.0
  instruction.distanceRemaining = 12_300.0
  instruction.allManeuvers = [{"distance": d, "type": t, "modifier": m} for d, t, m in maneuvers]
  return instruction


class FakeSM:
  """Just what the widget reads from a SubMaster."""

  def __init__(self):
    now = time.monotonic()
    names = ["gpsLocation", "gpsLocationExternal", "navInstruction", "navRoute"]
    self.valid = dict.fromkeys(names, True)
    self.alive = dict.fromkeys(names, True)
    self.updated = dict.fromkeys(names, False)
    self.recv_time = dict.fromkeys(names, now)
    self.logMonoTime = dict.fromkeys(names, 1)
    self.data = {
      "gpsLocation": NS(hasFix=False, latitude=0.0, longitude=0.0, speed=0.0, bearingDeg=0.0),
      "gpsLocationExternal": NS(hasFix=True, latitude=CAR[0], longitude=CAR[1], speed=14.0, bearingDeg=90.0),
      "navRoute": NS(coordinates=[NS(latitude=CAR[0], longitude=CAR[1] + i * 10 / 101_000.0) for i in range(300)]),
      "navInstruction": make_instruction(),
    }

  def __getitem__(self, key):
    return self.data[key]


@pytest.fixture
def world(tmp_path, monkeypatch):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path / "extra")
  c3xl_settings.set_nav_fullscreen_enabled(True)
  sm = FakeSM()
  sm.updated["gpsLocationExternal"] = sm.updated["navRoute"] = True
  monkeypatch.setattr(ui_state, "sm", sm)
  monkeypatch.setattr(ui_state, "navigation_enabled", True, raising=False)
  monkeypatch.setattr(ui_state, "nav_destination_set", True, raising=False)
  monkeypatch.setattr(ui_state, "is_metric", True, raising=False)
  monkeypatch.setattr(nmv, "EXTRA_PARAMS_DIR", tmp_path / "extra")
  store = tc.TileStore(tmp_path / "tiles", "mapbox/navigation-night-v1")
  textures = nmv.TileTextures(store, decode=lambda path: np.zeros((8, 8, 3), np.uint8), threaded=False)
  view = nmv.NavMapView(store, textures)
  view._style_checked = time.monotonic() + 1e6  # keep the test's style, don't read the device's style file
  return NS(view=view, sm=sm, store=store, textures=textures)


def record(monkeypatch):
  """Everything the widget draws, in order."""
  log = []
  for name in ("draw_texture_pro", "draw_circle_v", "draw_rectangle_rounded", "draw_rectangle_rec", "draw_line_ex",
               "draw_rectangle_gradient_v"):
    monkeypatch.setattr(rl, name, lambda *a, _n=name, **k: log.append((_n, a)))
  monkeypatch.setattr(rl.cpu, "polygon", lambda pts, *a: log.append(("polygon", (np.array(pts),))), raising=False)
  texts = []
  monkeypatch.setattr(nmv, "gui_label", lambda rect, text, *a, **k: texts.append(text))
  monkeypatch.setattr(nmv, "tile_style", lambda theme: tc_style(theme))
  return log, texts


def tc_style(theme):
  """The device's style files are not read by the tests: the standard day and night styles."""
  from openpilot.sunnypilot.navd import nav_theme
  return nav_theme.tile_style(theme, "/nonexistent/MapboxStyle")


def test_the_map_shows_only_with_the_switch_a_destination_a_route_and_a_position(world):
  assert world.view.show()
  world.sm.updated["gpsLocationExternal"] = world.sm.updated["navRoute"] = False
  assert world.view.show()  # a quiet frame keeps it

  c3xl_settings.set_nav_fullscreen_enabled(False)
  world.view._enabled_checked = -1e9
  assert not world.view.show()  # the switch is off: the camera, even with a route
  c3xl_settings.set_nav_fullscreen_enabled(True)
  world.view._enabled_checked = -1e9
  assert world.view.show()

  ui_state.nav_destination_set = False
  assert not world.view.show() and len(world.view._route) == 0  # no destination: no route, the camera
  ui_state.nav_destination_set = True
  assert not world.view.show()  # the route is gone until navd sends it again
  world.sm.updated["navRoute"] = True
  assert world.view.show()


def test_a_long_gap_in_position_or_navigation_gives_the_camera_back_a_short_one_does_not(world):
  assert world.view.show()
  world.sm.updated["gpsLocationExternal"] = world.sm.updated["navRoute"] = False  # nothing new arrives from here on
  now = time.monotonic()
  world.view._fix_time = now - 10
  assert world.view.show()  # a tunnel
  world.view._fix_time = now - 20
  assert not world.view.show()
  world.view._fix_time = now
  world.view._nav_time = now - 20
  world.sm.alive["navInstruction"] = False
  assert world.view.show()  # a reroute
  world.view._nav_time = now - 40
  assert not world.view.show()


def test_no_gps_fix_at_all_is_the_camera(world):
  world.sm.data["gpsLocationExternal"].hasFix = False
  world.view._fix = None
  assert not world.view.show()


def test_it_draws_the_tiles_turned_to_the_heading_the_route_the_car_and_the_banner(world, monkeypatch):
  assert world.view.show()
  zoom = mv.pick_tile_zoom(mv.view_zoom_for_speed(14.0))
  car_tile = mv.tile_of(*CAR, zoom)
  world.store.write(car_tile, PNG)
  log, texts = record(monkeypatch)
  world.view._bearing = 90.0
  world.view._tile_zoom = zoom
  world.view._zoom = mv.view_zoom_for_speed(14.0)
  world.view.render(RECT)
  world.view.render(RECT)  # the first frame uploads the tile, the second draws it
  log.clear()
  texts.clear()
  world.view.render(RECT)

  tiles = [args for name, args in log if name == "draw_texture_pro"]
  assert tiles, "the cached tile of the car was not drawn"
  tex, src, dst, origin, rotation, tint = tiles[0]
  assert abs(rotation + 90.0) < 3.0  # heading east: the map is turned a quarter turn the other way, east up
  assert (dst.x, dst.y) == (RECT.width * 0.5, RECT.height * 0.72)  # turned about the car
  assert dst.width > 100
  polygons = [a[0] for name, a in log if name == "polygon"]
  assert len(polygons) >= 4  # route outline and fill, the car's white and blue
  route = polygons[0]
  assert route[:, 1].min() < RECT.height * 0.72 - 300  # the route runs ahead of the car: up the screen
  assert any("Exit 35" in t for t in texts) and any("420" in t for t in texts) and any("min" in t for t in texts)
  assert any(name == "draw_circle_v" for name, _ in log)


def test_heading_east_the_route_goes_straight_up_the_screen(world, monkeypatch):
  assert world.view.show()
  log, _ = record(monkeypatch)
  world.view._bearing = 90.0
  world.view._zoom, world.view._tile_zoom = 16.0, 16
  world.view.render(RECT)
  route = next(a[0] for name, a in log if name == "polygon")
  assert abs(route[:, 0].mean() - RECT.width * 0.5) < 40  # on the car's centre line
  assert route[:, 1].min() < 0.72 * RECT.height - 400  # and running up the screen


def test_without_a_tile_it_says_so_and_still_shows_the_route_and_the_car(world, monkeypatch):
  assert world.view.show()
  log, texts = record(monkeypatch)
  world.view.render(RECT)
  assert any("Loading the map" in t for t in texts)
  assert not any(name == "draw_texture_pro" for name, _ in log)
  assert any(name == "polygon" for name, _ in log)


def test_a_missing_parent_tile_is_drawn_in_place_of_the_finer_one(world, monkeypatch):
  assert world.view.show()
  world.view._tile_zoom, world.view._zoom = 16, 15.9
  world.view._bearing = 0.0
  fine = mv.visible_tiles(*CAR, 0.0, 15.9, 16, RECT.width, RECT.height)[0]
  parent = (15, fine[1] >> 1, fine[2] >> 1)
  world.store.write(parent, PNG)
  log, _ = record(monkeypatch)
  for _ in range(3):
    log.clear()
    world.view.render(RECT)
  quarter = [a for name, a in log if name == "draw_texture_pro" and a[1].width == 4]  # a quarter of the 8 px stand-in picture
  assert quarter, "no enlarged parent tile was drawn"


def test_a_damaged_tile_is_removed_and_not_retried_at_once(world):
  tile = (16, 1, 1)
  world.store.write(tile, PNG)
  world.textures._decode = lambda path: None
  world.textures.request(tile, 100.0)
  world.textures.pump(100.0)
  assert not world.store.has(tile)  # removed: maptiled fetches it again
  world.store.write(tile, PNG)
  world.textures.request(tile, 110.0)
  assert tile not in world.textures._pending  # not at once
  world.textures.request(tile, 140.0)
  assert tile in world.textures._pending


def test_one_texture_reaches_the_gpu_per_frame_and_old_ones_are_freed(world, monkeypatch):
  for i in range(60):
    world.store.write((16, 1, i), PNG)
    world.textures.request((16, 1, i), 100.0)
  freed = []
  monkeypatch.setattr(rl, "unload_texture", lambda t: freed.append(t))
  world.textures.pump(100.0)
  assert len(world.textures._textures) == 1
  for _ in range(59):
    world.textures.pump(100.0)
  assert len(world.textures._textures) == 60
  world.textures.trim({(16, 1, 59)})
  assert len(world.textures._textures) == nmv.MAX_TEXTURES and len(freed) == 60 - nmv.MAX_TEXTURES
  assert (16, 1, 59) in world.textures._textures  # the one in use stays


def test_dead_reckoning_moves_the_car_between_fixes(world):
  assert world.view.show()
  view = world.view
  view._fix = (25.0, 121.5, 20.0, 90.0)  # 20 m/s east
  view._fix_time = 100.0
  lat, lon, _, _ = view._position(100.05)  # 50 ms later: a metre
  assert abs(lat - 25.0) < 1e-7
  assert abs((lon - 121.5) * 111_320 * math.cos(math.radians(25.0)) - 1.0) < 0.05
  lat, lon, _, _ = view._position(130.0)  # a lost fix: moves on for one second at most
  assert abs((lon - 121.5) * 111_320 * math.cos(math.radians(25.0)) - 20.0) < 0.5
  view._fix = (25.0, 121.5, 0.5, 90.0)
  assert view._position(100.5)[:2] == (25.0, 121.5)  # standing: no drift


def test_the_decision_function_alone():
  assert nmv.should_show_map(True, True, True, 50, 0.1, 0.5)
  assert not nmv.should_show_map(False, True, True, 50, 0.1, 0.5)
  assert not nmv.should_show_map(True, False, True, 50, 0.1, 0.5)  # Navigation (Alpha) off
  assert not nmv.should_show_map(True, True, False, 50, 0.1, 0.5)
  assert not nmv.should_show_map(True, True, True, 1, 0.1, 0.5)
  assert not nmv.should_show_map(True, True, True, 0, 0.1, 0.5)
  assert not nmv.should_show_map(True, True, True, 50, 16.0, 0.5)
  assert not nmv.should_show_map(True, True, True, 50, 0.1, 31.0)


def test_the_arrow_points_the_way():
  assert nmv.arrow_shape("straight")[1] == (0, -12) and nmv.arrow_shape("")[0] == (0, 14)
  right, left = nmv.arrow_shape("right"), nmv.arrow_shape("slight left")
  assert right[3][0] > 0 > left[3][0]  # the head of the arrow is on the side of the turn


# ---------------------------------------------------------------------------------- the real road view and the real settings row

@pytest.fixture(scope="module")
def window():
  from openpilot.system.ui.lib.application import gui_app
  gui_app.init_window("test")
  return gui_app


def road_view(world, monkeypatch):
  """The real AugmentedRoadView with the real map widget; the camera and the other overlays are recorded, not drawn."""
  from openpilot.selfdrive.ui.onroad import augmented_road_view as arv
  view = arv.AugmentedRoadView()
  view.nav_map_view = world.view
  calls = []
  for name in ("model_renderer", "_hud_renderer", "alert_renderer", "driver_state_renderer", "navigation_panel"):
    setattr(view, name, NS(render=lambda rect, _n=name: calls.append(_n)))
  monkeypatch.setattr(arv.CameraView, "_render", lambda self, rect: calls.append("camera"))
  monkeypatch.setattr(arv.AugmentedRoadView, "_switch_stream_if_needed", lambda self, sm: None)
  monkeypatch.setattr(arv.AugmentedRoadView, "_update_calibration", lambda self: None)
  monkeypatch.setattr(arv.AugmentedRoadViewSP, "update_fade_out_bottom_overlay", lambda self, rect: calls.append("fade"))
  monkeypatch.setattr(ui_state, "started", True, raising=False)
  original = world.view._render
  monkeypatch.setattr(world.view, "_render", lambda rect: (calls.append("map"), original(rect)))
  return view, calls


def test_the_road_view_puts_the_map_in_place_of_the_camera_and_keeps_the_hud_and_alerts(world, window, monkeypatch):
  view, calls = road_view(world, monkeypatch)
  view._render(rl.Rectangle(0, 0, 2160, 1080))
  assert calls == ["map", "_hud_renderer", "alert_renderer", "driver_state_renderer"]  # no camera, no model path, no small panel


def test_the_road_view_keeps_the_camera_with_the_switch_off_or_no_route(world, window, monkeypatch):
  view, calls = road_view(world, monkeypatch)
  full = ["camera", "model_renderer", "fade", "_hud_renderer", "navigation_panel", "alert_renderer", "driver_state_renderer"]
  c3xl_settings.set_nav_fullscreen_enabled(False)
  world.view._enabled_checked = -1e9
  view._render(rl.Rectangle(0, 0, 2160, 1080))
  assert calls == full

  c3xl_settings.set_nav_fullscreen_enabled(True)
  world.view._enabled_checked = -1e9
  monkeypatch.setattr(ui_state, "nav_destination_set", False, raising=False)  # switch on, but no route
  calls.clear()
  view._render(rl.Rectangle(0, 0, 2160, 1080))
  assert calls == ["camera", "model_renderer", "fade", "_hud_renderer", "alert_renderer", "driver_state_renderer"]


def test_a_view_without_a_map_widget_is_the_old_view(world, window, monkeypatch):
  view, calls = road_view(world, monkeypatch)
  view.nav_map_view = None  # a build without C3XL
  view._render(rl.Rectangle(0, 0, 2160, 1080))
  assert calls[0] == "camera" and "map" not in calls


def test_the_display_setting_row_reads_and_writes_the_switch(window, tmp_path, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import display
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  monkeypatch.setattr(display, "C3XL", True)
  layout = display.DisplayLayout()
  row = layout._nav_fullscreen
  assert row is not None and row.title == "Full-Screen Navigation Map" and not c3xl_settings.nav_fullscreen_enabled()
  row.action_item.toggle._handle_mouse_release(None)  # a tap
  assert c3xl_settings.nav_fullscreen_enabled() and (tmp_path / "NavFullScreenMap").exists()
  row.action_item.toggle._handle_mouse_release(None)
  assert not c3xl_settings.nav_fullscreen_enabled()
  c3xl_settings.set_nav_fullscreen_enabled(True)  # changed elsewhere: the row follows
  layout._update_state()
  assert row.action_item.get_state()
  monkeypatch.setattr(display, "C3XL", False)
  assert display.DisplayLayout()._nav_fullscreen is None  # not on other hardware


def test_the_switch_defaults_to_off_and_survives_a_missing_folder(tmp_path, monkeypatch):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path / "nothing" / "here")
  assert not c3xl_settings.nav_fullscreen_enabled()
  c3xl_settings.set_nav_fullscreen_enabled(True)
  assert c3xl_settings.nav_fullscreen_enabled()
  c3xl_settings.set_nav_fullscreen_enabled(False)
  c3xl_settings.set_nav_fullscreen_enabled(False)  # twice is fine
  assert not c3xl_settings.nav_fullscreen_enabled()


# ---------------------------------------------------------------------------------- the look: cards, compass, day and night

def rounded_cards(log):
  return [a[0] for name, a in log if name == "draw_rectangle_rounded"]


def test_the_maneuver_card_is_under_the_set_speed_box_with_a_then_hint_when_the_next_one_is_close(world, monkeypatch):
  assert world.view.show()
  log, texts = record(monkeypatch)
  world.view._bearing = 90.0
  world.view.render(RECT)
  card, pill = rounded_cards(log)[:2]
  assert (card.x, card.y) == (60, 45 + 204 + 30)  # the HUD's left edge, below the set-speed box (which ends at y = 249)
  assert pill.y > card.y + card.height and pill.x == card.x  # the "Then" strip hangs under the card
  assert "Then" in texts and "200 m" in texts  # 620 m - 420 m between the two maneuvers


def test_no_then_hint_when_the_next_maneuver_is_far_or_unknown(world, monkeypatch):
  assert world.view.show()
  for maneuvers in (((420.0, "turn", "right"), (2420.0, "turn", "left")), ((420.0, "turn", "right"),), ()):
    world.sm.data["navInstruction"] = make_instruction(maneuvers)
    log, texts = record(monkeypatch)
    world.view.render(RECT)
    assert "Then" not in texts and len(rounded_cards(log)) == 2  # only the maneuver card and the arrival card


def test_the_card_makes_room_for_the_speed_camera_badge(world, monkeypatch):
  assert world.view.show()
  log, _ = record(monkeypatch)
  world.view.render(RECT)
  free_y = rounded_cards(log)[0].y
  world.sm.data["speedCameraSP"] = NS(active=True)
  world.sm.alive["speedCameraSP"] = True
  log.clear()
  world.view.render(RECT)
  assert rounded_cards(log)[0].y == free_y + nmv.CAMERA_BADGE_SPACE  # the badge is 190 high at y = 279: the card is below it
  world.sm.data["speedCameraSP"] = NS(active=False)
  log.clear()
  world.view.render(RECT)
  assert rounded_cards(log)[0].y == free_y


def test_the_arrival_card_gives_the_clock_time_or_the_minutes_without_a_trusted_clock(world, monkeypatch):
  assert world.view.show()
  _, texts = record(monkeypatch)
  monkeypatch.setattr(nmv, "system_time_trusted", lambda: True)
  world.view.render(RECT)
  assert "arrival" in texts and any(t.count(":") == 1 and len(t) == 5 for t in texts)  # HH:MM
  assert "15 min · 12.3 km" in texts
  monkeypatch.setattr(nmv, "system_time_trusted", lambda: False)
  texts.clear()
  world.view.render(RECT)
  assert "arrival" not in texts and "min left" in texts and "15" in texts


def test_the_compass_needle_turns_with_the_map(world, monkeypatch):
  assert world.view.show()
  log, _ = record(monkeypatch)
  center = (RECT.width - 110, 135)

  def north_tip(bearing):
    world.view._bearing = bearing
    world.sm.data["gpsLocationExternal"].bearingDeg = bearing
    log.clear()
    world.view.render(RECT)
    needles = [a[0] for name, a in log if name == "polygon" and abs(a[0][:, 0].mean() - center[0]) < 60 and abs(a[0][:, 1].mean() - center[1]) < 60]
    return needles[-1][0]  # the north half is drawn last: its first point is the tip

  tip = north_tip(0.0)
  assert abs(tip[0] - center[0]) < 1 and tip[1] < center[1] - 30  # heading north: north is up
  tip = north_tip(90.0)
  assert tip[0] < center[0] - 30 and abs(tip[1] - center[1]) < 1  # heading east: north is to the left
  tip = north_tip(180.0)
  assert tip[1] > center[1] + 30  # heading south: north is down


def test_the_look_follows_day_and_night_but_waits_for_the_other_styles_tiles(world, monkeypatch):
  from openpilot.sunnypilot.navd import nav_theme
  assert world.view.show()
  log, _ = record(monkeypatch)
  view, store = world.view, world.store
  view._bearing, view._zoom, view._tile_zoom = 90.0, 16.0, 16
  night_tiles = mv.visible_tiles(*CAR, 90.0, 16.0, 16, RECT.width, RECT.height)
  for tile in night_tiles:
    store.write(tile, PNG)
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "day")
  view._style_checked = -1e9
  view.render(RECT)
  assert store.style == nav_theme.NIGHT_STYLE and view._theme == "night"  # the day tiles aren't here yet: the night map stays
  assert view._textures._textures or view._textures._pending  # and is not thrown away

  day = tc.TileStore(store.root, nav_theme.DAY_STYLE)
  for tile in night_tiles:
    day.write(tile, PNG)
  generation = view._textures._generation
  view._style_checked = -1e9
  log.clear()
  view.render(RECT)
  assert store.style == nav_theme.DAY_STYLE and view._theme == "day"
  assert view._textures._generation == generation + 1  # the night pictures were dropped
  assert any(name == "draw_rectangle_rec" and a[1] == nmv.DAY_LOOK.background for name, a in log)  # the light background

  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "night")
  night = tc.TileStore(store.root, nav_theme.NIGHT_STYLE)
  for tile in night_tiles:
    night.discard(tile)
  view._style_checked = -1e9
  view.render(RECT)
  assert store.style == nav_theme.DAY_STYLE and view._theme == "day"  # dusk, but the night tiles are gone: the complete day map stays


def test_with_no_tiles_in_either_style_the_new_look_is_taken_so_that_it_gets_fetched(world, monkeypatch):
  from openpilot.sunnypilot.navd import nav_theme
  assert world.view.show()
  record(monkeypatch)
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "day")
  world.view._style_checked = -1e9
  world.view.render(RECT)
  assert world.store.style == nav_theme.DAY_STYLE and world.view._theme == "day"  # maptiled fetches this style now


def test_a_picture_decoded_for_the_old_style_is_never_shown_after_a_reset(world, monkeypatch):
  tile = (16, 1, 1)
  world.store.write(tile, PNG)
  world.textures.request(tile, 100.0)  # decoded at once (not threaded) and waiting for the GPU upload
  world.textures.reset()
  world.textures.pump(100.0)
  assert world.textures.get(tile) is None and tile not in world.textures._pending
  world.textures.request(tile, 100.0)  # the tile can be asked for again
  world.textures.pump(100.0)
  assert world.textures.get(tile) is not None
