"""Day and night for the full-screen map: the sun's height from the clock and the position (checked against figures known on their own),
the choice, the style files, and that maptiled fetches the style the UI will show."""
import datetime as dt

import pytest

from openpilot.sunnypilot.navd import maptiled, nav_theme
from openpilot.sunnypilot.navd.map_view import Route

TAIPEI = (25.0330, 121.5654)


def utc(*args) -> float:
  return dt.datetime(*args, tzinfo=dt.UTC).timestamp()


def test_the_sun_is_overhead_at_the_equinox_noon_on_the_equator():
  # 2026-03-20, 12:00 UTC at 0N 0E: the equation of time is about -7 minutes, so the sun is 1.9 degrees past its peak
  assert 87.5 < nav_theme.solar_elevation_deg(0.0, 0.0, utc(2026, 3, 20, 12)) < 89.5


def test_the_sun_at_taipei_in_december():
  assert 41.0 < nav_theme.solar_elevation_deg(*TAIPEI, utc(2026, 12, 5, 4)) < 44.0  # near local noon: 90 - (25.0 + 22.4) = 42.6
  assert nav_theme.solar_elevation_deg(*TAIPEI, utc(2026, 12, 5, 16)) < -80.0  # local midnight: about -87
  assert abs(nav_theme.solar_elevation_deg(*TAIPEI, utc(2026, 12, 5, 9, 5))) < 2.5  # about sunset (17:05 local)


def test_auto_follows_the_sun_with_a_margin_after_sunset():
  day, after_sunset, dusk_over, dark = utc(2026, 12, 5, 4), utc(2026, 12, 5, 9, 10), utc(2026, 12, 5, 9, 20), utc(2026, 12, 5, 13)
  assert nav_theme.pick_theme("auto", *TAIPEI, day, True) == "day"
  assert nav_theme.pick_theme("auto", *TAIPEI, after_sunset, True) == "day"  # 10 minutes after sunset (sun at -2.1): still day
  assert nav_theme.pick_theme("auto", *TAIPEI, dusk_over, True) == "night"  # sun at -4.2
  assert nav_theme.pick_theme("auto", *TAIPEI, dark, True) == "night"


def test_auto_without_a_position_or_a_right_clock_is_night_and_a_forced_setting_wins():
  noon = utc(2026, 12, 5, 4)
  assert nav_theme.pick_theme("auto", None, None, noon, True) == "night"
  assert nav_theme.pick_theme("auto", *TAIPEI, noon, False) == "night"
  assert nav_theme.pick_theme("day", None, None, noon, False) == "day"
  assert nav_theme.pick_theme("night", *TAIPEI, noon, True) == "night"


def test_the_setting_file(tmp_path):
  path = tmp_path / "NavMapTheme"
  assert nav_theme.theme_setting(path) == "auto"  # no file
  for text, expected in (("day\n", "day"), (" NIGHT ", "night"), ("auto", "auto"), ("sepia", "auto"), ("", "auto")):
    path.write_text(text)
    assert nav_theme.theme_setting(path) == expected


def test_the_style_is_the_navigation_day_or_night_style_unless_the_user_has_their_own(tmp_path):
  none = str(tmp_path / "MapboxStyle")
  assert nav_theme.tile_style("day", none) == "mapbox/navigation-day-v1"
  assert nav_theme.tile_style("night", none) == "mapbox/navigation-night-v1"
  (tmp_path / "MapboxStyle").write_text("someone/abc123\n")
  assert nav_theme.tile_style("day", none) == nav_theme.tile_style("night", none) == "someone/abc123"
  (tmp_path / "MapboxStyle").write_text("not a style")
  assert nav_theme.tile_style("day", none) == "mapbox/navigation-day-v1"  # a bad file is ignored


def test_maptiled_fetches_the_style_the_ui_shows(monkeypatch):
  monkeypatch.setattr(nav_theme, "theme_setting", lambda *a: "auto")
  monkeypatch.setattr(maptiled, "theme_setting", lambda *a: "auto")
  monkeypatch.setattr(maptiled, "tile_style", lambda theme, source="mapbox": nav_theme.tile_style(theme, "/nonexistent/MapboxStyle", source))
  noon, midnight = utc(2026, 12, 5, 4), utc(2026, 12, 5, 16)
  assert maptiled.style_for(TAIPEI, Route(), noon, True) == "mapbox/navigation-day-v1"
  assert maptiled.style_for(TAIPEI, Route(), midnight, True) == "mapbox/navigation-night-v1"
  route = Route([TAIPEI[0], TAIPEI[0] + 0.001], [TAIPEI[1], TAIPEI[1]])
  assert maptiled.style_for(None, route, noon, True) == "mapbox/navigation-day-v1"  # no GPS yet: the start of the route stands in
  assert maptiled.style_for(None, Route(), noon, True) == "mapbox/navigation-night-v1"  # nothing known: the old look
  assert maptiled.style_for(TAIPEI, Route(), noon, False) == "mapbox/navigation-night-v1"  # the clock isn't right


@pytest.mark.parametrize("lat", [-80.0, -45.0, 0.0, 45.0, 80.0])
def test_the_elevation_stays_in_range_over_a_year(lat):
  for day in range(0, 365, 15):
    for hour in range(0, 24, 3):
      e = nav_theme.solar_elevation_deg(lat, 10.0, utc(2026, 1, 1) + day * 86400 + hour * 3600)
      assert -90.0 <= e <= 90.0
