"""The device's own monthly count of Mapbox requests, and the limit that stops each service until the month changes: what is counted,
how it is shared between processes and kept over restarts, how the month and a wrong clock are handled, and that every caller of
Mapbox asks the counter first."""
import calendar
import json
import sys
import threading
from types import SimpleNamespace as NS

import pytest
import requests

from openpilot.sunnypilot.navd import mapbox_usage as mu

DEC = calendar.timegm((2026, 12, 5, 12, 0, 0))
JAN = calendar.timegm((2027, 1, 2, 9, 0, 0))
NOV = calendar.timegm((2026, 11, 20, 9, 0, 0))


class Time:
  """A clock to move by hand (also used as the monotonic clock: the tests never wait)."""

  def __init__(self, t=DEC):
    self.t = float(t)

  def __call__(self):
    return self.t


def make(tmp_path, clock=None, limits=None, name="usage", **kwargs):
  """A meter on its own files (the same name = the same file, i.e. another process), with the limits written first."""
  clock = clock or Time()
  if limits is not None:
    (tmp_path / "limits.json").write_text(json.dumps(limits))
  return mu.UsageMeter(path=tmp_path / f"{name}.json", limits_path=tmp_path / "limits.json", clock=clock, mono=Time(1000), **kwargs)


def saved(tmp_path, name="usage"):
  return mu.read_usage(tmp_path / f"{name}.json")


# ---------------------------------------------------------------------------------- the limits

def test_the_default_limits_are_the_upper_thresholds_set_in_the_mapbox_console(tmp_path):
  assert {k: v[1] for k, v in mu.SERVICES.items()} == {
    "static_images": 40_000, "static_tiles": 180_000, "directions": 80_000, "map_matching": 80_000, "geocoding": 80_000}
  assert mu.SERVICES["geocoding"][0] == "Temporary Geocoding API" and mu.SERVICES["static_tiles"][0] == "Static Tiles API"
  assert mu.read_limits(tmp_path / "none.json") == {k: v[1] for k, v in mu.SERVICES.items()}


def test_the_limits_file_changes_a_limit_removes_it_or_is_ignored_when_wrong(tmp_path):
  path = tmp_path / "l.json"
  path.write_text(json.dumps({"static_images": 50_000, "geocoding": None, "directions": "lots", "map_matching": -5, "static_tiles": True,
                              "nonsense": 3}))
  limits = mu.read_limits(path)
  assert limits["static_images"] == 50_000 and limits["geocoding"] is None  # a number, and null = no limit
  assert limits["directions"] == 80_000 and limits["map_matching"] == 80_000 and limits["static_tiles"] == 180_000  # wrong entries: the default
  path.write_text("not json")
  assert mu.read_limits(path)["static_images"] == 40_000


def test_zero_stops_a_service_and_null_never_does(tmp_path):
  meter = make(tmp_path, limits={"directions": 0, "geocoding": None})
  assert not meter.reserve("directions") and meter.used("directions") == 0
  assert all(meter.reserve("geocoding") for _ in range(200)) and not meter.blocked("geocoding")


def test_a_changed_limits_file_is_picked_up_while_running(tmp_path):
  meter = make(tmp_path, limits={"geocoding": 1})
  assert meter.reserve("geocoding") and not meter.reserve("geocoding")
  (tmp_path / "limits.json").write_text(json.dumps({"geocoding": 5}))
  meter.mono.t += mu.LIMITS_RELOAD_S + 1
  assert meter.reserve("geocoding")


# ---------------------------------------------------------------------------------- counting and sharing

def test_requests_are_counted_saved_and_shared_between_processes(tmp_path):
  a, b = make(tmp_path), make(tmp_path)  # two processes, one file
  for _ in range(3):
    a.reserve("directions")
  for _ in range(4):
    b.reserve("directions")
  a.reserve("static_tiles", 2)
  a.flush()
  b.flush()
  month, counts = saved(tmp_path)
  assert month == "2026-12" and counts == {"directions": 7, "static_tiles": 2}
  assert make(tmp_path).used("directions") == 7  # a restart starts from what was saved


