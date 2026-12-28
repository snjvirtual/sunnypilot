"""Map sources of the full-screen navigation map (Settings > Display > Map Source): the setting, the OpenStreetMap fetcher (four 256 px
tiles stitched into one app tile, only whole pictures stored, polite), the freshness of stored tiles, and what keeps the cache on the
device and in use."""
import io
import os
import time
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest
from PIL import Image

from openpilot.common.basedir import BASEDIR
from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.sunnypilot.navd import nav_theme
from openpilot.sunnypilot.navd import tile_cache as tc
from openpilot.sunnypilot.navd import tile_sources as ts

TILE = (15, 27000, 14000)
DAY_SECONDS = 24 * 3600.0


def png(color=(200, 200, 200), size=256) -> bytes:
  out = io.BytesIO()
  Image.new("RGB", (size, size), color).save(out, "PNG")
  return out.getvalue()


def ok(content=None):
  return NS(status_code=200, content=content if content is not None else png(), headers={"Content-Type": "image/png"})


def failure(status):
  return NS(status_code=status, content=b"", headers={})


class Clock:
  def __init__(self):
    self.t = 1000.0

  def __call__(self):
    return self.t


def osm_fetcher(tmp_path, replies, clock=None, **kwargs):
  """An OpenStreetMap fetcher whose HTTP answers come from `replies` (consumed in order, the last repeats); with its store and the
  (url, headers) log."""
  log, queue = [], list(replies)

  def get(url, timeout=0, headers=None):
    log.append((url, headers))
    return queue.pop(0) if len(queue) > 1 else queue[0]

  store = tc.TileStore(tmp_path, ts.OSM_STYLE)
  return ts.OsmTileFetcher(store, get=get, clock=clock or Clock(), **kwargs), store, log


def age(store, tile, seconds):
  """Make the stored tile `seconds` old."""
  then = time.time() - seconds  # noqa: TID251  (file times are wall-clock times)
  os.utime(store.path(tile), (then, then))


# ---------------------------------------------------------------------------------- the setting

def test_the_source_defaults_to_mapbox_and_a_bad_value_changes_nothing(tmp_path, monkeypatch):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path / "not" / "there")
  assert c3xl_settings.nav_map_source() == "mapbox"
  c3xl_settings.set_nav_map_source("osm")
  assert c3xl_settings.nav_map_source() == "osm"
  c3xl_settings.set_nav_map_source("tomtom")  # not offered
  c3xl_settings.set_nav_map_source("")
  assert c3xl_settings.nav_map_source() == "osm"
  (tmp_path / "not" / "there" / "NavMapSource").write_text(" OSM\n")
  assert c3xl_settings.nav_map_source() == "osm"
  (tmp_path / "not" / "there" / "NavMapSource").write_text("bogus")
  assert c3xl_settings.nav_map_source() == "mapbox"  # a damaged file: the default
  c3xl_settings.set_nav_map_source("mapbox")
  assert c3xl_settings.nav_map_source() == "mapbox"


def test_the_style_folder_follows_the_source(tmp_path):
  none = str(tmp_path / "MapboxStyle")
  assert nav_theme.tile_style("day", none, "osm") == nav_theme.tile_style("night", none, "osm") == ts.OSM_STYLE
  (tmp_path / "MapboxStyle").write_text("someone/abc123")
  assert nav_theme.tile_style("day", none, "osm") == ts.OSM_STYLE  # a Mapbox style of one's own is for Mapbox only
  assert nav_theme.tile_style("day", none, "mapbox") == "someone/abc123"
  assert tc.style_dir(ts.OSM_STYLE) != tc.style_dir(nav_theme.DAY_STYLE)  # the sources never share a folder


def test_the_attribution_names_the_source():
  assert "OpenStreetMap" in ts.attribution("osm") and "Mapbox" not in ts.attribution("osm")
  assert "Mapbox" in ts.attribution("mapbox") and "OpenStreetMap" in ts.attribution("mapbox")
  assert ts.attribution("anything else") == ts.attribution("mapbox")


# ---------------------------------------------------------------------------------- stitching

