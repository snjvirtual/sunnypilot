#!/usr/bin/env python3
"""
snjvirtual/sunnypilot: off-device simulation of navigation and map speed limits, with this repo's real code.

Real: the destination page server (local_server, over HTTP), navd's RouteEngineSP, mapbox_speed, the speed-limit
resolver and map_slot, NavStatus. Simulated: Mapbox (a local HTTP server answering /tokens/v2, /directions/v5 and
/matching/v5 like Mapbox does), the GPS fixes of a drive, OSM (liveMapDataSP) and the device-only modules (params,
messaging, swaglog). Run from the repo root:  python3 tools/c3xl_nav_sim.py
"""
import json
import math
import os
import sys
import tempfile
import threading
import time
import types
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
EXTRA = Path(tempfile.mkdtemp(prefix="params_extra_"))
os.environ["PARAMS_EXTRA_DIR"] = str(EXTRA)
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ.pop("MAPBOX_TOKEN", None)

GOOD_TOKEN = "pk.eyJ1Ijoic2ltIn0.simulatedTOKEN1234"
START = (121.5170, 25.0478)       # lon, lat: Taipei Main Station
TURN = (121.5440, 25.0478)        # east along the road, then south
DEST = (121.5440, 25.0330)
KPH = 1 / 3.6
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
  results.append((name, ok, detail))
  print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


# ---------------------------------------------------------------- device-only modules

class FakeParams:
  store: dict = {}
  defaults = {"SpeedLimitPolicy": 3, "SpeedLimitOffsetType": 0, "SpeedLimitValueOffset": 0, "SpeedLimitMode": 1,
              "IsMetric": True, "LanguageSetting": "main_zh-CHT"}

  def __init__(self, *a, **k):
    pass

  def get(self, key, *a, return_default=False, **k):
    return FakeParams.store.get(key, FakeParams.defaults.get(key))

  def get_bool(self, key, *a, **k):
    return bool(self.get(key))

  def put(self, key, value, *a, **k):
    FakeParams.store[key] = value

  def remove(self, key):
    FakeParams.store.pop(key, None)


sent: list = []


def new_message(service, valid=True):
  msg = SimpleNamespace(valid=valid, which=service)
  setattr(msg, service, SimpleNamespace(coordinates=[], maneuverPrimaryText="", maneuverSecondaryText="",
                                        maneuverType="", maneuverModifier="", maneuverDistance=0.0,
                                        distanceRemaining=0.0, timeRemaining=0.0, showFull=False))
  return msg


class PM:
  def __init__(self, services=()):
    pass

  def send(self, service, msg):
    sent.append((service, msg))


log = SimpleNamespace(warning=lambda *a, **k: None, event=lambda *a, **k: print("    navd log:", a, k),
                      exception=lambda *a, **k: None, info=lambda *a, **k: None, debug=lambda *a, **k: None)
messaging = types.SimpleNamespace(new_message=new_message, PubMaster=PM, SubMaster=None)
for name, module in {
  "openpilot.common.params": types.SimpleNamespace(Params=FakeParams, UnknownKeyName=KeyError),
  "openpilot.common.swaglog": types.SimpleNamespace(cloudlog=log),
  "openpilot.common.realtime": types.SimpleNamespace(Ratekeeper=object, DT_MDL=0.05),
  "openpilot.common.api": types.SimpleNamespace(API_HOST="https://api.commadotai.com",
                                               Api=lambda *a: (_ for _ in ()).throw(AssertionError("comma Api used"))),
  "openpilot.cereal.messaging": messaging,
}.items():
  sys.modules[name] = module
import openpilot  # noqa: E402
import openpilot.cereal as cereal  # noqa: E402  (real capnp schemas)
cereal.messaging = messaging
openpilot.cereal = cereal


# ---------------------------------------------------------------- fake Mapbox

mapbox_calls: list[tuple[str, dict]] = []


def leg_along(a, b, n=6):
  return [[a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n] for i in range(n + 1)]


