"""The swipe, the view choice, the saved-place tiles and the status lines behind the full-screen navigation screen."""
import json
from types import SimpleNamespace as NS

from openpilot.sunnypilot.navd import nav_screen as ns


def swipe(det, x0, y0, x1, y1, seconds=0.25, steps=5):
  out = det.feed(0, x0, y0, True, False, 0.0)
  for i in range(1, steps):
    assert det.feed(0, x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps, False, False, seconds * i / steps) is None
  return out or det.feed(0, x1, y1, False, True, seconds)


def test_a_right_to_left_flick_is_left_and_left_to_right_is_right():
  det = ns.SwipeDetector()
  assert swipe(det, 1600, 500, 900, 520) == ns.LEFT
  assert swipe(det, 400, 500, 1200, 450) == ns.RIGHT


def test_taps_drags_vertical_scrolls_and_other_fingers_are_not_swipes():
  det = ns.SwipeDetector()
  assert swipe(det, 800, 500, 810, 505) is None  # a tap
  assert swipe(det, 800, 200, 900, 900) is None  # a scroll
  assert swipe(det, 1600, 500, 900, 500, seconds=2.5) is None  # a slow drag
  assert swipe(det, 1600, 500, 1500, 500) is None  # too short
  assert det.feed(1, 1600, 500, True, False, 0.0) is None and det.feed(1, 900, 500, False, True, 0.2) is None
  assert det.feed(0, 900, 500, False, True, 0.2) is None  # a release without a press


def test_is_tap():
  assert ns.is_tap((100, 100), (110, 120))
  assert not ns.is_tap((100, 100), (300, 100))
  assert not ns.is_tap(None, (100, 100))


def test_the_choice_follows_the_last_swipe():
  choice = ns.NavViewChoice()
  assert choice.show_map(True) and not choice.show_map(False)  # no swipe yet: the switch and the route decide
  assert choice.swipe(ns.LEFT, now=1.0) and choice.forced
  assert choice.show_map(False)  # the map, even with the switch off and no route
  assert not choice.swipe(ns.LEFT, now=2.0)
  assert choice.swipe(ns.RIGHT, now=3.0) and not choice.forced
  assert not choice.show_map(True)  # the camera, even with the switch on and a route
  assert not choice.swipe(None)


def write_store(path, places):
  path.write_text(json.dumps({"sessions": {}, "places": places, "key": "k" * 20}))


def test_saved_places_come_from_the_phone_pages_file_by_name(tmp_path):
  f = tmp_path / "NavLocal.json"
  write_store(f, {
    "work": {"name": "Work", "destination": {"latitude": 25.04, "longitude": 121.56}},
    "home": {"name": "home", "destination": {"latitude": 25.01, "longitude": 121.50, "waypoints": [{"latitude": 25.0, "longitude": 121.5}]}},
    "bad": {"name": "Broken", "destination": {"latitude": "x"}},
    "none": {"name": "No destination"},
  })
  places = ns.load_places(f)
  assert [p.name for p in places] == ["home", "Work"]
  assert places[0].destination["waypoints"]
  assert ns.load_places(tmp_path / "missing.json") == []
  (tmp_path / "junk.json").write_text("{")
  assert ns.load_places(tmp_path / "junk.json") == []


def test_tiles_fit_the_area_and_taps_find_them():
  rects = ns.tile_grid(5, 60, 300, 2040, 700)
  assert len(rects) == 5
  for x, y, w, h in rects:
    assert 60 <= x and x + w <= 2100.01 and 300 <= y and y + h <= 1000.01
  assert ns.hit_tile(rects, rects[3][0] + 5, rects[3][1] + 5) == 3
  assert ns.hit_tile(rects, 10, 10) is None
  assert len(ns.tile_grid(40, 0, 0, 2000, 400)) < 40  # cut where the rows run out
  assert ns.tile_grid(0, 0, 0, 100, 100) == []
  assert len(ns.tile_grid(3, 0, 0, 500, 1000)) == 3  # a narrow area: one column