def test_the_file_is_written_in_batches_not_for_every_request(tmp_path):
  meter = make(tmp_path)
  for _ in range(mu.FLUSH_EVERY - 1):
    meter.reserve("static_images")
  assert not (tmp_path / "usage.json").exists()  # not yet
  meter.reserve("static_images")
  assert saved(tmp_path)[1] == {"static_images": mu.FLUSH_EVERY}
  meter.reserve("static_images")
  assert saved(tmp_path)[1] == {"static_images": mu.FLUSH_EVERY}  # the next batch is still pending...
  meter.mono.t += mu.FLUSH_S + 1
  meter.reserve("static_images")  # ...and a quiet half minute writes it
  assert saved(tmp_path)[1] == {"static_images": mu.FLUSH_EVERY + 2}


def test_the_exit_of_a_process_loses_nothing_that_was_counted(tmp_path):
  meter = make(tmp_path)
  meter.reserve("map_matching", 3)
  meter.flush()  # what the exit handler does
  assert saved(tmp_path)[1] == {"map_matching": 3}


def test_a_service_stops_at_its_limit_and_the_refusal_is_not_counted(tmp_path):
  meter = make(tmp_path, limits={"geocoding": 3})
  assert [meter.reserve("geocoding") for _ in range(5)] == [True, True, True, False, False]
  assert meter.used("geocoding") == 3 and meter.blocked("geocoding")
  assert meter.reserve("directions") and not meter.blocked("directions")  # the others are not affected
  assert meter.reason("geocoding") == "Temporary Geocoding API: 3 of 3 requests used this month, resumes January 1 (UTC)"


def test_several_requests_at_once_never_pass_the_limit(tmp_path):
  meter = make(tmp_path, limits={"static_tiles": 10})
  assert [meter.reserve("static_tiles", 4) for _ in range(3)] == [True, True, False]
  assert meter.reserve("static_tiles", 2) and meter.used("static_tiles") == 10


def test_the_limit_is_exact_when_two_processes_share_it(tmp_path):
  a, b = make(tmp_path, limits={"static_images": 25}), make(tmp_path)
  accepted = 0
  for _ in range(60):
    accepted += a.reserve("static_images")
    accepted += b.reserve("static_images")
  assert accepted == 25
  a.flush()
  b.flush()
  assert saved(tmp_path)[1] == {"static_images": 25}


def test_separate_processes_never_pass_the_limit_between_them(tmp_path):
  """Real processes and the real file lock: four of them asking 150 times each for a limit of 300."""
  import os
  import subprocess
  from pathlib import Path
  (tmp_path / "MapboxLimits.json").write_text(json.dumps({"directions": 300}))
  code = "\n".join(["from openpilot.sunnypilot.navd import mapbox_usage as mu", "m = mu.shared()",
                    "print(sum(m.reserve('directions') for _ in range(150)))"])
  env = {**os.environ, "PARAMS_EXTRA_DIR": str(tmp_path)}
  root = Path(__file__).resolve().parents[4]
  procs = [subprocess.Popen([sys.executable, "-c", code], cwd=root, env=env, stdout=subprocess.PIPE, text=True) for _ in range(4)]
  accepted = sum(int(p.communicate(timeout=60)[0].split()[-1]) for p in procs)
  assert accepted == 300
  assert mu.read_usage(tmp_path / "MapboxUsage.json")[1] == {"directions": 300}  # and nothing a process counted was lost at its exit


def test_threads_share_one_counter(tmp_path):
  meter = make(tmp_path, limits={"directions": 300})
  results = []

  def work():
    results.extend(meter.reserve("directions") for _ in range(50))
  threads = [threading.Thread(target=work) for _ in range(8)]
  for t in threads:
    t.start()
  for t in threads:
    t.join()
  assert sum(results) == 300 and meter.used("directions") == 300


# ---------------------------------------------------------------------------------- the month

