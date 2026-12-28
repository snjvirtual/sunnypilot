"""The full-screen navigation map widget, run for real (its own show/render code, the real HUD-facing hook in AugmentedRoadView and the
real settings row) against the PC stand-ins for raylib and the message bus: when it shows, what it draws, and what it never does."""
import json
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
    names = ["gpsLocation", "gpsLocationExternal", "navInstruction", "navRoute", "carState", "modelV2", "radarState"]
    self.seen = dict.fromkeys(names, True)
    self.valid = dict.fromkeys(names, True)
    self.alive = dict.fromkeys(names, True)
    self.updated = dict.fromkeys(names, False)
    self.recv_time = dict.fromkeys(names, now)
    self.logMonoTime = dict.fromkeys(names, 1)
    self.data = {
      "gpsLocation": NS(hasFix=False, latitude=0.0, longitude=0.0, speed=0.0, bearingDeg=0.0, horizontalAccuracy=0.0, satelliteCount=0),
      "gpsLocationExternal": NS(hasFix=True, latitude=CAR[0], longitude=CAR[1], speed=14.0, bearingDeg=90.0, horizontalAccuracy=4.0,
                                satelliteCount=11),
      "navRoute": NS(coordinates=[NS(latitude=CAR[0], longitude=CAR[1] + i * 10 / 101_000.0) for i in range(300)]),
      "navInstruction": make_instruction(),
      "carState": NS(vEgo=14.0, gearShifter="drive"),
      "modelV2": NS(velocity=NS(x=[14.0] * 33), position=NS(x=[14.0 * i * 0.3 for i in range(33)])),
      "radarState": NS(leadOne=NS(present=False, dRel=0.0), leadTwo=NS(present=False, dRel=0.0)),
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
  monkeypatch.setattr(nmv.nav_view_choice, "mode", nmv.nav_view_choice.mode.AUTO)  # no swipe yet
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
  monkeypatch.setattr(nmv, "tile_style", lambda theme, source="mapbox": tc_style(theme, source))
  return log, texts


def tc_style(theme, source="mapbox"):
  """The device's style files are not read by the tests: the standard day and night styles."""
  from openpilot.sunnypilot.navd import nav_theme
  return nav_theme.tile_style(theme, "/nonexistent/MapboxStyle", source)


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
  for name in ("model_renderer", "_hud_renderer", "alert_renderer", "driver_state_renderer", "navigation_panel", "guidance_panel"):
    setattr(view, name, NS(render=lambda rect, _n=name: calls.append(_n), visible_now=lambda: True, panel_height=lambda width: 400.0))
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
  full = ["camera", "model_renderer", "fade", "_hud_renderer", "guidance_panel", "alert_renderer", "driver_state_renderer"]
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
  """The big rounded cards (not the thin attribution chip at the bottom right)."""
  return [a[0] for name, a in log if name == "draw_rectangle_rounded" and a[0].height > 60]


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


# ---------------------------------------------------------------------------------- the map source: Mapbox or OpenStreetMap

def choose_source(world, name):
  """What Settings > Display > Map Source does, and the view's next look at the setting."""
  c3xl_settings.set_nav_map_source(name)
  world.view._enabled_checked = -1e9
  world.view.show()
  world.view._style_checked = -1e9


def screen_tiles(world):
  world.view._bearing, world.view._zoom, world.view._tile_zoom = 90.0, 16.0, 16
  return mv.visible_tiles(*CAR, 90.0, 16.0, 16, RECT.width, RECT.height)


def test_choosing_another_source_keeps_the_map_until_its_tiles_are_stored_then_replaces_it(world, monkeypatch):
  from openpilot.sunnypilot.navd import nav_theme
  from openpilot.sunnypilot.navd import tile_sources as ts
  assert world.view.show()
  log, texts = record(monkeypatch)
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "night")
  for tile in screen_tiles(world):
    world.store.write(tile, PNG)
  view = world.view
  choose_source(world, "osm")
  texts.clear()
  view.render(RECT)
  assert view._source == "mapbox" and world.store.style == nav_theme.NIGHT_STYLE  # the OpenStreetMap tiles are not here yet
  assert ts.attribution("mapbox") in texts and ts.attribution("osm") not in texts  # and the map on screen says what it is

  osm = tc.TileStore(world.store.root, ts.OSM_STYLE)
  for tile in screen_tiles(world):
    osm.write(tile, PNG)
  generation = view._textures._generation
  view._style_checked = -1e9
  texts.clear()
  view.render(RECT)
  assert view._source == "osm" and world.store.style == ts.OSM_STYLE
  assert view._textures._generation == generation + 1  # the Mapbox pictures were dropped
  assert ts.attribution("osm") in texts and ts.attribution("mapbox") not in texts


