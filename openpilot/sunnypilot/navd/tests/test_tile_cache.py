"""The map tile cache: what is stored, how Mapbox is asked, how a failing connection is handled, and what pruning may delete."""
import os
from types import SimpleNamespace as NS

from openpilot.sunnypilot.navd import maptiled
from openpilot.sunnypilot.navd import map_view as mv
from openpilot.sunnypilot.navd import tile_cache as tc

TOKEN = "pk.TESTTOKEN-not-a-real-one.abc"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 400


class Clock:
  def __init__(self):
    self.t = 1000.0

  def __call__(self):
    return self.t


def response(status=200, content=PNG, ctype="image/png"):
  return NS(status_code=status, content=content, headers={"Content-Type": ctype})


def fetcher(tmp_path, replies, clock=None, per_minute=90):
  """A fetcher whose HTTP answers come from `replies` (a list consumed in order, the last one repeats); returns it and the URL log."""
  urls, queue = [], list(replies)

  def get(url, timeout=0):
    urls.append(url)
    item = queue.pop(0) if len(queue) > 1 else queue[0]
    if isinstance(item, Exception):
      raise item
    return item
  store = tc.TileStore(tmp_path / "tiles", "mapbox/navigation-night-v1")
  return tc.TileFetcher(store, lambda: TOKEN, get=get, clock=clock or Clock(), per_minute=per_minute), urls


def test_the_url_and_the_path_of_a_tile():
  url = tc.tile_url("mapbox/navigation-night-v1", (16, 54321, 27654), "pk.a b/c")
  assert url == "https://api.mapbox.com/styles/v1/mapbox/navigation-night-v1/tiles/512/16/54321/27654@2x?access_token=pk.a%20b%2Fc"
  path = tc.tile_path(tc.TILE_ROOT, "me/my style!", (16, 5, 6))
  assert path.parent.parent.parent.name == "me__my_style_" and path.name == "6.img"
  assert str(path).startswith("/data/map_tiles/")  # the cache is outside the install and outside params_extra (the tokens)


def test_only_complete_images_are_taken():
  assert tc.looks_like_image(PNG) and tc.looks_like_image(b"\xff\xd8\xff" + b"x" * 400)
  assert tc.looks_like_image(b"RIFF\x00\x00\x00\x00WEBP" + b"x" * 400)
  assert not tc.looks_like_image(b"") and not tc.looks_like_image(b"<html>" + b"x" * 400)
  assert not tc.looks_like_image(PNG[:100])  # too small to be a tile
  assert not tc.looks_like_image(b"\x89PNG\r\n\x1a\n" + b"x" * (tc.MAX_TILE_BYTES + 1))


def test_a_good_tile_is_stored_atomically_and_asked_for_once(tmp_path):
  f, urls = fetcher(tmp_path, [response()])
  tile = (16, 10, 20)
  assert f.fetch(tile) and f.store.has(tile)
  assert f.store.path(tile).read_bytes() == PNG
  assert not [p for p in f.store.root.rglob("*") if p.name.endswith(".tmp")]  # nothing half-written is left
  assert f.fetch(tile) and len(urls) == 1  # in the cache: no second request


def test_bad_answers_store_nothing(tmp_path):
  for reply in (response(200, b"<html>error</html>" * 40, "text/html"), response(200, b"x" * 50), response(500), response(200, b"")):
    f, _ = fetcher(tmp_path / str(id(reply)), [reply])
    assert not f.fetch((16, 1, 1)) and not f.store.has((16, 1, 1))


def test_a_denied_token_stops_the_asking_for_ten_minutes(tmp_path):
  clock = Clock()
  f, urls = fetcher(tmp_path, [response(401)], clock)
  assert not f.fetch((16, 1, 1)) and f.last_error == "HTTP 401"
  assert not f.can_request()
  clock.t += 599
  assert not f.fetch((16, 1, 2)) and len(urls) == 1
  clock.t += 2
  assert f.can_request()


