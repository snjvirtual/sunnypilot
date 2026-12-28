"""
snjvirtual/sunnypilot: the resolver's map source = the OSM limit (mapd -> liveMapDataSP), else the Mapbox limit of the
road (mapbox_speed -> mapboxSpeedLimitSP). OSM always wins when it has a limit. No openpilot imports: unit-testable.
"""
import time

MAPBOX_SERVICE = "mapboxSpeedLimitSP"
MAP_SERVICE = "liveMapDataSP"
MAX_AGE = 10.0  # s, as LIMIT_MAX_MAP_DATA_AGE
DAY = 86400.0


def _recv_age(sm, service: str, now: float) -> float:
  recv = getattr(sm, "recv_time", None)
  if not isinstance(recv, dict) or service not in recv:
    return 0.0  # a SubMaster mock without receive times: treated as fresh
  return now - recv[service] if recv[service] > 0 else float("inf")


def map_data_age(sm, gps_service: str, now: float | None = None) -> float:
  """How old the map data is. Upstream compared the GPS fix's unixTimestampMillis with time.monotonic(): right only
  when that timestamp is on the monotonic clock (its tests); on the device it is wall time, so the age came out
  negative with a working receiver and huge with none (the OSM limit then never reached the resolver). With a wall
  time stamp, the age is how long ago liveMapDataSP arrived instead."""
  now = time.monotonic() if now is None else now
  stamp = sm[gps_service].unixTimestampMillis * 1e-3
  if stamp > 0 and abs(now - stamp) < DAY:  # 0: that GPS service never sent a fix (another receiver is in use)
    return now - stamp
  return _recv_age(sm, MAP_SERVICE, now)


def mapbox_speed_limit(sm, now: float | None = None) -> float:
  """The Mapbox limit (m/s) when mapbox_speed has a fresh, valid one, else 0."""
  now = time.monotonic() if now is None else now
  if MAPBOX_SERVICE not in getattr(sm, "data", {}):
    return 0.0
  msg = sm[MAPBOX_SERVICE]
  if not msg.valid or msg.speedLimit <= 0 or _recv_age(sm, MAPBOX_SERVICE, now) > MAX_AGE:
    return 0.0
  return float(msg.speedLimit)


def osm_or_mapbox(osm_limit: float, sm, now: float | None = None) -> tuple[float, str]:
  """(limit m/s, 'osm' | 'mapbox' | '')."""
  if osm_limit > 0:
    return osm_limit, "osm"
  mapbox = mapbox_speed_limit(sm, now)
  return (mapbox, "mapbox") if mapbox > 0 else (0.0, "")