def test_the_next_month_starts_every_count_again_from_zero(tmp_path):
  clock = Time(DEC)
  meter = make(tmp_path, clock, limits={"geocoding": 2})
  assert meter.reserve("geocoding") and meter.reserve("geocoding") and not meter.reserve("geocoding")
  clock.t = JAN
  assert not meter.blocked("geocoding") and meter.reserve("geocoding") and meter.used("geocoding") == 1
  meter.flush()
  assert saved(tmp_path) == ("2027-01", {"geocoding": 1})


def test_a_process_started_in_a_new_month_does_not_use_the_old_counts(tmp_path):
  clock = Time(DEC)
  first = make(tmp_path, clock, limits={"geocoding": 2})
  first.reserve("geocoding", 2)
  first.flush()
  clock.t = JAN
  fresh = make(tmp_path, clock)
  assert fresh.used("geocoding") == 0 and fresh.reserve("geocoding")


def test_a_wrong_clock_never_resets_the_counts(tmp_path):
  clock = Time(DEC)
  meter = make(tmp_path, clock, limits={"geocoding": 2})
  meter.reserve("geocoding", 2)
  for wrong in (NOV, 0.0, 86_400.0):  # behind by a month, and a clock that has not been set
    clock.t = wrong
    assert meter.blocked("geocoding") and not meter.reserve("geocoding")
  meter.flush()
  clock.t = 0.0
  restarted = make(tmp_path, clock)  # a process that starts before the clock is set takes over the saved month
  assert restarted.used("geocoding") == 2 and not restarted.reserve("geocoding")
  assert saved(tmp_path) == ("2026-12", {"geocoding": 2})


def test_months_and_names():
  assert mu.month_of(DEC) == "2026-12" and mu.month_of(JAN) == "2027-01"
  assert mu.next_month("2026-12") == "2027-01" and mu.next_month("2026-11") == "2026-12"
  assert mu.month_name("2026-12") == "December" and mu.month_name("2027-01") == "January"


# ---------------------------------------------------------------------------------- reading the saved counts

def test_the_saved_counts_say_whether_a_service_is_at_its_limit(tmp_path, monkeypatch):
  monkeypatch.setattr(mu, "EXTRA_PARAMS_DIR", tmp_path)
  clock, mono = Time(DEC), Time(1000)
  usage, limits = tmp_path / "MapboxUsage.json", tmp_path / "MapboxLimits.json"

  def blocked():
    mono.t += 10  # (past the few seconds an answer is kept)
    return mu.file_blocked("static_tiles", clock=clock, mono=mono)
  assert not blocked()  # no file: nothing counted
  usage.write_text(json.dumps({"month": "2026-12", "counts": {"static_tiles": 179_999}}))
  assert not blocked()
  usage.write_text(json.dumps({"month": "2026-12", "counts": {"static_tiles": 180_000}}))
  assert blocked()
  limits.write_text(json.dumps({"static_tiles": None}))
  assert not blocked()  # no limit
  limits.write_text(json.dumps({"static_tiles": 100}))
  assert blocked()
  clock.t = JAN
  assert not blocked()  # last month's counts
  clock.t = 0.0
  assert blocked()  # a clock that is not set yet: the saved month is taken as it is


def test_the_saved_counts_are_read_only_every_few_seconds(tmp_path, monkeypatch):
  monkeypatch.setattr(mu, "EXTRA_PARAMS_DIR", tmp_path)
  clock, mono = Time(DEC), Time(1000)
  (tmp_path / "MapboxUsage.json").write_text(json.dumps({"month": "2026-12", "counts": {"static_tiles": 180_000}}))
  assert mu.file_blocked("static_tiles", clock=clock, mono=mono)
  (tmp_path / "MapboxUsage.json").write_text(json.dumps({"month": "2026-12", "counts": {}}))
  assert mu.file_blocked("static_tiles", clock=clock, mono=mono)  # the screen asks every frame: the files are not read every time
  mono.t += mu.BLOCKED_CACHE_S + 1
  assert not mu.file_blocked("static_tiles", clock=clock, mono=mono)