def test_rate_limit_and_network_errors_back_off(tmp_path):
  clock = Clock()
  f, urls = fetcher(tmp_path, [response(429)], clock)
  f.fetch((16, 1, 1))
  assert f.blocked_until - clock.t == tc.RATE_LIMIT_PAUSE_S
  f, urls = fetcher(tmp_path / "b", [OSError("down")], clock)
  waits = []
  for i in range(8):
    clock.t = max(clock.t, f.blocked_until) + 0.1
    f.fetch((16, 1, i))
    waits.append(round(f.blocked_until - clock.t))
  assert f.last_error == "OSError"
  assert waits[:4] == [5, 10, 20, 40] and max(waits) == 120  # doubles, then stops at the limit
  f, _ = fetcher(tmp_path / "c", [OSError("down"), response()], clock)
  f.fetch((16, 9, 9))
  clock.t = f.blocked_until + 0.1
  assert f.fetch((16, 9, 9)) and f.failures == 0  # one good answer clears the backoff


def test_a_missing_tile_is_not_asked_for_again(tmp_path):
  f, urls = fetcher(tmp_path, [response(404)])
  assert not f.fetch((16, 1, 1)) and not f.fetch((16, 1, 1))
  assert len(urls) == 1


def test_the_request_rate_is_limited(tmp_path):
  clock = Clock()
  f, urls = fetcher(tmp_path, [response()], clock, per_minute=5)
  assert f.fetch_missing([(16, 1, i) for i in range(20)], limit=20) == 5
  assert len(urls) == 5
  clock.t += 61
  assert f.fetch_missing([(16, 1, i) for i in range(20)], limit=20) == 5  # the window moved on: the next five


def test_fetch_missing_asks_for_a_few_at_a_time_in_order(tmp_path):
  f, urls = fetcher(tmp_path, [response()])
  tiles = [(16, 1, i) for i in range(10)]
  assert f.fetch_missing(tiles, limit=3) == 3
  assert [u.split("/tiles/512/")[1].split("@")[0] for u in urls] == ["16/1/0", "16/1/1", "16/1/2"]
  assert f.fetch_missing(tiles, limit=3) == 3  # the stored ones are skipped, not counted
  assert len(urls) == 6


def test_no_token_means_no_request(tmp_path):
  urls = []
  store = tc.TileStore(tmp_path / "t")
  f = tc.TileFetcher(store, lambda: None, get=lambda url, timeout=0: urls.append(url))
  assert not f.fetch((16, 1, 1)) and urls == []


def test_the_token_never_appears_in_the_error_text(tmp_path):
  f, _ = fetcher(tmp_path, [OSError(f"cannot reach https://x/?access_token={TOKEN}")])
  f.fetch((16, 1, 1))
  assert TOKEN not in f.last_error and f.last_error == "OSError"
  f, _ = fetcher(tmp_path / "b", [response(403)])
  f.fetch((16, 1, 1))
  assert TOKEN not in f.last_error


def test_pruning_removes_the_oldest_tiles_and_only_tiles(tmp_path):
  extra = tmp_path / "params_extra"  # stands in for the folder with the Mapbox and Tailscale tokens
  extra.mkdir()
  secrets = {extra / "MapboxToken": "pk.secret", extra / "TailscaleAuthKey": "tskey-secret", tmp_path / "tiles" / "notes.txt": "keep"}
  store = tc.TileStore(tmp_path / "tiles")
  for i in range(10):
    store.write((16, 1, i), PNG)
    os.utime(store.path((16, 1, i)), (1000 + i, 1000 + i))
  for path, text in secrets.items():
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (1, 1))  # the oldest files of all
  size = len(PNG)
  assert store.prune(size * 100) == 0  # under the limit: nothing goes
  removed = store.prune(size * 5)
  assert removed == 6  # down to 90% of the limit (4 tiles)
  assert not store.has((16, 1, 0)) and not store.has((16, 1, 5)) and store.has((16, 1, 9)) and store.has((16, 1, 6))
  for path, text in secrets.items():
    assert path.read_text() == text  # tokens and anything that isn't a tile are untouched, though older than every tile


