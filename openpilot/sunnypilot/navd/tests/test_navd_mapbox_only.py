"""snjvirtual/sunnypilot: navd routes only through Mapbox with the saved token, from any GPS source, and says why not.
Runs off-device: the device-only modules (messaging, params, swaglog, comma api) are stubbed."""
import importlib
import json
import sys
import types

import pytest


class FakeParams:
  def __init__(self, store=None):
    self.store = dict(store or {})

  def get(self, key, *a, **k):
    return self.store.get(key)

  def put(self, key, value, *a, **k):
    self.store[key] = value

  def remove(self, key):
    self.store.pop(key, None)


class Msg(types.SimpleNamespace):
  pass


class FakeSM:
  def __init__(self, services):
    self.data = {s: Msg(hasFix=False, latitude=0., longitude=0., bearingDeg=0., speed=0.) for s in services}
    self.valid = dict.fromkeys(services, False)
    self.recv_time = dict.fromkeys(services, -100.0)
    self.logMonoTime = dict.fromkeys(services, 0)
    self.frame = 0

  def update(self, timeout=0):
    self.frame += 1

  def __getitem__(self, s):
    return self.data[s]

  def fix(self, service, lat, lon, now, speed=10., bearing=90.):
    self.data[service] = Msg(hasFix=True, latitude=lat, longitude=lon, bearingDeg=bearing, speed=speed)
    self.valid[service], self.recv_time[service] = True, now
    self.logMonoTime[service] = int(now * 1e9)


class FakePM:
  def __init__(self):
    self.sent = []

  def send(self, service, msg):
    self.sent.append((service, msg))


@pytest.fixture
def navd(monkeypatch, tmp_path):
  monkeypatch.setenv("PARAMS_EXTRA_DIR", str(tmp_path))
  monkeypatch.delenv("MAPBOX_TOKEN", raising=False)

  def message(service, valid=True):
    m = types.SimpleNamespace(valid=valid)
    setattr(m, service, types.SimpleNamespace(coordinates=[]))
    return m
  stubs = {
    "openpilot.cereal.messaging": types.SimpleNamespace(new_message=message, SubMaster=FakeSM, PubMaster=lambda s: FakePM()),
    "openpilot.common.params": types.SimpleNamespace(Params=FakeParams, UnknownKeyName=KeyError),
    "openpilot.common.swaglog": types.SimpleNamespace(cloudlog=types.SimpleNamespace(
      warning=lambda *a, **k: None, event=lambda *a, **k: None, exception=lambda *a, **k: None, info=lambda *a, **k: None)),
    "openpilot.common.realtime": types.SimpleNamespace(Ratekeeper=object),
    "openpilot.common.api": types.SimpleNamespace(API_HOST="https://api.commadotai.com", Api=lambda *a: pytest.fail("comma Api used")),
  }
  for name, module in stubs.items():
    monkeypatch.setitem(sys.modules, name, module)
  import openpilot
  cereal = types.ModuleType("openpilot.cereal")
  cereal.messaging = stubs["openpilot.cereal.messaging"]
  monkeypatch.setitem(sys.modules, "openpilot.cereal", cereal)
  monkeypatch.setattr(openpilot, "cereal", cereal, raising=False)
  for name in ("openpilot.sunnypilot.navd.mapbox", "openpilot.sunnypilot.navd.status", "openpilot.selfdrive.navigation.navd",
               "openpilot.sunnypilot.navd.navd"):
    sys.modules.pop(name, None)
  module = importlib.import_module("openpilot.sunnypilot.navd.navd")
  yield module, tmp_path
  for name in ("openpilot.sunnypilot.navd.mapbox", "openpilot.sunnypilot.navd.status", "openpilot.sunnypilot.navd.navd"):
    sys.modules.pop(name, None)


class Resp:
  def __init__(self, code, body):
    self.status_code, self.body = code, body

  def json(self):
    return self.body


ROUTE = {"routes": [{"distance": 5200, "duration": 600, "legs": [{"steps": [
  {"geometry": {"coordinates": [[121.50, 25.00], [121.55, 25.03]]}, "distance": 5200, "duration": 600,
   "bannerInstructions": [], "maneuver": {"type": "arrive"}}]}]}]}


def engine(module, tmp_path, store=None):
  sm = FakeSM(module.GPS_SERVICES)
  e = module.RouteEngineSP(sm, FakePM(), FakeParams(store))
  return e, sm


def status(tmp_path):
  return json.loads((tmp_path / "NavStatus.json").read_text())


def test_language_mapping(navd):
  m, _ = navd
  assert m.mapbox_language("main_zh-CHT") == "zh-Hant" and m.mapbox_language("main_en") == "en"
  assert m.mapbox_language(None) == "en" and m.mapbox_language("") == "en"  # English names by default


def test_any_gps_source_freshest_wins(navd, monkeypatch):
  m, _ = navd
  sm = FakeSM(m.GPS_SERVICES)
  assert m.latest_gps(sm, now=10.)[0] is None
  sm.fix("gpsLocation", 25.0, 121.5, now=9.0)
  sm.fix("gpsLocationExternal", 25.1, 121.6, now=9.5)
  assert m.latest_gps(sm, now=10.)[0] == "gpsLocationExternal"
  assert m.latest_gps(sm, now=12.)[0] is None  # all older than 2 s