def test_choosing_a_place_sets_the_destination_turns_navigation_on_and_logs():
  class Params:
    def __init__(self):
      self.values = {"NavigationEnabled": False}

    def get(self, key):
      return self.values.get(key)

    def put(self, key, value, block=False):
      self.values[key] = value

    def get_bool(self, key):
      return bool(self.values.get(key))

    def put_bool(self, key, value, block=False):
      self.values[key] = value
  params, lines = Params(), []
  place = ns.Place("work", "Work", {"latitude": 25.04, "longitude": 121.56})
  ns.choose_place(place, params, log=lambda *a: lines.append(a))
  assert params.values["NavDestination"] == place.destination and params.values["NavigationEnabled"] is True
  assert "Work" in lines[0][0] and lines[0][3] == place.destination


def test_gps_status_text():
  assert ns.gps_status_text(False, 0, 0, None) == "GPS: no signal"
  assert ns.gps_status_text(True, 3, 12, 0.2) == "GPS: good fix (±3 m, 12 satellites)"
  assert ns.gps_status_text(True, 45, 4, 0.2).startswith("GPS: weak fix")
  assert ns.gps_status_text(False, 0, 5, 0.5) == "GPS: searching, 5 satellites"
  assert ns.gps_status_text(True, 3, 12, 60) == "GPS: no signal"  # nothing for a minute


def test_internet_status_uses_the_tcp_check_without_a_thread(monkeypatch):
  from openpilot.sunnypilot.navd import sourcelogd
  status = ns.InternetStatus(start=False)
  assert status.online is None
  status._check.connect = lambda addr, timeout: NS(close=lambda: None)
  status._check.check_once()
  assert status.online is True
  def fail(addr, timeout):
    raise OSError("unreachable")
  status._check.connect = fail
  status._check.check_once()
  assert status.online is False
  assert sourcelogd.CHECK_HOST == "api.mapbox.com"  # no personal data: the map host only


# ---------------------------------------------------------------------------------------------------- New UI

def test_guidance_mode_follows_navd():
  from openpilot.sunnypilot.navd import nav_screen as ns
  assert ns.guidance_mode(True, "routing") == ns.GUIDE
  assert ns.guidance_mode(True, "offline") == ns.GUIDE and ns.guidance_badge("offline") == ns.OFFLINE_BADGE
  assert ns.guidance_mode(True, "offline_off_route") == ns.HIDDEN  # no route to guide by: nothing shown
  assert ns.guidance_mode(False, "gps_paused") == ns.PAUSED
  assert ns.guidance_mode(False, "requesting") == ns.STATUS
  assert ns.guidance_badge("routing") == ""


def test_the_cancel_tile_names_the_saved_place():
  from openpilot.sunnypilot.navd import nav_screen as ns
  places = [ns.Place("gym", "Gym", {"latitude": 25.02, "longitude": 121.50})]
  assert ns.destination_name({"latitude": 25.0201, "longitude": 121.5001}, places) == "Gym"
  assert ns.destination_name({"latitude": 25.1, "longitude": 121.5}, places) == "the destination"
  assert ns.destination_name({"latitude": 25.1, "longitude": 121.5, "place_name": "Station"}, places) == "Station"
  assert ns.destination_name(None, places) == "the destination"


def test_the_right_sidebar_comes_only_with_the_left_one_on_the_driving_screen():
  from openpilot.sunnypilot.navd.nav_screen import show_right_sidebar
  assert show_right_sidebar(True, True, True, True, True)
  assert not show_right_sidebar(True, True, False, True, True)  # left sidebar closed
  assert not show_right_sidebar(True, False, True, True, True)  # New UI off
  assert not show_right_sidebar(True, True, True, False, True)  # not the driving screen
  assert not show_right_sidebar(True, True, True, True, False)  # navigation off


def test_time_left_and_arrival():
  from openpilot.sunnypilot.navd.nav_screen import arrival_clock, minutes_left
  assert minutes_left(10) == "1 min" and minutes_left(23 * 60) == "23 min" and minutes_left(95 * 60) == "1 h 35"
  import time
  t = time.mktime((2026, 12, 16, 18, 0, 0, 0, 0, -1))
  assert arrival_clock(42 * 60, now=t) == "18:42"


def test_cancel_route_clears_the_destination():
  from openpilot.sunnypilot.navd.nav_screen import cancel_route
  store, logged = {"NavDestination": {"latitude": 1.0, "longitude": 2.0}}, []

  class P:
    def get(self, k):
      return store.get(k)

    def remove(self, k):
      store.pop(k, None)
  cancel_route(P(), log=lambda *a: logged.append(a))
  assert "NavDestination" not in store and logged
