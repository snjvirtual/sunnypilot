"""snjvirtual/sunnypilot: Mapbox speed limit of the road (Map Matching) and the OSM-first map source."""
from types import SimpleNamespace

import requests

from openpilot.sunnypilot.navd import mapbox_speed as ms
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import map_slot

KPH = 1 / 3.6


def body(*entries):
  return {"code": "Ok", "matchings": [{"legs": [{"annotation": {"maxspeed": list(entries)}}]}]}


def test_parse_maxspeed():
  assert abs(ms.parse_maxspeed(body({"speed": 50, "unit": "km/h"}), ) - 50 * KPH) < 1e-6
  assert abs(ms.parse_maxspeed(body({"speed": 40, "unit": "km/h"}, {"speed": 30, "unit": "mph"})) - 30 * ms.MPH) < 1e-6
  assert ms.parse_maxspeed(body({"speed": 60, "unit": "km/h"}, {"unknown": True})) == 0.0  # the last segment decides
  assert ms.parse_maxspeed(body({"none": True})) == 0.0
  assert ms.parse_maxspeed({"code": "NoMatch", "matchings": []}) is None


class Resp:
  def __init__(self, code, data):
    self.status_code, self.data = code, data

  def json(self):
    return self.data


def drive(engine, n, start_lon=121.50, lat=25.03, step_deg=0.0003, t0=1.79e9):
  """n fixes ~30 m apart, eastwards."""
  for i in range(n):
    engine.add_fix(start_lon + i * step_deg, lat, t0 + i * 2)


def test_queries_only_moving_with_token_and_spaced(monkeypatch):
  calls = []
  engine = ms.MapboxSpeed(token_getter=lambda: "pk.a.b",
                          get=lambda url, params, timeout: (calls.append((url, params)), Resp(200, body({"speed": 50, "unit": "km/h"})))[1])
  drive(engine, 2)
  assert not engine.due(100.0, 10.0)            # fewer than 3 points
  drive(engine, 4)
  assert not engine.due(100.0, 1.0)             # parked
  assert engine.due(100.0, 10.0)
  engine.query(100.0)
  url, params = calls[0]
  assert "/matching/v5/mapbox/driving/" in url and params["annotations"] == "maxspeed" and params["access_token"] == "pk.a.b"
  assert params["overview"] == "full"  # Mapbox refuses maxspeed otherwise (422 "Overview option must be full for maxspeed")
  assert len(params["radiuses"].split(";")) == len(params["timestamps"].split(";")) == len(url.rsplit("/", 1)[1].split(";"))
  limit, valid, _ = engine.current(101.0)
  assert valid and abs(limit - 50 * KPH) < 1e-6
  assert not engine.due(103.0, 10.0)            # too soon and not far enough
  drive(engine, 12, start_lon=121.502)           # ~360 m further
  assert engine.due(110.0, 10.0)
  assert engine.current(100.0 + ms.HOLD_S + 1)[1] is False  # expired


def test_no_token_and_errors_back_off():
  engine = ms.MapboxSpeed(token_getter=lambda: None, get=lambda *a, **k: (_ for _ in ()).throw(AssertionError("no request")))
  drive(engine, 5)
  assert engine.due(10.0, 10.0)
  engine.query(10.0)
  assert engine.status == "no_token" and not engine.due(20.0, 10.0)

  engine = ms.MapboxSpeed(token_getter=lambda: "pk.a.b", get=lambda *a, **k: Resp(401, {"message": "Not Authorized - Invalid Token"}))
  drive(engine, 5)
  engine.query(10.0)
  assert engine.status.startswith("error: 401") and "pk." not in engine.status and not engine.due(300.0, 10.0)

  def offline(*a, **k):
    raise requests.ConnectionError()
  engine = ms.MapboxSpeed(token_getter=lambda: "pk.a.b", get=offline)
  drive(engine, 5)
  engine.query(10.0)
  assert engine.status.startswith("error: no connection") and engine.current(11.0)[1] is False


def test_hourly_cap():
  engine = ms.MapboxSpeed(token_getter=lambda: "pk.a.b", get=lambda *a, **k: Resp(200, body({"speed": 50, "unit": "km/h"})))
  engine.queries = [1000.0 + i for i in range(ms.MAX_PER_HOUR)]
  drive(engine, 5)
  assert not engine.due(2000.0, 10.0) and engine.status == "rate_limited"


class SM:
  def __init__(self, osm_stamp, mapbox=None, recv=None):
    self.data = {"gpsLocation": SimpleNamespace(unixTimestampMillis=osm_stamp * 1e3), "liveMapDataSP": SimpleNamespace()}
    if mapbox is not None:
      self.data["mapboxSpeedLimitSP"] = mapbox
    self.recv_time = recv or {}

  def __getitem__(self, k):
    return self.data[k]


def test_map_data_age_wall_clock_stamp_uses_receive_time():
  now = 5000.0  # monotonic
  assert map_slot.map_data_age(SM(now - 3), "gpsLocation", now) == 3  # monotonic-clock stamp (upstream tests)
  # wall-time stamp (the device): the age of liveMapDataSP's arrival, not now - 1.79e9
  assert map_slot.map_data_age(SM(1.79e9, recv={"liveMapDataSP": now - 1}), "gpsLocation", now) == 1
  assert map_slot.map_data_age(SM(0.0, recv={"liveMapDataSP": 0.0}), "gpsLocation", now) == float("inf")


def test_osm_first_then_mapbox():
  now = 100.0
  fresh = SimpleNamespace(valid=True, speedLimit=60 * KPH)
  sm = SM(now, mapbox=fresh, recv={"mapboxSpeedLimitSP": now - 1})
  assert map_slot.osm_or_mapbox(50 * KPH, sm, now) == (50 * KPH, "osm")
  assert map_slot.osm_or_mapbox(0.0, sm, now) == (60 * KPH, "mapbox")
  stale = SM(now, mapbox=fresh, recv={"mapboxSpeedLimitSP": now - 30})
  assert map_slot.osm_or_mapbox(0.0, stale, now) == (0.0, "")
  assert map_slot.osm_or_mapbox(0.0, SM(now, mapbox=SimpleNamespace(valid=False, speedLimit=60 * KPH), recv={"mapboxSpeedLimitSP": now}), now) == (0.0, "")
  assert map_slot.osm_or_mapbox(0.0, SM(now), now) == (0.0, "")  # no mapbox_speed at all