def test_a_source_that_cannot_deliver_is_taken_after_the_wait_and_the_screen_says_why(world, monkeypatch):
  from openpilot.sunnypilot.navd import tile_sources as ts
  assert world.view.show()
  log, texts = record(monkeypatch)
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "night")
  for tile in screen_tiles(world):
    world.store.write(tile, PNG)
  view = world.view
  choose_source(world, "osm")
  view.render(RECT)
  assert view._source == "mapbox" and view._source_change_since is not None  # waiting
  view._source_change_since -= nmv.SOURCE_SWITCH_WAIT_S + 1.0
  view._style_checked = -1e9
  texts.clear()
  view.render(RECT)
  assert view._source == "osm" and any("Loading the map" in t for t in texts)  # what was chosen is what is shown
  assert ts.attribution("osm") in texts and view._source_change_since is None


def test_with_no_tiles_at_all_the_chosen_source_is_taken_at_once(world, monkeypatch):
  record(monkeypatch)
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "night")
  assert world.view.show()
  choose_source(world, "osm")
  world.view.render(RECT)
  assert world.view._source == "osm" and world.store.style == "osm"  # maptiled fetches it now


def write_usage(tmp_path, static_tiles, limit=180_000):
  """The saved Mapbox counts of this month (what maptiled writes) and the limit."""
  import json
  import time

  from openpilot.sunnypilot.navd import mapbox_usage
  month = mapbox_usage.month_of(time.time())  # noqa: TID251  (the counts' month is the wall-clock month)
  (tmp_path / "MapboxUsage.json").write_text(json.dumps({"month": month, "counts": {"static_tiles": static_tiles}}))
  (tmp_path / "MapboxLimits.json").write_text(json.dumps({"static_tiles": limit}))
  mapbox_usage._blocked_cache.clear()


def test_at_mapbox_monthly_tile_limit_the_screen_shows_openstreetmap_and_goes_back_with_the_month(world, monkeypatch, tmp_path):
  record(monkeypatch)
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "night")
  assert world.view.show()
  choose_source(world, "mapbox")
  write_usage(tmp_path, static_tiles=180_000)  # the limit is reached
  world.view._enabled_checked = -1e9
  world.view.show()
  assert world.view._source_setting == "osm"  # the choice is still Mapbox: Settings shows it
  assert c3xl_settings.nav_map_source() == "mapbox"
  world.view._style_checked = -1e9
  world.view.render(RECT)
  assert world.view._source == "osm" and world.store.style == "osm"  # maptiled fetches OpenStreetMap's now
  write_usage(tmp_path, static_tiles=5)  # a new month, or a raised limit: back to what was chosen
  world.view._enabled_checked = -1e9
  world.view.show()
  assert world.view._source_setting == "mapbox"


def test_the_view_starts_with_the_source_that_is_set(tmp_path, monkeypatch, window):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  c3xl_settings.set_nav_map_source("osm")
  view = nmv.NavMapView(tc.TileStore(tmp_path / "t", "osm"), nmv.TileTextures(tc.TileStore(tmp_path / "t", "osm"), threaded=False))
  assert view._source == view._source_setting == "osm"
  view.close()