def test_one_app_tile_is_four_osm_tiles_one_zoom_in():
  z, x, y = TILE
  assert ts.osm_parts(TILE) == [(z + 1, 2 * x, 2 * y), (z + 1, 2 * x + 1, 2 * y), (z + 1, 2 * x, 2 * y + 1), (z + 1, 2 * x + 1, 2 * y + 1)]
  assert ts.osm_part_url((16, 54000, 28000)) == "https://tile.openstreetmap.org/16/54000/28000.png"
  # the four together cover exactly the area of the app tile: the top-left one starts at its corner, one zoom in
  assert ts.osm_parts(TILE)[0][1:] == (2 * x, 2 * y) and ts.osm_parts(TILE)[-1][1:] == (2 * x + 1, 2 * y + 1)


def test_stitch_puts_the_quarters_in_reading_order():
  red, green, blue, yellow = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
  image = Image.open(io.BytesIO(ts.stitch([png(c) for c in (red, green, blue, yellow)])))
  assert image.size == (512, 512)
  assert image.getpixel((10, 10)) == red and image.getpixel((500, 10)) == green
  assert image.getpixel((10, 500)) == blue and image.getpixel((500, 500)) == yellow


def test_stitch_refuses_pictures_of_the_wrong_size_and_garbage():
  assert ts.stitch([png(size=256)] * 3 + [png(size=100)]) is None
  assert ts.stitch([png()] * 3 + [b"\x89PNG\r\n\x1a\n" + b"junk" * 30]) is None
  assert ts.stitch([png()] * 3) is None  # a quarter missing


def test_a_tiny_plain_sea_tile_is_a_picture_not_an_error_page():
  sea = png((170, 211, 223))
  assert ts.is_png(sea) and not ts.is_png(b"<html>429 Too Many Requests</html>" * 4) and not ts.is_png(b"")


# ---------------------------------------------------------------------------------- the OpenStreetMap fetcher

def test_an_osm_tile_is_four_requests_and_one_whole_file(tmp_path):
  fetcher, store, log = osm_fetcher(tmp_path, [ok()])
  assert fetcher.fetch(TILE)
  assert [u for u, _ in log] == [ts.osm_part_url(p) for p in ts.osm_parts(TILE)]
  assert store.path(TILE) == tmp_path / "osm" / "15" / "27000" / "14000.img"
  assert Image.open(store.path(TILE)).size == (512, 512)
  assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["14000.img"]  # no half-written leftovers
  assert fetcher.fetch(TILE) and len(log) == 4  # stored and fresh: not asked for again


def test_requests_name_the_app_and_nobody_else(tmp_path):
  fetcher, _, log = osm_fetcher(tmp_path, [ok()])
  fetcher.fetch(TILE)
  agents = {headers["User-Agent"] for _, headers in log}
  assert agents == {ts.OSM_USER_AGENT}
  agent = ts.OSM_USER_AGENT.lower()
  assert "@" not in agent and "http" not in agent and "snjvirtual" not in agent and "github" not in agent
  assert all(url.startswith("https://tile.openstreetmap.org/") for url, _ in log)


def test_a_failed_quarter_stores_nothing_and_the_others_are_not_asked_again(tmp_path):
  clock = Clock()
  fetcher, store, log = osm_fetcher(tmp_path, [ok(), ok(), failure(500), ok()], clock)
  assert not fetcher.fetch(TILE)
  assert not store.has(TILE) and fetcher.last_error == "HTTP 500" and len(log) == 3
  assert not fetcher.fetch(TILE) and len(log) == 3  # backing off: no request yet
  clock.t += 6.0
  assert fetcher.fetch(TILE)
  assert len(log) == 5 and len({u for u, _ in log}) == 4  # only the missing quarters were asked for
  assert store.has(TILE) and fetcher.last_error == ""


def test_blocked_or_throttled_means_a_long_pause(tmp_path):
  clock = Clock()
  fetcher, store, log = osm_fetcher(tmp_path, [failure(429), ok()], clock)
  assert not fetcher.fetch(TILE) and len(log) == 1
  clock.t += 30.0
  assert not fetcher.fetch(TILE) and len(log) == 1  # a minute's pause
  clock.t += 31.0
  assert fetcher.fetch(TILE)

  fetcher, store, log = osm_fetcher(tmp_path / "b", [failure(403), ok()], clock)
  assert not fetcher.fetch(TILE) and fetcher.last_error == "HTTP 403"
  clock.t += 120.0
  assert not fetcher.fetch(TILE) and len(log) == 1  # blocked: ten minutes of quiet
  clock.t += 600.0
  assert fetcher.fetch(TILE)


