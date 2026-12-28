#!/usr/bin/env python3
# ruff: noqa: TID251  (stored timestamps and file dates are wall-clock times)
"""
snjvirtual/sunnypilot: the speed limit Mapbox has for the road the car is on, the fallback of the OSM limit.

While driving it keeps the last few hundred metres of GPS track and, every few seconds when the car has moved on, asks
Mapbox Map Matching for it with annotations=maxspeed (the user's token, mapbox.py). The limit of the last matched
segment is published on mapboxSpeedLimitSP; the resolver uses it only when OSM (mapd) has none (map_slot.py).
Requests are capped (MAX_PER_HOUR, and the month's limit in mapbox_usage.py) and back off after errors; nothing is asked without a token
or while parked.
"""
import math
import time

import requests

from openpilot.sunnypilot.navd import mapbox_usage
from openpilot.sunnypilot.navd.mapbox import MAPBOX_HOST, get_mapbox_token

POINT_SPACING_M = 25.0     # a track point every 25 m
TRACK_POINTS = 8           # ~200 m of road: enough for Mapbox to tell the road from its neighbours
QUERY_DISTANCE_M = 150.0   # ask again once the car has gone this far
MIN_QUERY_INTERVAL_S = 6.0
MAX_PER_HOUR = 400         # ~3 per km at 50 km/h; Mapbox's free tier is 100k Map Matching requests a month
HOLD_S = 60.0              # a limit is kept this long after its match
HOLD_DISTANCE_M = 800.0    # ...and while the car is within this distance of where it was matched
MIN_SPEED = 3.0            # m/s
RADIUS_M = 25
KPH = 1 / 3.6
MPH = 0.44704


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
  """Metres between (lon, lat) points (equirectangular: fine at these distances)."""
  x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
  y = math.radians(b[1] - a[1])
  return 6371000.0 * math.hypot(x, y)


def parse_maxspeed(body: dict) -> float | None:
  """The limit (m/s) of the last matched segment; 0.0 when Mapbox says unknown or none; None without a match."""
  matchings = body.get("matchings") or []
  if body.get("code") != "Ok" or not matchings:
    return None
  for leg in reversed(matchings[-1].get("legs") or []):
    speeds = (leg.get("annotation") or {}).get("maxspeed") or []
    for entry in reversed(speeds):
      if not isinstance(entry, dict):
        continue
      if "speed" in entry:
        unit = entry.get("unit", "km/h")
        return float(entry["speed"]) * (MPH if unit == "mph" else KPH)
      return 0.0  # {"unknown": true} or {"none": true}: the last segment has no usable limit
  return 0.0