def test_the_default_view_reads_the_cache_where_maptiled_writes_it(tmp_path, monkeypatch, window):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  monkeypatch.setattr(nmv, "TileTextures", lambda store, **k: NS(store=store, close=lambda: None))
  view = nmv.NavMapView()
  assert view._store.root == tc.TILE_ROOT


def test_openstreetmap_is_decoded_dark_after_dark_and_as_it_is_by_day(world, monkeypatch):
  uploads = []
  monkeypatch.setattr(rl, "update_texture", lambda texture, rgb: uploads.append(np.array(rgb)))
  world.textures._decode = lambda path: np.full((8, 8, 3), 255, np.uint8)  # a white picture
  record(monkeypatch)
  assert world.view.show()
  tiles = screen_tiles(world)
  choose_source(world, "osm")
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "night")
  osm = tc.TileStore(world.store.root, "osm")
  for tile in tiles:
    osm.write(tile, PNG)
  for _ in range(4):
    world.view._style_checked = -1e9
    world.view.render(RECT)
  assert world.view._source == "osm" and world.view._theme == "night" and uploads
  assert all(u.max() < 40 for u in uploads)  # white paper became a dark map

  uploads.clear()
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "day")
  generation = world.textures._generation
  for _ in range(4):
    world.view._style_checked = -1e9
    world.view.render(RECT)
  assert world.view._theme == "day" and world.store.style == "osm"  # the same tiles
  assert world.textures._generation == generation + 1 and uploads and all(u.min() == 255 for u in uploads)  # redone light


def test_mapbox_night_tiles_are_never_filtered(world, monkeypatch):
  uploads = []
  monkeypatch.setattr(rl, "update_texture", lambda texture, rgb: uploads.append(np.array(rgb)))
  world.textures._decode = lambda path: np.full((8, 8, 3), 255, np.uint8)
  record(monkeypatch)
  monkeypatch.setattr(nmv, "pick_theme", lambda *a: "night")
  assert world.view.show()
  for tile in screen_tiles(world):
    world.store.write(tile, PNG)
  for _ in range(4):
    world.view._style_checked = -1e9
    world.view.render(RECT)
  assert uploads and all(u.min() == 255 for u in uploads)  # Mapbox has its own night style: the picture is shown as it is