def test_a_tile_the_ui_could_not_read_is_dropped_so_it_is_fetched_again(tmp_path):
  f, urls = fetcher(tmp_path, [response()])
  f.fetch((16, 3, 3))
  f.store.discard((16, 3, 3))
  assert not f.store.has((16, 3, 3)) and f.fetch((16, 3, 3)) and len(urls) == 2


def test_the_plan_starts_with_the_cars_own_tile_then_the_route_ahead():
  car = (25.0330, 121.5654)
  route = mv.Route([car[0] + i * 10 / 111_320.0 for i in range(500)], [car[1]] * 500)  # 5 km north
  tiles, zoom = maptiled.plan_tiles(car, 0.0, 14.0, route, None)
  assert zoom == mv.pick_tile_zoom(mv.view_zoom_for_speed(14.0))
  assert tiles[0] == mv.tile_of(*car, zoom)
  assert len(set(tiles)) == len(tiles) and all(t[0] == zoom for t in tiles)
  far = mv.tile_of(car[0] + 4800 / 111_320.0, car[1], zoom)
  assert far in tiles  # the tiles 4.8 km up the route are fetched before the car gets there
  assert tiles.index(far) > len(mv.visible_tiles(*car, 0.0, mv.view_zoom_for_speed(14.0), zoom, 2160.0, 1080.0)) - 1
  behind = mv.tile_of(car[0] - 3000 / 111_320.0, car[1], zoom)
  assert behind not in tiles


def test_a_route_set_while_parked_without_gps_is_warmed_from_its_start():
  route = mv.Route([25.0 + i * 1e-4 for i in range(100)], [121.5] * 100)
  tiles, _ = maptiled.plan_tiles(None, 0.0, 0.0, route, None)
  assert tiles and tiles[0] == mv.tile_of(25.0, 121.5, tiles[0][0])
  assert maptiled.plan_tiles(None, 0.0, 0.0, mv.Route(), None)[0] == []


def test_the_tile_zoom_stays_while_the_speed_wobbles():
  car = (25.0, 121.5)
  route = mv.Route()
  zoom = maptiled.plan_tiles(car, 0.0, 14.0, route, None)[1]
  for speed in (13.0, 15.5, 14.0, 16.0):
    assert maptiled.plan_tiles(car, 0.0, speed, route, zoom)[1] == zoom


def test_visible_set_is_small_enough_for_the_request_budget():
  worst = 0
  for bearing in range(0, 360, 30):
    for speed in (0.0, 10.0, 20.0, 30.0):
      view = mv.view_zoom_for_speed(speed)
      worst = max(worst, len(mv.visible_tiles(25.0, 121.5, bearing, view, mv.pick_tile_zoom(view), 2160.0, 1080.0)))
  assert worst <= 30


# ---------------------------------------------------------------------------------- the real maptiled loop

class StopLoop(Exception):
  pass


