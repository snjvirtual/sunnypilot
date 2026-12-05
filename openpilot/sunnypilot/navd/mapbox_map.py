#!/usr/bin/env python3
# ruff: noqa: ISC002
"""
snjvirtual/sp: the navigation map image, from the Mapbox Static Images API with the user's Mapbox token.

comma's tile API (what upstream mapsd uses) isn't reachable on this device, so this draws the route (navRoute from navd),
the car and the destination on a Mapbox static map and publishes it on the same VisionIPC stream Mr-One's phone app used
("phone_navi", VISION_STREAM_MAP, 384x512 RGB), which the UI's navigation panel already shows (onroad and on the home
screen). Parked: the whole route fits the image. Moving: centred on the car, heading up.

Requests are rate-limited (at most one every MIN_INTERVAL_S, refreshed on route change, every MOVING_REFRESH_S while
moving or when the car moved > MOVED_M), and counted: at the month's limit (mapbox_usage.py) no picture is asked for until the next month.
"""
import math
import re
import time
import urllib.parse

from openpilot.sunnypilot.navd import mapbox_usage
from openpilot.sunnypilot.navd.mapbox import MAPBOX_HOST, get_mapbox_token

STYLE = "mapbox/navigation-night-v1"
STYLE_FILE = "/data/params_extra/MapboxStyle"  # optional: "<user>/<style id>", e.g. your own Mapbox Studio style with English labels
STYLE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}/[A-Za-z0-9_-]{1,64}$")
WIDTH, HEIGHT = 384, 512
MIN_INTERVAL_S = 4.0
MOVING_REFRESH_S = 6.0
PARKED_REFRESH_S = 60.0
MOVED_M = 80.0
MOVING_SPEED = 3.0  # m/s
MAX_PATH_POINTS = 120
ZOOM_MOVING = 15


def style_override(path: str = STYLE_FILE) -> str | None:
  """The file's "<user>/<style id>" if there is a valid one, else None."""
  try:
    with open(path, encoding="utf-8") as f:
      style = f.read().strip()
  except OSError:
    return None
  return style if STYLE_RE.match(style) else None


def map_style(path: str = STYLE_FILE) -> str:
  """The map style: the file's "<user>/<style id>" if it is valid, else the default. The Static Images API has no language option, so
  English labels need a style whose labels use the English name (made in Mapbox Studio); this is how it is chosen."""
  return style_override(path) or STYLE


def encode_polyline(points: list[tuple[float, float]]) -> str:
  """Google polyline (precision 5) of (lat, lon) points."""
  out, prev_lat, prev_lon = [], 0, 0
  for lat, lon in points:
    ilat, ilon = round(lat * 1e5), round(lon * 1e5)
    for delta in (ilat - prev_lat, ilon - prev_lon):
      value = ~(delta << 1) if delta < 0 else delta << 1
      while value >= 0x20:
        out.append(chr((0x20 | (value & 0x1f)) + 63))
        value >>= 5
      out.append(chr(value + 63))
    prev_lat, prev_lon = ilat, ilon
  return "".join(out)


def thin(points: list[tuple[float, float]], limit: int = MAX_PATH_POINTS) -> list[tuple[float, float]]:
  if len(points) <= limit:
    return points
  step = (len(points) - 1) / (limit - 1)
  return [points[round(i * step)] for i in range(limit)]


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
  lat = math.radians((a[0] + b[0]) / 2)
  dy = (a[0] - b[0]) * 111_320
  dx = (a[1] - b[1]) * 111_320 * math.cos(lat)
  return math.hypot(dx, dy)


def static_map_url(token: str, route: list[tuple[float, float]], car: tuple[float, float] | None, bearing: float,
                   destination: tuple[float, float] | None, moving: bool) -> str | None:
  """The Static Images API URL, or None when there is nothing to show."""
  overlays = []
  if len(route) >= 2:
    overlays.append("path-6+1677ff-0.9(" + urllib.parse.quote(encode_polyline(thin(route)), safe="") + ")")
  if destination is not None:
    overlays.append(f"pin-s+ff3b30({destination[1]:.6f},{destination[0]:.6f})")
  if car is not None:
    overlays.append(f"pin-s-car+34c759({car[1]:.6f},{car[0]:.6f})")
  if not overlays:
    return None
  if moving and car is not None:
    view = f"{car[1]:.6f},{car[0]:.6f},{ZOOM_MOVING},{bearing % 360:.0f},0"
    padding = ""
  else:
    view = "auto"
    padding = "&padding=40"
  return (f"{MAPBOX_HOST}/styles/v1/{map_style()}/static/{','.join(overlays)}/{view}/{WIDTH}x{HEIGHT}"
          f"?access_token={urllib.parse.quote(token, safe='')}{padding}")


def main():
  import requests

  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.navigation.helpers import latest_gps_source
  from openpilot.sunnypilot.navd.map_stream import MapStreamPublisher  # the RGB map stream ("phone_navi") the panel shows

  params = Params()
  publisher = MapStreamPublisher()
  usage = mapbox_usage.shared()  # counts every picture asked for; none at the month's limit
  sm = messaging.SubMaster(['navRoute', 'gpsLocationSP', 'gpsLocation', 'gpsLocationExternal'])
  car = None
  bearing, speed = 0.0, 0.0
  last_request, last_key, last_car, failures = 0.0, None, None, 0

  while True:
    sm.update(1000)
    source = latest_gps_source(sm)
    if source is not None:
      gps = sm[source]
      car, bearing, speed = (gps.latitude, gps.longitude), gps.bearingDeg, gps.speed
    token = get_mapbox_token(params)
    if not token:
      continue
    destination_param = params.get("NavDestination")
    destination = None
    if isinstance(destination_param, dict) and "latitude" in destination_param:
      destination = (float(destination_param["latitude"]), float(destination_param["longitude"]))
    route = [(c.latitude, c.longitude) for c in sm['navRoute'].coordinates] if sm.seen['navRoute'] else []
    if destination is None:
      route = []
    moving = speed > MOVING_SPEED
    key = (len(route), route[0] if route else None, route[-1] if route else None, destination)
    now = time.monotonic()
    since = now - last_request
    moved = car is not None and last_car is not None and distance_m(car, last_car) > MOVED_M
    due = key != last_key or moved or since > (MOVING_REFRESH_S if moving else PARKED_REFRESH_S)
    if not due or since < MIN_INTERVAL_S * (1 + min(failures, 10)):
      continue
    url = static_map_url(token, route, car, bearing, destination, moving)
    if url is None:
      continue
    last_request, last_key, last_car = now, key, car
    if not usage.reserve("static_images"):
      continue  # the month's limit: the panel keeps its last picture until the next month (said once in the log)
    try:
      response = requests.get(url, timeout=10)
      if response.status_code == 200 and response.content:
        publisher.submit(response.content)
        failures = 0
      else:
        failures += 1
        cloudlog.warning(f"mapbox_map: HTTP {response.status_code}")
    except requests.RequestException as e:
      failures += 1
      cloudlog.warning(f"mapbox_map: {type(e).__name__}")  # no URL: it holds the token


if __name__ == "__main__":
  main()