def dist_m(a, b):
  x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
  return 6371000 * math.hypot(x, math.radians(b[1] - a[1]))


class FakeMapbox(BaseHTTPRequestHandler):
  def log_message(self, *a):
    pass

  def reply(self, code, body):
    data = json.dumps(body).encode()
    self.send_response(code)
    self.send_header("Content-Type", "application/json")
    self.send_header("Content-Length", str(len(data)))
    self.end_headers()
    self.wfile.write(data)

  def do_GET(self):
    url = urllib.parse.urlsplit(self.path)  # not urlparse: it cuts the path at ';' (Mapbox's coordinate separator)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
    mapbox_calls.append((url.path.split("/")[1], q))
    if q.get("access_token") != GOOD_TOKEN:
      code = "TokenInvalid" if url.path.startswith("/tokens") else None
      return self.reply(401, {"code": code} if code else {"message": "Not Authorized - Invalid Token"})
    if url.path.startswith("/tokens/v2"):
      return self.reply(200, {"code": "TokenValid"})
    coords = [tuple(map(float, c.split(","))) for c in url.path.rsplit("/", 1)[1].split(";")]
    if url.path.startswith("/directions/v5"):
      if q.get("language") not in (None, "en", "zh-Hant", "zh-Hans"):
        return self.reply(422, {"message": "language must be a supported language"})
      start, dest = coords[0], coords[-1]
      turn = (dest[0], start[1])
      d1, d2 = dist_m(start, turn), dist_m(turn, dest)
      steps = [
        {"geometry": {"coordinates": leg_along(start, turn)}, "distance": d1, "duration": d1 / 11,
         "maneuver": {"type": "depart"},
         "bannerInstructions": [{"distanceAlongGeometry": d1, "primary": {"text": "右轉 往 南 (Turn right)", "type": "turn",
                                                                           "modifier": "right"}}]},
        {"geometry": {"coordinates": leg_along(turn, dest)}, "distance": d2, "duration": d2 / 11,
         "maneuver": {"type": "turn"},
         "bannerInstructions": [{"distanceAlongGeometry": d2, "primary": {"text": "抵達目的地 (Arrive)", "type": "arrive",
                                                                           "modifier": "straight"}}]},
        {"geometry": {"coordinates": [list(dest), list(dest)]}, "distance": 0, "duration": 0,
         "maneuver": {"type": "arrive"}, "bannerInstructions": []},
      ]
      return self.reply(200, {"code": "Ok", "routes": [{"distance": d1 + d2, "duration": (d1 + d2) / 11,
                                                         "legs": [{"steps": steps}]}]})
    if "maxspeed" in q.get("annotations", "") and q.get("overview") != "full":  # as Mapbox answers
      return self.reply(422, {"message": "Overview option must be full for maxspeed"})
    if url.path.startswith("/matching/v5"):
      # the eastward road has a 50 km/h limit in Mapbox's data; the southward one has none known
      last = coords[-1]
      entry = {"speed": 50, "unit": "km/h"} if abs(last[1] - START[1]) < 1e-4 else {"unknown": True}
      return self.reply(200, {"code": "Ok", "matchings": [{"legs": [{"annotation": {"maxspeed": [entry]}}]}]})
    self.reply(404, {"message": "Not Found"})


mapbox_server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMapbox)
threading.Thread(target=mapbox_server.serve_forever, daemon=True).start()
MAPBOX = f"http://127.0.0.1:{mapbox_server.server_address[1]}"

# the real modules, pointed at the fake Mapbox
from openpilot.sunnypilot.navd import mapbox as mapbox_module  # noqa: E402
mapbox_module.MAPBOX_HOST = MAPBOX
from openpilot.sunnypilot.navd import local_server as ls  # noqa: E402
from openpilot.sunnypilot.navd import navd as navd_module  # noqa: E402
from openpilot.sunnypilot.navd import mapbox_speed as ms  # noqa: E402
from openpilot.sunnypilot.navd.status import read_status  # noqa: E402
navd_module.MAPBOX_HOST = MAPBOX
ms.MAPBOX_HOST = MAPBOX
ls.TOKEN_CHECK_URL = MAPBOX + "/tokens/v2"