def test_the_display_row_shows_with_the_map_on_and_writes_the_choice(window, tmp_path, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import display
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  monkeypatch.setattr(display, "C3XL", True)
  layout = display.DisplayLayout()
  row = layout._nav_source
  assert row is not None and row.title == "Map Source" and row.action_item.selected_button == 0
  layout._update_state()
  assert not row.is_visible  # the map is off: nothing to choose
  c3xl_settings.set_nav_fullscreen_enabled(True)
  layout._update_state()
  assert row.is_visible
  row.action_item.callback(1)  # a tap on OpenStreetMap
  assert c3xl_settings.nav_map_source() == "osm" and (tmp_path / "NavMapSource").read_text() == "osm"
  row.action_item.callback(0)
  assert c3xl_settings.nav_map_source() == "mapbox"
  c3xl_settings.set_nav_map_source("osm")  # changed elsewhere: the row follows
  layout._update_state()
  assert row.action_item.selected_button == 1
  monkeypatch.setattr(display, "C3XL", False)
  assert display.DisplayLayout()._nav_source is None  # not on other hardware


# ---------------------------------------------------------------------------------- warnings stay visible over the map

def real_alert_road_view(world, monkeypatch, size, status, text1, text2):
  """The real road view with the real map and the real AlertRenderer, a real selfdriveState with an alert, and every draw call recorded."""
  from openpilot.selfdrive.ui.onroad import alert_renderer
  from openpilot.system.ui.lib.application import gui_app
  view, calls = road_view(world, monkeypatch)
  state = log_capnp.Event.new_message().init("selfdriveState")
  state.alertSize, state.alertStatus, state.alertText1, state.alertText2 = size, status, text1, text2
  world.sm.valid["selfdriveState"] = world.sm.alive["selfdriveState"] = world.sm.updated["selfdriveState"] = True
  world.sm.recv_time["selfdriveState"] = time.monotonic()
  world.sm.data["selfdriveState"] = state
  monkeypatch.setattr(ui_state, "received_since_started", lambda name: True, raising=False)
  monkeypatch.setattr(ui_state, "started_time", time.monotonic(), raising=False)
  monkeypatch.setattr(gui_app, "sunnypilot_ui", lambda: False)
  view.alert_renderer = alert_renderer.AlertRenderer()
  tile = mv.tile_of(*CAR, mv.pick_tile_zoom(mv.view_zoom_for_speed(14.0)))
  world.store.write(tile, PNG)
  log, texts = record(monkeypatch)
  for name in ("draw_text_ex", "draw_rectangle_lines_ex", "draw_rectangle_rounded_lines_ex"):
    monkeypatch.setattr(rl, name, lambda *a, _n=name, **k: log.append((_n, a)))
  return view, log, alert_renderer


@pytest.mark.parametrize("size", ["small", "mid", "full"])
def test_a_critical_alert_is_drawn_over_the_whole_map_and_the_border_after_it(world, window, monkeypatch, size):
  view, log, alert_renderer = real_alert_road_view(world, monkeypatch, size, "critical", "BRAKE!", "Risk of Collision")
  for _ in range(3):
    log.clear()
    view._render(RECT)
  names = [name for name, _ in log]
  assert "draw_texture_pro" in names and "polygon" in names  # the map was there
  last_map = max(i for i, name in enumerate(names) if name in ("draw_texture_pro", "polygon", "draw_circle_v"))
  last_card = max(i for i, (name, a) in enumerate(log) if name == "draw_rectangle_rounded" and a[0].height < 200 and a[0].y > 900)
  colour = alert_renderer.ALERT_COLORS[alert_renderer.AlertStatus.critical]
  backgrounds = [i for i, (name, a) in enumerate(log)
                 if (name == "draw_rectangle_rounded" and a[3] == colour) or (name == "draw_rectangle_rec" and a[1] == colour)]
  assert backgrounds, "the alert's red background was not drawn"
  assert min(backgrounds) > last_map and min(backgrounds) > last_card  # over the map, its cards and its attribution
  if size == "full":
    rect = next(a[0] for name, a in log if name == "draw_rectangle_rec" and a[1] == colour)
    assert rect.width == RECT.width - 2 * nmv_border() and rect.height == RECT.height - 2 * nmv_border()  # the whole picture
  else:
    rect = next(a[0] for name, a in log if name == "draw_rectangle_rounded" and a[3] == colour)
    assert rect.y + rect.height > RECT.height - 80 and rect.width > RECT.width - 200  # the strip along the bottom
  texts = [a[1] for name, a in log if name == "draw_text_ex" and a[1]]
  assert any("BRAKE" in t for t in texts)
  assert names[-1] == "draw_rectangle_rounded_lines_ex" and "draw_rectangle_lines_ex" in names  # the status border is the last thing drawn
  assert names.index("draw_rectangle_lines_ex") > max(backgrounds)


def nmv_border():
  from openpilot.selfdrive.ui import UI_BORDER_SIZE
  return UI_BORDER_SIZE


@pytest.mark.parametrize("status", ["normal", "userPrompt", "critical"])
def test_every_alert_status_draws_its_own_colour_over_the_map(world, window, monkeypatch, status):
  view, log, alert_renderer = real_alert_road_view(world, monkeypatch, "mid", status, "Take Control", "Steering Temporarily Unavailable")
  view._render(RECT)
  colour = alert_renderer.ALERT_COLORS[getattr(alert_renderer.AlertStatus, status)]
  assert any(name == "draw_rectangle_rounded" and a[3] == colour for name, a in log)
  assert any(name == "draw_text_ex" and a[1] and "Take Control" in a[1] for name, a in log)


def test_no_alert_leaves_the_map_clear(world, window, monkeypatch):
  view, log, alert_renderer = real_alert_road_view(world, monkeypatch, "none", "normal", "", "")
  view._render(RECT)
  colours = list(alert_renderer.ALERT_COLORS.values())
  assert not any(name == "draw_rectangle_rounded" and a[3] in colours for name, a in log)


# ---------------------------------------------------------------------------------------------------- snjvirtual C3XL: swipe-opened map

def forced(world, monkeypatch, online=True, destination=False):
  from openpilot.sunnypilot.navd import nav_screen
  monkeypatch.setattr(nmv.nav_view_choice, "mode", nav_screen.NavView.MAP)
  monkeypatch.setattr(ui_state, "nav_destination_set", destination, raising=False)
  world.view._internet = NS(online=online)
  return nav_screen


def save_places(world, tmp_path):
  (tmp_path / "extra").mkdir(exist_ok=True)
  (tmp_path / "extra" / "NavLocal.json").write_text(json.dumps({"places": {
    "work": {"name": "Work", "destination": {"latitude": 25.05, "longitude": 121.57}},
    "gym": {"name": "Gym", "destination": {"latitude": 25.02, "longitude": 121.54}},
  }}))
  world.view._places_checked = -1e9


def test_a_swipe_left_shows_the_map_with_the_switch_off_and_no_route(world, monkeypatch):
  c3xl_settings.set_nav_fullscreen_enabled(False)
  world.view._enabled_checked = -1e9
  assert not world.view.show()
  forced(world, monkeypatch)
  assert world.view.show()  # the switch is off and there is no destination: the swipe wins
  nav_screen = __import__("openpilot.sunnypilot.navd.nav_screen", fromlist=["x"])
  monkeypatch.setattr(nmv.nav_view_choice, "mode", nav_screen.NavView.NORMAL)
  c3xl_settings.set_nav_fullscreen_enabled(True)
  world.view._enabled_checked = -1e9
  monkeypatch.setattr(ui_state, "nav_destination_set", True, raising=False)
  world.sm.updated["navRoute"] = True
  assert not world.view.show()  # swiped right: the camera, even with the switch on and a route


def test_no_destination_and_online_lists_the_saved_places_and_a_tap_navigates(world, monkeypatch, tmp_path):
  forced(world, monkeypatch)
  save_places(world, tmp_path)
  log, texts = record(monkeypatch)
  world.view.show()
  world.view._render(RECT)
  assert "Where to?" in texts and "Gym" in texts and "Work" in texts
  assert any("km away" in t for t in texts)
  rects = world.view._tile_rects
  assert len(rects) == 2

  chosen = []
  monkeypatch.setattr(nmv, "choose_place", lambda place, params: chosen.append(place.name))
  x, y = rects[1][0] + 20, rects[1][1] + 20
  world.view._handle_mouse_press(NS(x=x, y=y))
  world.view._handle_mouse_release(NS(x=x + 5, y=y + 3))
  assert chosen == ["Work"] and world.view.consumed_tap  # sorted by name: Gym, Work
  assert ui_state.nav_destination_set

  chosen.clear()
  world.view._handle_mouse_press(NS(x=x, y=y))
  world.view._handle_mouse_release(NS(x=x - 400, y=y))  # the end of a swipe, not a tap
  assert chosen == []


def test_offline_says_no_internet_and_the_gps(world, monkeypatch, tmp_path):
  forced(world, monkeypatch, online=False)
  save_places(world, tmp_path)
  log, texts = record(monkeypatch)
  world.view.show()
  world.view._render(RECT)
  assert "No Internet" in texts and any(t.startswith("GPS: ") for t in texts) and "Gym" not in texts
  assert world.view._tile_rects == []


def test_offline_with_a_destination_keeps_the_map_and_adds_a_no_internet_pill(world, monkeypatch):
  forced(world, monkeypatch, online=False, destination=True)
  log, texts = record(monkeypatch)
  world.sm.updated["navRoute"] = True
  world.view.show()
  world.view._render(RECT)
  assert "No Internet" in texts and "Where to?" not in texts
  assert any(name == "draw_texture_pro" or name == "polygon" for name, _ in log)  # the map is still drawn under it


def test_swiped_open_with_no_gps_fix_shows_the_places_and_the_gps_state(world, monkeypatch, tmp_path):
  forced(world, monkeypatch)
  save_places(world, tmp_path)
  world.sm.data["gpsLocationExternal"].hasFix = False
  world.view._fix = None
  log, texts = record(monkeypatch)
  world.view.show()
  world.view._render(RECT)
  assert "Gym" in texts and any("GPS:" in t for t in texts) and any("Tap to navigate" in t for t in texts)


def test_the_road_view_draws_an_amber_glow_when_stopping_for_a_light(world, window, monkeypatch):
  from openpilot.sunnypilot.c3xl.traffic_stop import StopGlow
  view, calls = road_view(world, monkeypatch)
  lines = []
  monkeypatch.setattr(rl, "draw_rectangle_rounded_lines_ex", lambda rect, r, s, width, color: lines.append((width, color)))
  view.traffic_stop.update = lambda *a, **k: StopGlow.AMBER
  view._render(RECT)
  assert len(lines) >= 4 and lines[0][1].r == 255 and lines[0][1].g == 176  # the border, then the glow layers
  lines.clear()
  view.traffic_stop.update = lambda *a, **k: StopGlow.NONE
  view._render(RECT)
  assert len(lines) == 1  # the normal border only


def test_the_road_view_toggles_the_sidebar_on_a_tap_but_not_on_a_swipe_or_a_tile(world, window, monkeypatch):
  from openpilot.selfdrive.ui.onroad import augmented_road_view as arv
  monkeypatch.setattr(arv, "C3XL", True)
  view, _ = road_view(world, monkeypatch)
  toggles = []
  view.set_click_callback(lambda: toggles.append(1))
  view._handle_mouse_press(NS(x=500, y=500))
  view._handle_mouse_release(NS(x=505, y=502))
  assert toggles == [1]
  view._handle_mouse_press(NS(x=1500, y=500))
  view._handle_mouse_release(NS(x=700, y=520))  # a swipe
  assert toggles == [1]
  world.view.consumed_tap = True
  view._handle_mouse_press(NS(x=500, y=500))
  view._handle_mouse_release(NS(x=500, y=500))  # a saved-place tile took it
  assert toggles == [1]


def test_the_main_layout_turns_swipes_into_the_choice_and_shows_the_map_offroad(world, window, monkeypatch):
  from openpilot.selfdrive.ui.layouts import main as main_layout
  from openpilot.sunnypilot.navd import nav_screen
  from openpilot.system.ui.lib.application import MouseEvent, MousePos, gui_app
  monkeypatch.setattr(main_layout, "C3XL", True)
  layout = main_layout.MainLayout.__new__(main_layout.MainLayout)
  rendered = []
  layout._layouts = {main_layout.MainState.ONROAD: NS(nav_map_view=world.view),
                     main_layout.MainState.HOME: NS(render=lambda rect: rendered.append("home"))}
  layout._current_mode = main_layout.MainState.HOME
  layout._sidebar = NS(is_visible=True)
  layout._sidebar_rect = rl.Rectangle(0, 0, 300, 1080)
  layout._content_rect = rl.Rectangle(300, 0, 1860, 1080)
  layout._rect = RECT
  layout._swipe = nav_screen.SwipeDetector()
  layout._swipe_start_ok = False
  layout._enabled = True
  monkeypatch.setattr(ui_state, "is_body", False, raising=False)

  def flick(x0, x1):
    events = [MouseEvent(MousePos(x0, 500), 0, True, False, True, 0.0), MouseEvent(MousePos(x1, 510), 0, False, True, False, 0.2)]
    monkeypatch.setattr(type(gui_app), "mouse_events", property(lambda self: events))
    layout._handle_swipes()

  flick(1800, 1000)
  assert nmv.nav_view_choice.forced
  drawn = []
  monkeypatch.setattr(world.view, "render", lambda rect: drawn.append(rect))
  layout._render_main_content = main_layout.MainLayout._render_main_content.__get__(layout)
  monkeypatch.setattr(main_layout.MainLayout, "_render_main_content", main_layout.MainLayout._render_main_content)
  layout._sidebar = NS(is_visible=True, render=lambda rect: None)
  layout._render_main_content()
  assert drawn and rendered == []  # offroad: the map instead of home

  flick(500, 1400)
  assert not nmv.nav_view_choice.forced
  layout._render_main_content()
  assert rendered == ["home"]

  flick(200, 1200)  # starts on the sidebar: the sidebar's, not a swipe (it would be a swipe right: nothing to tell apart)
  assert not nmv.nav_view_choice.forced
  layout._sidebar = NS(is_visible=True, render=lambda rect: None)
  flick(250, 1250)
  flick(1250, 250)  # starts on the content, ends over the sidebar: a swipe left
  assert nmv.nav_view_choice.forced
  flick(500, 1400)
  assert not nmv.nav_view_choice.forced

  layout._current_mode = main_layout.MainState.SETTINGS
  flick(1800, 1000)
  assert not nmv.nav_view_choice.forced  # never in Settings


def test_lane_guidance_is_drawn_under_the_card(world, monkeypatch):
  instruction = make_instruction()
  instruction.lanes = [{"directions": ["straight"], "active": False}, {"directions": ["straight", "right"], "active": True,
                                                                        "activeDirection": "right"}, {"directions": ["right"], "active": True}]
  world.sm.data["navInstruction"] = instruction
  log, _ = record(monkeypatch)
  world.view.show()
  world.view._render(RECT)
  boxes = [a[0] for name, a in log if name == "draw_rectangle_rounded" and a[3] == nmv.LANE_BOX]
  assert len(boxes) == 2 and boxes[0].height == 92 and boxes[1].y > boxes[0].y + boxes[0].height  # the lanes, then "Then ..." below
  colors = [a[3] for name, a in log if name == "draw_line_ex"]  # (start, end, width, colour)
  assert any(c == nmv.LANE_OFF for c in colors)  # the lane the route doesn't use, dimmed
  assert world.view._lanes(instruction) == [("straight", False), ("right", True), ("right", True)]
  assert world.view._lanes(make_instruction()) == []  # Mapbox gave none: no row


def test_road_camera_view_off_draws_no_camera_but_keeps_the_rest(world, window, monkeypatch):
  view, calls = road_view(world, monkeypatch)
  view.nav_map_view = None
  view._camera_mode = c3xl_settings.ROAD_CAMERA_VIEW_OFF
  monkeypatch.setattr(type(view), "_switch_stream_if_needed", lambda self, sm: None)
  monkeypatch.setattr(type(view), "_calc_frame_matrix", lambda self, rect: calls.append("matrix"))
  import openpilot.selfdrive.ui.onroad.augmented_road_view as arv
  monkeypatch.setattr(arv, "C3XL", True)
  view._object_renderer = NS(render=lambda mr: calls.append("objects"))
  view._render(rl.Rectangle(0, 0, 2160, 1080))
  assert "camera" not in calls and "matrix" in calls
  assert calls.index("model_renderer") < calls.index("objects") < calls.index("_hud_renderer")
  assert calls.index("model_renderer") < calls.index("_hud_renderer") and "alert_renderer" in calls