def run_maptiled(monkeypatch, tmp_path, rounds, destination, enabled, token=TOKEN, hasfix=True, map_source=None, content=PNG,
                 free=10**12, headers=None):
  """maptiled.main() for real, with a scripted message bus and a fake map server; stops after `rounds` passes. Returns what the server
  was asked (the request headers go to the list `headers`, if given); `map_source` is the Settings > Display > Map Source choice and
  `free` the free space on the device."""
  import sys
  import types

  from openpilot.sunnypilot.c3xl import settings
  from openpilot.sunnypilot.navd import mapbox

  extra = tmp_path / "extra"
  extra.mkdir(parents=True, exist_ok=True)
  monkeypatch.setattr(settings, "EXTRA", extra)
  monkeypatch.setattr(mapbox, "EXTRA_PARAMS_DIR", extra)
  monkeypatch.setattr(tc, "TILE_ROOT", tmp_path / "tiles")
  monkeypatch.setattr(maptiled, "TILE_ROOT", tmp_path / "tiles")
  settings.set_nav_fullscreen_enabled(enabled)
  if map_source is not None:
    settings.set_nav_map_source(map_source)
  monkeypatch.setattr(tc.TileStore, "free_bytes", lambda self: free)
  monkeypatch.setattr(mapbox, "get_mapbox_token", lambda params=None: token)
  asked = []
  headers_log = headers

  class SM:
    def __init__(self, services):
      self.n = 0
      self.updated = dict.fromkeys(services, False)
      self.valid = self.alive = dict.fromkeys(services, True)
      self.data = {"navRoute": types.SimpleNamespace(coordinates=[
        types.SimpleNamespace(latitude=25.0 + i * 1e-4, longitude=121.5) for i in range(200)]),
        "gpsLocation": types.SimpleNamespace(latitude=25.0, longitude=121.5, speed=14.0, bearingDeg=0.0, hasFix=hasfix)}

    def update(self, timeout=0):
      self.n += 1
      if self.n > rounds:
        raise StopLoop
      self.updated["navRoute"] = self.n == 1

    def __getitem__(self, key):
      return self.data[key]

  class Params:
    def get(self, key):
      return {"lat": 25.2} if destination else None

  fake_messaging = types.ModuleType("openpilot.cereal.messaging")
  fake_messaging.SubMaster = SM
  monkeypatch.setitem(sys.modules, "openpilot.cereal.messaging", fake_messaging)
  import openpilot.cereal
  monkeypatch.setattr(openpilot.cereal, "messaging", fake_messaging, raising=False)
  import importlib
  monkeypatch.setattr(importlib.import_module("openpilot.common.params"), "Params", Params)
  helpers = importlib.import_module("openpilot.selfdrive.navigation.helpers")
  monkeypatch.setattr(helpers, "latest_gps_source", lambda sm: "gpsLocation" if hasfix else None)

  def get(url, timeout=0, headers=None):
    asked.append(url)
    if headers is not None and headers_log is not None:
      headers_log.append(headers)
    return response(content=content)
  monkeypatch.setattr("requests.get", get)
  monkeypatch.setattr("requests.Session.get", lambda self, url, timeout=0, headers=None: get(url, timeout, headers))
  try:
    maptiled.main()
  except StopLoop:
    pass
  return asked


def test_maptiled_fetches_nothing_while_the_switch_is_off_or_there_is_no_destination(monkeypatch, tmp_path):
  assert run_maptiled(monkeypatch, tmp_path / "a", 5, destination=True, enabled=False) == []
  assert run_maptiled(monkeypatch, tmp_path / "b", 5, destination=False, enabled=True) == []


def test_maptiled_fills_the_cache_for_a_route(monkeypatch, tmp_path):
  asked = run_maptiled(monkeypatch, tmp_path, 12, destination=True, enabled=True)
  assert 3 <= len(asked) <= 40
  assert all(u.startswith("https://api.mapbox.com/styles/v1/") and "/tiles/512/" in u and u.endswith(f"access_token={TOKEN}") for u in asked)
  assert len(set(asked)) == len(asked)  # no tile asked for twice
  stored = list((tmp_path / "tiles").rglob("*.img"))
  assert len(stored) == len(asked)
  import json
  status = json.loads((tmp_path / "extra" / "MapTiles.json").read_text())
  assert status["state"] == "ok" and TOKEN not in json.dumps(status)


def test_maptiled_without_a_token_asks_for_nothing_and_says_so(monkeypatch, tmp_path):
  assert run_maptiled(monkeypatch, tmp_path, 8, destination=True, enabled=True, token=None) == []
  import json
  assert json.loads((tmp_path / "extra" / "MapTiles.json").read_text())["state"] == "no_token"