def test_the_map_falls_back_to_openstreetmap_only_for_mapbox_at_its_limit(tmp_path, monkeypatch):
  import time

  from openpilot.sunnypilot.navd import tile_sources as ts
  monkeypatch.setattr(mu, "EXTRA_PARAMS_DIR", tmp_path)
  month = mu.month_of(time.time())  # noqa: TID251  (the counts' month is the wall-clock month)
  (tmp_path / "MapboxUsage.json").write_text(json.dumps({"month": month, "counts": {"static_tiles": 10}}))
  assert ts.effective_source("mapbox") == "mapbox" and ts.effective_source("osm") == "osm"
  (tmp_path / "MapboxLimits.json").write_text(json.dumps({"static_tiles": 10}))
  mu._blocked_cache.clear()
  assert ts.effective_source("mapbox") == "osm" and ts.effective_source("osm") == "osm"
  (tmp_path / "MapboxUsage.json").write_text(json.dumps({"month": month, "counts": {"static_tiles": 3}}))
  mu._blocked_cache.clear()
  assert ts.effective_source("mapbox") == "mapbox"
  # a process whose own counter says so, even when the file could not be written
  meter = make(tmp_path, limits={"static_tiles": 1})
  meter.reserve("static_tiles")
  assert ts.effective_source("mapbox", meter) == "osm"


# ---------------------------------------------------------------------------------- a bad file or disk

def test_a_damaged_file_starts_again_from_zero_and_is_repaired(tmp_path):
  (tmp_path / "usage.json").write_text("{this is not json")
  meter = make(tmp_path)
  assert meter.reserve("directions") and meter.used("directions") == 1
  meter.flush()
  assert saved(tmp_path) == ("2026-12", {"directions": 1})
  (tmp_path / "usage.json").write_text(json.dumps({"month": "2026-12", "counts": {"directions": -4, "static_tiles": "x", "other": 9}}))
  assert make(tmp_path).used("directions") == 0  # wrong entries count as nothing


def test_a_disk_that_cannot_be_written_still_limits_in_memory(tmp_path):
  (tmp_path / "blocker").write_text("a file where the folder should be")
  meter = mu.UsageMeter(path=tmp_path / "blocker" / "usage.json", limits_path=tmp_path / "limits.json", clock=Time(), mono=Time(1000))
  (tmp_path / "limits.json").write_text(json.dumps({"geocoding": 3}))
  assert [meter.reserve("geocoding") for _ in range(5)] == [True, True, True, False, False]
  assert meter.used("geocoding") == 3


def test_a_write_that_fails_keeps_the_requests_for_the_next_try(tmp_path, monkeypatch):
  import os
  meter = make(tmp_path, limits={"directions": 100})
  meter.reserve("directions", 5)
  real_replace = os.replace
  monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
  meter.flush()
  assert meter.used("directions") == 5  # still counted
  monkeypatch.setattr(os, "replace", real_replace)
  meter.flush()
  assert saved(tmp_path)[1] == {"directions": 5}  # and written once the disk works again, not twice


# ---------------------------------------------------------------------------------- what people read

def test_the_summary_says_what_was_used_and_what_has_stopped():
  limits = {k: v[1] for k, v in mu.SERVICES.items()}
  text = mu.summary("2026-12", {"static_images": 1234, "directions": 5}, limits)
  assert "December" in text and "panel pictures 1,234/40,000" in text and "routes 5/80,000" in text and "STOPPED" not in text
  text = mu.summary("2026-12", {"static_images": 40_000}, limits)
  assert "STOPPED until January 1 (UTC): Static Images API." in text
  assert "no limit" in mu.summary("2026-12", {}, {**limits, "geocoding": None})
  assert "not counted yet" in mu.summary(None, {}, limits)


def test_the_stop_is_said_once_per_service_and_month(tmp_path):
  said, clock = [], Time(DEC)
  meter = make(tmp_path, clock, limits={"geocoding": 1}, log=said.append)
  for _ in range(4):
    meter.reserve("geocoding")
  assert len(said) == 1 and "Temporary Geocoding API stopped" in said[0] and "1 of 1" in said[0]
  clock.t = JAN
  for _ in range(4):
    meter.reserve("geocoding")
  assert len(said) == 2