@pytest.mark.parametrize("content", [b"<html>Error</html>" * 20, b"", b"\x89PNG"])
def test_a_server_error_page_or_a_cut_off_picture_is_never_stored(tmp_path, content):
  fetcher, store, _ = osm_fetcher(tmp_path, [ok(content)])
  assert not fetcher.fetch(TILE) and not store.has(TILE)


def test_the_request_rate_is_limited_and_a_half_finished_tile_is_continued(tmp_path):
  clock = Clock()
  fetcher, store, log = osm_fetcher(tmp_path, [ok()], clock, per_minute=6)
  other = (15, 27001, 14000)
  assert fetcher.fetch_missing([TILE, other], limit=2) == 1  # six requests this minute: one whole tile and half of the next
  assert len(log) == 6 and store.has(TILE) and not store.has(other)
  clock.t += 61.0
  assert fetcher.fetch_missing([TILE, other], limit=2) == 1
  assert len(log) == 8 and store.has(other)  # the two quarters it already had were not asked for again


def test_a_picture_of_the_wrong_size_is_dropped_once_and_not_asked_for_again(tmp_path):
  fetcher, store, log = osm_fetcher(tmp_path, [ok(png(size=100))])
  assert not fetcher.fetch(TILE) and not store.has(TILE) and len(log) == 4
  assert not fetcher.fetch(TILE) and len(log) == 4  # remembered: no request storm


def test_no_request_beyond_the_zoom_osm_serves(tmp_path):
  fetcher, store, log = osm_fetcher(tmp_path, [ok()])
  assert not fetcher.fetch((ts.OSM_MAX_ZOOM, 1, 1)) and not log


def test_network_trouble_is_a_pause_not_a_crash(tmp_path):
  def get(url, timeout=0, headers=None):
    raise ConnectionError("offline")
  store = tc.TileStore(tmp_path, ts.OSM_STYLE)
  fetcher = ts.OsmTileFetcher(store, get=get, clock=Clock())
  assert not fetcher.fetch(TILE) and fetcher.last_error == "ConnectionError" and fetcher.blocked_until > 1000.0


# ---------------------------------------------------------------------------------- freshness: stored tiles are used first

def test_a_week_old_osm_tile_is_asked_for_again_but_the_old_one_stays_until_the_new_one_is_whole(tmp_path):
  clock = Clock()
  fetcher, store, log = osm_fetcher(tmp_path, [ok(png((1, 2, 3))), ok(png((9, 9, 9)))], clock)
  assert fetcher.fetch(TILE)
  old = store.path(TILE).read_bytes()
  age(store, TILE, ts.OSM_TTL_S - DAY_SECONDS)
  assert fetcher.fetch(TILE) and len(log) == 4  # six days old: still fresh, used as it is
  age(store, TILE, ts.OSM_TTL_S + DAY_SECONDS)
  assert fetcher.fresh(TILE) is False and store.has(TILE)  # eight days: due, and still on screen meanwhile
  fetcher.failures, fetcher.blocked_until = 0, 0.0
  fetcher.sent.clear()
  offline = ts.OsmTileFetcher(store, get=lambda url, timeout=0, headers=None: failure(500), clock=Clock())
  assert not offline.fetch(TILE)
  assert store.path(TILE).read_bytes() == old  # a failed refresh keeps what was there
  assert fetcher.fetch(TILE) and store.path(TILE).read_bytes() != old  # a good one replaces it
  assert store.age_s(TILE) < 60


def test_mapbox_tiles_are_kept_a_month_and_refreshed_the_same_careful_way(tmp_path):
  calls = []

  def get(url, timeout=0, headers=None):
    calls.append(url)
    return ok(png(size=512))

  store = tc.TileStore(tmp_path, nav_theme.NIGHT_STYLE)
  fetcher = tc.TileFetcher(store, lambda: "tok", get=get, clock=Clock(), ttl_s=ts.MAPBOX_TTL_S)
  assert fetcher.fetch(TILE) and len(calls) == 1
  assert fetcher.fetch(TILE) and len(calls) == 1
  age(store, TILE, ts.MAPBOX_TTL_S - DAY_SECONDS)
  assert fetcher.fetch(TILE) and len(calls) == 1  # 29 days: not yet
  age(store, TILE, ts.MAPBOX_TTL_S + DAY_SECONDS)
  assert fetcher.fetch(TILE) and len(calls) == 2  # 31 days: fetched again
  assert store.age_s(TILE) < 60