def test_no_token_never_uses_comma_and_says_so(navd, monkeypatch):
  m, tmp = navd
  monkeypatch.setattr(m.requests, "get", lambda *a, **k: pytest.fail("no request without a token"))
  e, sm = engine(m, tmp, {"NavDestination": {"latitude": 25.03, "longitude": 121.55}})
  sm.fix("gpsLocation", 25.0, 121.5, now=m.time.monotonic())
  e.update()
  assert status(tmp)["state"] == "no_token" and e.route is None


def test_route_with_saved_token_and_parked_has_no_bearing(navd, monkeypatch):
  m, tmp = navd
  (tmp / "MapboxToken").write_text("pk.abc.def")
  calls = []

  def get(url, params, timeout):
    calls.append((url, dict(params)))
    return Resp(200, ROUTE)
  monkeypatch.setattr(m.requests, "get", get)
  e, sm = engine(m, tmp, {"NavDestination": {"latitude": 25.03, "longitude": 121.55}, "LanguageSetting": "main_zh-CHT"})
  sm.fix("gpsLocation", 25.0, 121.5, now=m.time.monotonic(), speed=0.)
  e.update()
  url, params = calls[0]
  assert url.startswith("https://api.mapbox.com/directions/v5/mapbox/driving-traffic/")
  assert params["access_token"] == "pk.abc.def" and params["language"] == "zh-Hant" and "bearings" not in params
  assert params["annotations"] == "maxspeed"
  assert e.route is not None and status(tmp)["state"] == "routing" and "5.2 km" in status(tmp)["detail"]


def test_language_refused_is_retried_and_errors_are_reported(navd, monkeypatch):
  m, tmp = navd
  (tmp / "MapboxToken").write_text("pk.abc.def")
  answers = [Resp(422, {"message": "language invalid"}), Resp(200, ROUTE)]
  sent = []
  monkeypatch.setattr(m.requests, "get", lambda url, params, timeout: (sent.append(dict(params)), answers.pop(0))[1])
  e, sm = engine(m, tmp, {"NavDestination": {"latitude": 25.03, "longitude": 121.55}, "LanguageSetting": "main_xx"})
  sm.fix("gpsLocationSP", 25.0, 121.5, now=m.time.monotonic())
  e.update()
  assert "language" in sent[0] and "language" not in sent[1] and e.route is not None

  monkeypatch.setattr(m.requests, "get", lambda url, params, timeout: Resp(401, {"message": "Not Authorized - Invalid Token"}))
  e2, sm2 = engine(m, tmp, {"NavDestination": {"latitude": 25.04, "longitude": 121.55}})  # not the trip kept above
  sm2.fix("gpsLocation", 25.0, 121.5, now=m.time.monotonic())
  e2.update()
  s = status(tmp)
  assert s["state"] == "error" and "401" in s["detail"] and "Invalid Token" in s["detail"] and "pk." not in s["detail"]


def test_gps_wait_says_why(navd):
  m, _ = navd
  sm = FakeSM(m.GPS_SERVICES)
  assert m.gps_wait_detail(sm, now=10.) == "no GPS receiver is sending data"
  sm.data["gpsLocationExternal"] = Msg(hasFix=False, satelliteCount=4)
  sm.recv_time["gpsLocationExternal"] = 9.5
  assert m.gps_wait_detail(sm, now=10.).startswith("u-blox sees 4 satellites")
  sm.data["gpsLocationExternal"] = Msg(hasFix=False, satelliteCount=0)
  assert m.gps_wait_detail(sm, now=10.).startswith("u-blox has no fix yet")


def test_no_route_is_asked_for_at_the_months_limit_and_the_screen_says_why(navd, monkeypatch):
  m, tmp = navd
  (tmp / "MapboxToken").write_text("pk.abc.def")
  (tmp / "MapboxLimits.json").write_text(json.dumps({"directions": 1}))
  sent = []
  monkeypatch.setattr(m.requests, "get", lambda url, params, timeout: (sent.append(url), Resp(200, ROUTE))[1])
  destination = {"NavDestination": {"latitude": 25.03, "longitude": 121.55}}
  e, sm = engine(m, tmp, destination)
  sm.fix("gpsLocation", 25.0, 121.5, now=m.time.monotonic())
  e.update()
  assert len(sent) == 1 and e.route is not None and status(tmp)["state"] == "routing"  # the one allowed request
  e.calculate_route((121.56, 25.04))  # a re-route: over the limit
  assert len(sent) == 1 and e.route is None
  s = status(tmp)
  assert s["state"] == "limit" and "Directions API" in s["detail"] and "resumes" in s["detail"] and "pk." not in s["detail"]
  from openpilot.sunnypilot.navd import status as nav_status
  assert nav_status.read_status(tmp / "NavStatus.json")[1].startswith("Mapbox monthly limit reached: Directions API: 1 of 1 requests used this month, resumes ")


def test_the_language_retry_is_a_second_request_and_needs_room_for_it(navd, monkeypatch):
  m, tmp = navd
  (tmp / "MapboxToken").write_text("pk.abc.def")
  (tmp / "MapboxLimits.json").write_text(json.dumps({"directions": 1}))
  sent = []
  monkeypatch.setattr(m.requests, "get", lambda url, params, timeout: (sent.append(dict(params)), Resp(422, {"message": "language invalid"}))[1])
  e, sm = engine(m, tmp, {"NavDestination": {"latitude": 25.03, "longitude": 121.55}, "LanguageSetting": "main_xx"})
  sm.fix("gpsLocation", 25.0, 121.5, now=m.time.monotonic())
  e.update()
  assert len(sent) == 1 and "language" in sent[0]  # the retry without it would be a second request: over the limit
  assert e.route is None and status(tmp)["state"] == "error" and "422" in status(tmp)["detail"]