def test_the_command_line_sets_counts_and_limits(tmp_path, monkeypatch, capsys):
  monkeypatch.setattr(mu, "EXTRA_PARAMS_DIR", tmp_path)
  mu.main(["count", "static_images=1234", "directions=7"])
  out = capsys.readouterr().out
  assert "panel pictures 1,234/40,000" in out and "routes 7/80,000" in out
  mu.main(["limit", "static_images=50000", "geocoding=off"])
  out = capsys.readouterr().out
  assert "panel pictures 1,234/50,000" in out and "address lookups 0/no limit" in out
  with pytest.raises(SystemExit):
    mu.main(["limit", "nonsense=3"])
  with pytest.raises(SystemExit):
    mu.main(["count", "directions=many"])


# ---------------------------------------------------------------------------------- every caller asks the counter first

def png():
  return b"\x89PNG\r\n\x1a\n" + b"x" * 400


def test_mapbox_tiles_stop_at_the_limit_and_come_back_with_the_month(tmp_path):
  from openpilot.sunnypilot.navd import tile_cache as tc
  clock, asked = Time(DEC), []

  def get(url, timeout=0):
    asked.append(url)
    return NS(status_code=200, content=png(), headers={"Content-Type": "image/png"})
  meter = make(tmp_path, clock, limits={"static_tiles": 2})
  fetcher = tc.TileFetcher(tc.TileStore(tmp_path / "tiles", "mapbox/x"), lambda: "pk.t", get=get, meter=meter, per_minute=1000)
  tiles = [(15, 100 + i, 200) for i in range(5)]
  assert fetcher.fetch_missing(tiles, limit=5) == 2 and len(asked) == 2  # the third and later are not even asked
  assert [fetcher.fetch(t) for t in tiles[2:]] == [False, False, False] and len(asked) == 2 and fetcher.last_error == ""
  assert fetcher.fetch(tiles[0])  # a stored tile is still served: nothing is asked for it
  clock.t = JAN
  assert fetcher.fetch_missing(tiles, limit=5) == 2 and len(asked) == 4  # the new month allows its own two


def test_openstreetmap_tiles_are_not_counted_against_mapbox(tmp_path):
  from openpilot.sunnypilot.navd import tile_cache as tc
  from openpilot.sunnypilot.navd import tile_sources as ts
  assert ts.OsmTileFetcher(tc.TileStore(tmp_path, "osm")).meter is None


def test_the_speed_limit_lookup_stops_at_the_limit_and_says_so(tmp_path):
  from openpilot.sunnypilot.navd import mapbox_speed as ms
  calls = []
  body = {"code": "Ok", "matchings": [{"legs": [{"annotation": {"maxspeed": [{"speed": 50, "unit": "km/h"}]}}]}]}

  def get(url, params, timeout):
    calls.append(url)
    return NS(status_code=200, json=lambda: body)
  engine = ms.MapboxSpeed(token_getter=lambda: "pk.a.b", get=get, usage=make(tmp_path, limits={"map_matching": 1}))
  for i in range(6):
    engine.add_fix(121.50 + i * 0.0003, 25.03, 1.79e9 + i * 2)
  engine.query(100.0)
  assert engine.status == "ok" and len(calls) == 1
  engine.query(200.0)
  assert engine.status == "limit" and len(calls) == 1 and engine.requests == 1 and engine.backoff_until > 200.0
  assert not engine.due(210.0, 10.0)  # and it stays quiet for a while instead of asking every second