def test_without_a_ttl_a_stored_tile_stays_for_good(tmp_path):
  calls = []
  store = tc.TileStore(tmp_path, nav_theme.NIGHT_STYLE)
  fetcher = tc.TileFetcher(store, lambda: "tok", get=lambda url, timeout=0: calls.append(url) or ok(png(size=512)), clock=Clock())
  fetcher.fetch(TILE)
  age(store, TILE, 400 * DAY_SECONDS)
  assert fetcher.fetch(TILE) and len(calls) == 1


# ---------------------------------------------------------------------------------- the cache stays, and what is used stays longest

def tile_with(store, tile, size, atime, mtime):
  store.write(tile, b"\x89PNG\r\n\x1a\n" + b"x" * (size - 8))
  os.utime(store.path(tile), (atime, mtime))


def test_the_limit_removes_what_was_used_least_recently_and_a_touched_tile_stays(tmp_path):
  store = tc.TileStore(tmp_path, ts.OSM_STYLE)
  now = time.time()  # noqa: TID251  (file times are wall-clock times)
  a, b, c = (15, 1, 1), (15, 2, 1), (15, 3, 1)
  tile_with(store, a, 1000, now - 300 * DAY_SECONDS, now - 300 * DAY_SECONDS)  # the oldest, used again today (touched below)
  tile_with(store, b, 1000, now - 200 * DAY_SECONDS, now - 200 * DAY_SECONDS)
  tile_with(store, c, 1000, now - 100 * DAY_SECONDS, now - 100 * DAY_SECONDS)
  store.touch(a)
  assert store.age_s(a) > 299 * DAY_SECONDS  # touching is not fetching: its age (for the refresh) is the same
  assert store.prune(2500) >= 1
  assert store.has(a) and store.has(c) and not store.has(b)


def test_free_space_is_asked_of_the_nearest_folder_that_exists(tmp_path):
  assert tc.TileStore(tmp_path / "no" / "such" / "folder").free_bytes() > 0
  assert tc.FREE_FLOOR_BYTES >= 1024 ** 3 and tc.MAX_CACHE_BYTES <= 4 * 1024 ** 3


def test_the_cache_lives_outside_the_install_so_an_update_keeps_it():
  root = Path(os.path.realpath(tc.TILE_ROOT))
  install = Path(os.path.realpath(BASEDIR))
  assert install not in root.parents and root != install  # a software update replaces the install, never this
  if "MAP_TILE_DIR" not in os.environ:
    assert str(tc.TILE_ROOT) == "/data/map_tiles"
  assert tc.TileStore().root == tc.TILE_ROOT  # what the UI reads is where maptiled writes


def test_only_cache_pictures_are_ever_deleted(tmp_path):
  store = tc.TileStore(tmp_path / "tiles", ts.OSM_STYLE)
  keep = tmp_path / "tiles" / "notes.txt"
  tile_with(store, (15, 1, 1), 4000, 1.0, 1.0)
  keep.write_text("not a tile")
  store.prune(10)
  assert keep.exists() and not store.has((15, 1, 1))


# ---------------------------------------------------------------------------------- the night look of OpenStreetMap

def test_the_night_filter_turns_a_light_map_dark_and_keeps_water_blue():
  light = np.zeros((4, 4, 3), np.uint8)
  light[:] = (242, 239, 233)  # land
  light[0, 0] = (255, 255, 255)  # road
  light[1, 1] = (170, 211, 223)  # water
  light[2, 2] = (0, 0, 0)  # text
  dark = ts.night_filter(light)
  assert dark.dtype == np.uint8 and dark.shape == light.shape
  assert dark[3, 3].max() < 60  # land is dark
  assert dark[0, 0].max() < 10  # a white road is nearly black: the lines stay readable
  r, g, b = (int(v) for v in dark[1, 1])
  assert b > r and b > 45  # water is still a blue, not a grey
  assert dark[2, 2].min() > 200  # text turns light on the dark map