def test_maptiled_switches_to_openstreetmap_at_the_months_limit_and_says_so(monkeypatch, tmp_path):
  import json

  from openpilot.sunnypilot.navd import mapbox_usage
  (tmp_path / "MapboxLimits.json").write_text(json.dumps({"static_tiles": 2}))  # (the test's own meter reads this file)
  monkeypatch.setattr(mapbox_usage, "BLOCKED_CACHE_S", 0.0)  # (on the device the saved counts are looked at every few seconds)
  monkeypatch.setattr(maptiled, "STATUS_EVERY_S", 0.0)  # ...and the status written every few seconds
  asked = run_maptiled(monkeypatch, tmp_path, 16, destination=True, enabled=True, content=osm_quarter())
  mapbox = [u for u in asked if u.startswith("https://api.mapbox.com/")]
  osm = [u for u in asked if u.startswith("https://tile.openstreetmap.org/")]
  assert len(mapbox) == 2 and osm and len(osm) % 4 == 0 and len(mapbox) + len(osm) == len(asked)  # two Mapbox tiles, then only OSM
  assert asked.index(osm[0]) > asked.index(mapbox[-1])  # and no going back
  assert len(list((tmp_path / "tiles").rglob("*.img"))) == 2 + len(osm) // 4
  assert not any(u.endswith(".json") for u in asked)
  status = json.loads((tmp_path / "extra" / "MapTiles.json").read_text())
  assert status["state"] == "ok" and "(osm)" in status["detail"] and "monthly tile limit is reached" in status["detail"]
  assert TOKEN not in json.dumps(status)


def test_maptiled_stays_with_mapbox_below_the_limit(monkeypatch, tmp_path):
  import json
  (tmp_path / "MapboxLimits.json").write_text(json.dumps({"static_tiles": 1000}))
  asked = run_maptiled(monkeypatch, tmp_path, 12, destination=True, enabled=True)
  assert asked and all(u.startswith("https://api.mapbox.com/") for u in asked)
  assert "limit" not in json.loads((tmp_path / "extra" / "MapTiles.json").read_text())["detail"]


def test_the_mapbox_limit_does_not_stop_openstreetmap(monkeypatch, tmp_path):
  import json
  (tmp_path / "MapboxLimits.json").write_text(json.dumps({"static_tiles": 0}))
  asked = run_maptiled(monkeypatch, tmp_path, 14, destination=True, enabled=True, token=None, map_source="osm", content=osm_quarter())
  assert asked and all(u.startswith("https://tile.openstreetmap.org/") for u in asked)
  assert json.loads((tmp_path / "extra" / "MapTiles.json").read_text())["state"] == "ok"


def test_maptiled_warms_the_route_before_there_is_a_gps_fix(monkeypatch, tmp_path):
  asked = run_maptiled(monkeypatch, tmp_path, 8, destination=True, enabled=True, hasfix=False)
  assert asked  # a route set while parked: its start is fetched


# ---------------------------------------------------------------------------------- the map source in the maptiled loop

def osm_quarter() -> bytes:
  import io

  from PIL import Image
  out = io.BytesIO()
  Image.new("RGB", (256, 256), (230, 228, 220)).save(out, "PNG")
  return out.getvalue()