def test_the_panel_picture_stops_at_the_limit(tmp_path, monkeypatch):
  """mapbox_map.main() for real with a scripted message bus: six passes a minute and a half apart, two pictures allowed."""
  import types

  from openpilot.sunnypilot.navd import mapbox_map as mm
  (tmp_path / "MapboxLimits.json").write_text(json.dumps({"static_images": 2}))  # the shared meter's file
  pictures, asked = [], []
  clock = Time(5000.0)

  class Stop(Exception):
    pass

  class SM:
    seen = {"navRoute": True}

    def __init__(self, services):
      self.n = 0
      self.data = {"navRoute": NS(coordinates=[NS(latitude=25.0 + i * 1e-3, longitude=121.5) for i in range(5)]),
                   "gps": NS(latitude=25.0, longitude=121.5, bearingDeg=0.0, speed=0.0)}

    def update(self, timeout=0):
      self.n += 1
      clock.t += 100.0  # a parked refresh is due every pass
      if self.n > 6:
        raise Stop

    def __getitem__(self, key):
      return self.data[key]

  class Publisher:
    def submit(self, content):
      pictures.append(content)

  class Params:
    def get(self, key):
      return {"latitude": 25.03, "longitude": 121.55}

  def stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    monkeypatch.setitem(sys.modules, name, module)
    return module
  messaging = stub("openpilot.cereal.messaging", SubMaster=SM)
  import openpilot.cereal
  monkeypatch.setattr(openpilot.cereal, "messaging", messaging, raising=False)
  stub("openpilot.common.params", Params=Params)
  stub("openpilot.common.swaglog", cloudlog=NS(warning=lambda *a, **k: None))
  stub("openpilot.selfdrive.navigation.helpers", latest_gps_source=lambda sm: "gps")
  stub("openpilot.sunnypilot.navd.map_stream", MapStreamPublisher=Publisher)
  monkeypatch.setattr(mm, "get_mapbox_token", lambda params=None: "pk.t")
  monkeypatch.setattr(mm, "time", NS(monotonic=clock))
  monkeypatch.setattr(requests, "get", lambda url, timeout=0: (asked.append(url), NS(status_code=200, content=png()))[1])
  with pytest.raises(Stop):
    mm.main()
  assert len(asked) == 2 and len(pictures) == 2  # two pictures, then none until the month changes
  assert mu.shared().blocked("static_images")


def test_the_address_lookup_stops_at_the_limit_and_the_link_view_is_used(tmp_path):
  from openpilot.sunnypilot.navd import local_server as ls
  asked = []

  def get(url, **kw):
    asked.append(url)
    return NS(json=lambda: {"features": [{"center": [121.28, 24.93]}]})
  meter = make(tmp_path, limits={"geocoding": 1})
  assert ls.geocode_address("Zhongzheng Rd 95", None, "pk.t", get=get, usage=meter) == (24.93, 121.28)
  assert ls.geocode_address("Zhongzheng Rd 95", None, "pk.t", get=get, usage=meter) is None and len(asked) == 1
  # a link whose address can't be looked up falls back to the view it shows
  link = "https://maps.google.com/?daddr=Zhongzheng+Rd+95,+Taoyuan&saddr=24.8,120.9"
  page = '"center=24.9331712%2C121.2776448"'
  response = NS(history=[], url=link, text=page, headers={})
  assert ls.resolve_short_link("https://maps.app.goo.gl/x", token="pk.t", get=lambda *a, **k: response, google_key="",
                               geocode=lambda text, near, token, get=None: ls.geocode_address(text, near, token, get=get, usage=meter)
                               ) == (24.9331712, 121.2776448)


def test_the_page_status_line_shows_the_use_and_what_has_stopped(tmp_path, monkeypatch):
  from openpilot.sunnypilot.navd import local_server as ls
  monkeypatch.setattr(ls, "get_mapbox_token", lambda params=None: None)
  monkeypatch.setattr(ls, "get_google_key", lambda: None)
  monkeypatch.setattr(ls, "read_status", lambda: ("idle", "No destination"))
  monkeypatch.setattr(ls.tailscale, "describe", lambda: "Tailscale off")
  handler = NS(params=NS(get=lambda key: None))
  mu.shared().reserve("directions", 3)
  line = ls.Handler._status(handler)
  assert "Mapbox use in " in line and "routes 3/80,000" in line and "STOPPED" not in line  # this process's requests are included
  mu.set_values(counts={"geocoding": 80_000})
  line = ls.Handler._status(handler)
  assert "STOPPED until " in line and "Temporary Geocoding API" in line


def test_the_limit_has_a_message_for_the_screens():
  from openpilot.sunnypilot.navd import status
  assert status.MESSAGES["limit"] == "Mapbox monthly limit reached"