class MapboxSpeed:
  def __init__(self, token_getter=get_mapbox_token, get=requests.get, usage=None):
    self.token_getter, self.get = token_getter, get
    self.usage = usage  # mapbox_usage.UsageMeter; this process's own when None
    self.track: list[tuple[float, float, float]] = []  # (lon, lat, unix time)
    self.last_query_at = -1e9
    self.last_query_pos: tuple[float, float] | None = None
    self.queries: list[float] = []  # monotonic times of the last hour's requests
    self.requests = 0
    self.backoff_until = 0.0
    self.limit, self.limit_at, self.limit_pos = 0.0, -1e9, None
    self.status = "starting"

  def add_fix(self, lon: float, lat: float, unix_time: float) -> None:
    if not self.track or distance_m(self.track[-1][:2], (lon, lat)) >= POINT_SPACING_M:
      self.track.append((lon, lat, unix_time))
      del self.track[:-TRACK_POINTS]

  def due(self, now: float, speed: float) -> bool:
    if speed < MIN_SPEED:
      self.status = "not_moving"
      return False
    if len(self.track) < 3 or now < self.backoff_until or now - self.last_query_at < MIN_QUERY_INTERVAL_S:
      return False
    self.queries = [t for t in self.queries if now - t < 3600]
    if len(self.queries) >= MAX_PER_HOUR:
      self.status = "rate_limited"
      return False
    here = self.track[-1][:2]
    return self.last_query_pos is None or distance_m(self.last_query_pos, here) >= QUERY_DISTANCE_M

  def query(self, now: float) -> None:
    token = self.token_getter()
    if not token:
      self.status, self.backoff_until = "no_token", now + 30
      return
    if not (self.usage or mapbox_usage.shared()).reserve("map_matching"):
      self.status, self.backoff_until = "limit", now + 300  # the month's limit: other sources give the speed limit until the next month
      return
    self.last_query_at, self.last_query_pos = now, self.track[-1][:2]
    self.queries.append(now)
    self.requests += 1
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat, _ in self.track)
    params = {
      "access_token": token, "annotations": "maxspeed", "overview": "full", "tidy": "true",  # Mapbox: maxspeed needs overview=full
      "radiuses": ";".join([str(RADIUS_M)] * len(self.track)),
      "timestamps": ";".join(str(int(t)) for _, _, t in self.track),
    }
    try:
      resp = self.get(f"{MAPBOX_HOST}/matching/v5/mapbox/driving/{coords}", params=params, timeout=8)
    except requests.RequestException as e:
      self.status, self.backoff_until = f"error: no connection ({type(e).__name__})", now + 30
      return
    try:
      body = resp.json()
    except ValueError:
      body = {}
    if resp.status_code != 200:
      message = body.get("message") or body.get("code") or str(resp.status_code)
      # a refused token or quota: wait long; anything else: a short pause
      self.backoff_until = now + (600 if resp.status_code in (401, 403, 429) else 30)
      self.status = f"error: {resp.status_code} {message}"
      return
    limit = parse_maxspeed(body)
    if limit is None:
      self.status = "no_match"
      return
    self.limit, self.limit_at, self.limit_pos, self.status = limit, now, self.track[-1][:2], "ok"

  def current(self, now: float) -> tuple[float, bool, float]:
    """(limit m/s, valid, age s)."""
    age = now - self.limit_at
    near = self.limit_pos is not None and self.track and distance_m(self.limit_pos, self.track[-1][:2]) <= HOLD_DISTANCE_M
    valid = age <= HOLD_S and bool(near) and self.limit > 0
    return (self.limit if valid else 0.0), valid, age


def main():
  import openpilot.cereal.messaging as messaging
  from openpilot.common.realtime import Ratekeeper
  from openpilot.common.swaglog import cloudlog

  services = ['gpsLocationSP', 'gpsLocationExternal', 'gpsLocation']
  sm = messaging.SubMaster(services)
  pm = messaging.PubMaster(['mapboxSpeedLimitSP'])
  engine = MapboxSpeed()
  rk = Ratekeeper(1.0)
  last_status = None
  while True:
    sm.update(0)
    now = time.monotonic()
    speed = 0.0
    fresh = [s for s in services if sm.valid[s] and sm[s].hasFix and 0 <= now - sm.recv_time[s] < 2]
    if fresh:
      gps = sm[max(fresh, key=lambda s: sm.logMonoTime[s])]
      engine.add_fix(gps.longitude, gps.latitude, time.time())
      speed = gps.speed
      if engine.due(now, speed):
        engine.query(now)
    limit, valid, age = engine.current(now)
    msg = messaging.new_message('mapboxSpeedLimitSP', valid=True)
    out = msg.mapboxSpeedLimitSP
    out.speedLimit, out.valid, out.ageSeconds = limit, valid, min(age, 1e6)
    out.status, out.requests = engine.status, engine.requests
    pm.send('mapboxSpeedLimitSP', msg)
    if engine.status != last_status:
      cloudlog.info(f"mapbox_speed: {engine.status}")
      last_status = engine.status
    rk.keep_time()


if __name__ == "__main__":
  main()
