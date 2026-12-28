"""
snjvirtual C3XL: what the planner and speedcamd take from navRouteSP (navd's route matcher), only while it is fresh and the car is on
the route; otherwise None, and they do what they did before (mapd's current road, the OSM / Mapbox limit, straight-line cameras).
No openpilot imports: unit-testable with a SubMaster stand-in.
"""
import time

ROUTE_SERVICE = "navRouteSP"
MAX_AGE = 3.0  # s: navd sends it every second


def route_message(sm, now: float | None = None):
  """navRouteSP while a route is followed, the car is on it and the message is fresh, else None."""
  now = time.monotonic() if now is None else now
  if ROUTE_SERVICE not in getattr(sm, "data", {}):
    return None
  recv = getattr(sm, "recv_time", {}).get(ROUTE_SERVICE, 0.0)
  if recv <= 0 or not 0 <= now - recv <= MAX_AGE:
    return None
  msg = sm[ROUTE_SERVICE]
  if not (msg.active and msg.onRoute):
    return None
  return msg


def _age(sm, now: float) -> float:
  return max(0.0, now - getattr(sm, "recv_time", {}).get(ROUTE_SERVICE, now))


def route_curve_targets(sm, v_ego: float, now: float | None = None) -> tuple[int, float, list[tuple[float, float, float]]] | None:
  """(route id, the car's progress now, [(where along the route, metres ahead now, speed m/s)]) of the curves and exit ramps ahead,
  moved on by the distance driven since the message; None off the route."""
  now = time.monotonic() if now is None else now
  msg = route_message(sm, now)
  if msg is None:
    return None
  moved = max(0.0, v_ego) * _age(sm, now)
  progress = float(msg.progress) + moved
  targets = [(float(msg.progress) + float(d), float(d) - moved, float(v)) for d, v in zip(msg.curveDistances, msg.curveSpeeds, strict=False)]
  return int(msg.routeId), progress, targets


def route_speed_limit(sm, v_ego: float, now: float | None = None) -> tuple[float, float, float] | None:
  """(the route's limit here, the next different one, metres to it now), m/s; None off the route or when the route doesn't know
  the limit here."""
  now = time.monotonic() if now is None else now
  msg = route_message(sm, now)
  if msg is None or msg.speedLimit <= 0:
    return None
  ahead_distance = max(0.0, float(msg.speedLimitAheadDistance) - max(0.0, v_ego) * _age(sm, now))
  return float(msg.speedLimit), float(msg.speedLimitAhead), ahead_distance