# ---------------------------------------------------------------- destination page (real server, real HTTP)

ls.Handler.params = FakeParams()
ls.Handler.guard = ls.Guard("135790")
ls.Handler.key_guard = ls.Guard("x" * 16)
ls.Handler.store = ls.Store(EXTRA / "NavLocal.json")
ls.Handler.pin_file = EXTRA / "NavLocalPin"
page = ThreadingHTTPServer(("127.0.0.1", 0), ls.Handler)
threading.Thread(target=page.serve_forever, daemon=True).start()
PAGE = page.server_address[1]


def post(path, body, cookie=""):
  import http.client
  c = http.client.HTTPConnection("127.0.0.1", PAGE, timeout=15)
  c.request("POST", path, json.dumps(body), {"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})})
  r = c.getresponse()
  return r.status, json.loads(r.read()), (r.getheader("Set-Cookie") or "").split(";")[0]


# ---------------------------------------------------------------- GPS of a drive

class SM:
  def __init__(self, services):
    self.data = {s: SimpleNamespace(hasFix=False, latitude=0., longitude=0., bearingDeg=0., speed=0.) for s in services}
    self.valid = dict.fromkeys(services, False)
    self.recv_time = dict.fromkeys(services, -1e9)
    self.logMonoTime = dict.fromkeys(services, 0)
    self.frame = 0

  def update(self, timeout=0):
    self.frame += 1

  def __getitem__(self, s):
    return self.data[s]

  def fix(self, service, lon, lat, speed, bearing):
    now = time.monotonic()
    self.data[service] = SimpleNamespace(hasFix=True, latitude=lat, longitude=lon, bearingDeg=bearing, speed=speed)
    self.valid[service], self.recv_time[service], self.logMonoTime[service] = True, now, int(now * 1e9)


def instructions():
  return [m.navInstruction for s, m in sent if s == "navInstruction" and m.valid]


def nav_status():
  return read_status()


print("\n1. Mapbox token on the destination page")
_, _, cookie = post("/api/status", {"pin": "135790"})
code, j, _ = post("/api/token", {"token": "pk.eyJ1Ijoid3JvbmcifQ.wrongTOKEN"}, cookie)
check("a token Mapbox refuses is not saved", code == 400 and not (EXTRA / "MapboxToken").exists(), j.get("error", ""))
code, j, _ = post("/api/token", {"token": GOOD_TOKEN}, cookie)
check("a valid token is checked and saved", code == 200 and (EXTRA / "MapboxToken").read_text() == GOOD_TOKEN, j.get("message", ""))
code, j, _ = post("/api/token", {"token": ""}, cookie)
check("an empty Save tests it and keeps it", code == 200 and (EXTRA / "MapboxToken").exists(), j.get("message", ""))
_, _, cookie2 = post("/api/status", {"pin": "135790"})  # "another browser"
_, j, _ = post("/api/places", {}, cookie2)
check("another browser sees the saved token's last 4 characters", "1234" in j["status"], j["status"])

print("\n2. Destination from the page, then navd (no GPS yet)")
code, j, _ = post("/api/destination", {"text": f"{DEST[1]}, {DEST[0]}"}, cookie)
check("destination accepted", code == 200 and FakeParams.store.get("NavDestination") == {"latitude": DEST[1], "longitude": DEST[0]})
sm = SM(navd_module.GPS_SERVICES)
engine = navd_module.RouteEngineSP(sm, PM(), FakeParams())
engine.update()
state, text = nav_status()
check("no fix yet: the screen says so", state == "no_gps", text)
check("no request to Mapbox without a position", not any(c[0] == "directions" for c in mapbox_calls))

print("\n3. Parked fix from the u-blox (gpsLocationExternal): route before driving")
sm.fix("gpsLocationExternal", *START, speed=0.0, bearing=37.0)
engine.update()
directions = [q for kind, q in mapbox_calls if kind == "directions"]
state, text = nav_status()
check("route asked of Mapbox (not comma) with the saved token", bool(directions) and directions[-1]["access_token"] == GOOD_TOKEN)
check("language zh-CHT sent as zh-Hant", directions[-1].get("language") == "zh-Hant")
check("parked: no bearing constraint", "bearings" not in directions[-1])
check("route ready on the screen, with its length", state == "routing" and "4.4 km" in text, text)
first = instructions()[-1] if instructions() else None
check("navInstruction published: turn ahead, distances positive",
      first is not None and "Turn right" in first.maneuverPrimaryText and 2600 < first.maneuverDistance < 2800
      and 4300 < first.distanceRemaining < 4500,
      f"'{first.maneuverPrimaryText}' in {first.maneuverDistance:.0f} m, {first.distanceRemaining / 1000:.2f} km left" if first else "")
_, j, _ = post("/api/status", {}, cookie)
check("the destination page shows navd's state", "Route ready" in j["status"], j["status"])

print("\n4. Driving the route with the fused GPS (gpsLocationSP)")
to_turn, remaining = [], []
for lon in [START[0] + (TURN[0] - START[0]) * f for f in (0.3, 0.6, 0.95)]:
  sm.fix("gpsLocationSP", lon, START[1], speed=13.0, bearing=90.0)
  engine.update()
  i = instructions()[-1]
  to_turn.append(i.maneuverDistance)
  remaining.append(i.distanceRemaining)
  print(f"    at {lon:.4f}: '{i.maneuverPrimaryText}' in {i.maneuverDistance:.0f} m, {i.distanceRemaining / 1000:.2f} km left")
check("distance to the turn and remaining distance count down", to_turn == sorted(to_turn, reverse=True) and
      remaining == sorted(remaining, reverse=True) and min(to_turn) > 0, f"{[round(d) for d in to_turn]} m")
for k in range(1, 9):  # south after the turn, a fix every ~100 m as at 1 Hz in town
  sm.fix("gpsLocationSP", TURN[0], TURN[1] - 0.0009 * k, speed=12.0, bearing=180.0)
  engine.update()
i = instructions()[-1]
check("after the turn: the next maneuver, about 850 m ahead", "Arrive" in i.maneuverPrimaryText and 750 < i.maneuverDistance < 950,
      f"'{i.maneuverPrimaryText}' in {i.maneuverDistance:.0f} m")
check("no reroute while on the route", len([1 for kind, _ in mapbox_calls if kind == "directions"]) == 1)

print("\n5. Failures are visible")
mapbox_module_token = EXTRA / "MapboxToken"
mapbox_module_token.write_text("pk.eyJ1IjoiYmFkIn0.revokedTOKEN")
sent.clear()
FakeParams.store["NavDestination"] = {"latitude": 25.0400, "longitude": 121.5300}
engine.recompute_hold = 0
engine.update()
state, text = nav_status()
check("a token Mapbox refuses: the reason is shown, without the token", state == "error" and "401" in text and "pk." not in text, text)
mapbox_module_token.unlink()
engine.recompute_hold = 0
engine.nav_destination = None
engine.update()
state, text = nav_status()
check("no token: told to save one", state == "no_token", text)
mapbox_module_token.write_text(GOOD_TOKEN)
FakeParams.store["LanguageSetting"] = "main_xx"
engine.recompute_hold = 0
engine.nav_destination = None
engine.update()
langs = [q.get("language") for kind, q in mapbox_calls if kind == "directions"][-2:]
check("a language Mapbox refuses: retried in English", langs == ["xx", None] and nav_status()[0] == "routing", f"{langs}")
FakeParams.store["LanguageSetting"] = "main_zh-CHT"

print("\n6. Mapbox speed limit of the road (mapbox_speed)")
speed_engine = ms.MapboxSpeed()
now = 1000.0
for k in range(12):
  lon = START[0] + 0.0004 * k
  speed_engine.add_fix(lon, START[1], 1.79e9 + 3 * k)
  if speed_engine.due(now + 3 * k, 13.0):
    speed_engine.query(now + 3 * k)
limit_east, valid_east, _ = speed_engine.current(now + 36)
check("eastward road: Mapbox's 50 km/h", valid_east and abs(limit_east / KPH - 50) < 0.1,
      f"{limit_east / KPH:.0f} km/h after {speed_engine.requests} requests ({speed_engine.status})")
for k in range(12):
  speed_engine.add_fix(TURN[0], TURN[1] - 0.0004 * (k + 1), 1.79e9 + 40 + 3 * k)
  if speed_engine.due(now + 40 + 3 * k, 13.0):
    speed_engine.query(now + 40 + 3 * k)
limit_south, valid_south, _ = speed_engine.current(now + 80)
check("southward road: Mapbox has none, so no limit", not valid_south and limit_south == 0, speed_engine.status)
check("requests stay sparse", speed_engine.requests <= 6, f"{speed_engine.requests} requests for ~1 km")

print("\n7. Speed-limit resolver: OSM first, Mapbox as the fallback")
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver  # noqa: E402


class ResolverSM:
  def __init__(self, osm_kph, mapbox_kph=None, mapbox_age=1.0, gps_stamp=0.0):
    now = time.monotonic()
    self.data = {
      "carStateSP": SimpleNamespace(speedLimit=0.0),
      "liveMapDataSP": SimpleNamespace(speedLimit=osm_kph * KPH, speedLimitValid=osm_kph > 0, speedLimitAhead=0.0,
                                       speedLimitAheadValid=False, speedLimitAheadDistance=0.0),
      "gpsLocation": SimpleNamespace(unixTimestampMillis=gps_stamp * 1e3),
    }
    self.recv_time = {"liveMapDataSP": now - 0.5}
    self.seen, self.alive, self.valid = {}, {}, {}
    if mapbox_kph is not None:
      self.data["mapboxSpeedLimitSP"] = SimpleNamespace(speedLimit=mapbox_kph * KPH, valid=True)
      self.recv_time["mapboxSpeedLimitSP"] = now - mapbox_age

  def __getitem__(self, k):
    return self.data[k]


def resolve(sm_):
  r = SpeedLimitResolver()
  r.update(15.0, sm_)
  return round(r.speed_limit / KPH), r.map_source


def old_upstream_age(gps_stamp):
  return time.monotonic() - gps_stamp  # the formula before ef83b4e


check("OSM 60, the watched GPS service silent (old code dropped it: age "
      f"{old_upstream_age(0.0):.0f} s > 10 s)", resolve(ResolverSM(60, gps_stamp=0.0)) == (60, "osm"),
      f"now: {resolve(ResolverSM(60, gps_stamp=0.0))}")
check("OSM 60 with a wall-clock GPS timestamp", resolve(ResolverSM(60, gps_stamp=time.time())) == (60, "osm"))
check("OSM 60 and Mapbox 50: OSM wins", resolve(ResolverSM(60, 50)) == (60, "osm"))
check("OSM none, Mapbox 50: Mapbox", resolve(ResolverSM(0, 50)) == (50, "mapbox"))
check("OSM none, Mapbox stale (30 s): no limit", resolve(ResolverSM(0, 50, mapbox_age=30)) == (0, ""))
check("neither: no limit", resolve(ResolverSM(0)) == (0, ""))

print("\n8. Screen text (navigation panel)")
FakeParams.store.pop("NavDestination", None)
engine.update()
print("    no destination  ->", nav_status()[1])
(EXTRA / "NavStatus.json").write_text(json.dumps({"state": "routing", "detail": "x", "time": time.time() - 60}))
check("navd stopped: the screen says so", nav_status()[0] == "not_running", nav_status()[1])

failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
mapbox_server.shutdown()
page.shutdown()
sys.exit(1 if failed else 0)