def test_maptiled_with_openstreetmap_needs_no_token_and_asks_only_for_the_screen(monkeypatch, tmp_path):
  import json

  from openpilot.sunnypilot.navd import tile_sources as ts
  headers = []
  asked = run_maptiled(monkeypatch, tmp_path, 14, destination=True, enabled=True, token=None, map_source="osm", content=osm_quarter(),
                       headers=headers)
  assert asked and len(asked) % 4 == 0  # four requests per tile
  assert all(u.startswith("https://tile.openstreetmap.org/") and u.endswith(".png") for u in asked)
  assert len(headers) == len(asked) and {h["User-Agent"] for h in headers} == {ts.OSM_USER_AGENT}
  stored = list((tmp_path / "tiles" / "osm").rglob("*.img"))
  assert len(stored) == len(asked) // 4 and not list((tmp_path / "tiles").glob("mapbox*"))
  status = json.loads((tmp_path / "extra" / "MapTiles.json").read_text())
  assert status["state"] == "ok" and "osm" in status["detail"]
  # only tiles the screen shows: none of the route ahead (OpenStreetMap's policy is against fetching ahead)
  route = mv.Route([25.0 + i * 1e-4 for i in range(200)], [121.5] * 200)
  screen, _ = maptiled.plan_tiles((25.0, 121.5), 0.0, 14.0, route, None, ahead=False)
  parts = [tuple(int(n) for n in u[len("https://tile.openstreetmap.org/"):-4].split("/")) for u in asked]
  assert {(z - 1, x >> 1, y >> 1) for z, x, y in parts} <= set(screen)


def test_the_route_ahead_is_planned_for_mapbox_and_not_for_openstreetmap():
  route = mv.Route([25.0 + i * 1e-3 for i in range(200)], [121.5] * 200)
  with_ahead, _ = maptiled.plan_tiles((25.0, 121.5), 0.0, 14.0, route, None, ahead=True)
  screen_only, _ = maptiled.plan_tiles((25.0, 121.5), 0.0, 14.0, route, None, ahead=False)
  assert set(screen_only) < set(with_ahead) and with_ahead[:len(screen_only)] == screen_only  # the screen first, then the road ahead
  assert maptiled.plan_tiles((25.0, 121.5), 0.0, 14.0, route, None)[0] == with_ahead  # Mapbox is the default


def test_maptiled_picks_the_folder_of_the_source(monkeypatch):
  from openpilot.sunnypilot.navd import nav_theme
  monkeypatch.setattr(maptiled, "theme_setting", lambda *a: "day")
  monkeypatch.setattr(maptiled, "tile_style", lambda theme, source="mapbox": nav_theme.tile_style(theme, "/nonexistent/MapboxStyle", source))
  assert maptiled.style_for((25.0, 121.5), mv.Route(), 1.7e9, True, "osm") == "osm"
  assert maptiled.style_for((25.0, 121.5), mv.Route(), 1.7e9, True, "mapbox") == "mapbox/navigation-day-v1"
  assert maptiled.style_for((25.0, 121.5), mv.Route(), 1.7e9, True) == "mapbox/navigation-day-v1"  # Mapbox is the default


def test_maptiled_pauses_while_the_disk_is_nearly_full_and_says_so(monkeypatch, tmp_path):
  import json
  asked = run_maptiled(monkeypatch, tmp_path, 8, destination=True, enabled=True, map_source="osm", content=osm_quarter(), free=100 * 1024 ** 2)
  assert asked == []
  assert json.loads((tmp_path / "extra" / "MapTiles.json").read_text())["state"] == "disk_low"


def test_maptiled_does_not_ask_again_for_tiles_it_has_and_marks_them_as_used(monkeypatch, tmp_path):
  import os
  import time

  route = mv.Route([25.0 + i * 1e-4 for i in range(200)], [121.5] * 200)
  screen, _ = maptiled.plan_tiles((25.0, 121.5), 0.0, 14.0, route, None, ahead=False)
  store = tc.TileStore(tmp_path / "tiles", "osm")
  now = time.time()  # noqa: TID251  (file times are wall-clock times)
  for tile in screen:
    store.write(tile, PNG)
    os.utime(store.path(tile), (1.0, now))  # fetched just now, last used long ago
  asked = run_maptiled(monkeypatch, tmp_path, 6, destination=True, enabled=True, token=None, map_source="osm", content=osm_quarter())
  assert asked == []  # everything the screen needs is on the device
  for tile in screen:
    stat = store.path(tile).stat()
    assert stat.st_atime > now - 120 and abs(stat.st_mtime - now) < 1  # used now; the fetch time is what it was
