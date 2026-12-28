#!/usr/bin/env python3
"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

comma's navd (openpilot/selfdrive/navigation/navd.py, kept as in upstream) plus the waypoints of the NavDestination
param (see waypoints.py). Without waypoints it behaves exactly like upstream: the methods hand over to RouteEngine.

With waypoints:
- the Mapbox request goes ego -> waypoints -> destination, stops as waypoints and via points as silent via points
- the steps of every leg are followed in order, without the "arrive" step that ends each intermediate leg
- a waypoint closer than PASSED_DISTANCE is passed: it and those before it are dropped, also from the param,
  so neither a reroute nor a restarted navd leads back to it

snjvirtual/sunnypilot: routes come only from Mapbox with the user's token (mapbox.py): this device has no comma or
sunnylink account, so their /v1/nav proxy is never used. The position is the freshest fix of gpsLocationSP (fused,
onroad), gpsLocationExternal (u-blox) or gpsLocation (Qualcomm), so it routes while parked too. What it is doing is
written to NavStatus.json (status.py) for the screen and the destination page, instead of a silent "Waiting for route".

snjvirtual C3XL: the car is followed along the route by route_matcher.py (the wheel speed and the gyro between fixes, each fix only
nudging it): the current step and the distance to the maneuver come from that, so GPS drift beside the road, a tunnel or a poor fix
neither skips a step nor re-routes; a re-route needs the car to have really left the route (on a motorway: only at a junction).
What it knows is published as navRouteSP for the map cruise control, the speed limit, speedcamd and the turn desire.
"""
import json
import os
import time
from pathlib import Path

import numpy as np
import requests

import openpilot.cereal.messaging as messaging
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.navigation.navd import RECOMPUTE_HOLD, REROUTE_COUNTER_MIN, REROUTE_DISTANCE, RouteEngine
from openpilot.selfdrive.navigation.route import along_path, local_meters
from openpilot.sunnypilot.navd import mapbox_usage
from openpilot.sunnypilot.navd.mapbox import MAPBOX_HOST, get_mapbox_token
from openpilot.sunnypilot.navd.route_matcher import (NONE_DISTANCE, GpsFix, RouteMatcher, RouteModel, bearing_rate_estimate,
                                                     leg_steps)
from openpilot.sunnypilot.navd.status import write_status
from openpilot.sunnypilot.navd.waypoints import DESTINATION_PARAM, param_with_waypoints, waypoints_from_param

EXIT_REPORT_AHEAD = 4200.0  # m: how far ahead navRouteSP reports the next exit (the Turn Signal Assist signals up to 3 km ahead; it was 600 m)
REROUTE_ACCURACY_FACTOR = 2.0  # off-route only when the car is further than this many GPS accuracies from the route
REROUTE_MAX_DISTANCE = 150.0   # ... but never wait for more than this
PASSED_DISTANCE = 50  # meters; at 130 km/h and 1 Hz the ego is sampled every 36 m
GPS_SERVICES = ('gpsLocationSP', 'gpsLocationExternal', 'gpsLocation')
GPS_MAX_AGE = 2.0  # s
# snjvirtual C3XL: the route is kept in memory until the destination is reached or cancelled, and in RAM (/dev/shm, gone at a reboot) so
# a restarted navd picks it up again without asking Mapbox. Without internet the kept route guides on; off it, nothing is shown.
ROUTE_CACHE = "/dev/shm/c3xl_nav_route.json"
BOOT_MARKER = "/dev/shm/c3xl_nav_boot"  # absent at the first navd start of a boot: the destination of the last boot is forgotten
GPS_PAUSE_S = 5.0  # no GPS fix for this long: guidance pauses (Turn Signal Assist and the route's limits and curves with it) ...
TUNNEL_CARRY_S = 120.0  # ... except inside a tunnel the route knows about, carried on by the wheel speed for up to this long
OFFLINE_RETRY_S = (10, 30, 60)  # off the route without internet: seconds between route requests (each one counts toward the month)
REQUEST_TIMEOUT = (3.05, 10)  # connect, read: no internet must not freeze navd (and the guidance) for long
MIN_BEARING_SPEED = 2.0  # m/s: parked, the GPS bearing is noise and a bearing constraint can make Mapbox find no road
# openpilot LanguageSetting (main_<code>) -> Mapbox Directions language; others are sent as they are, and a request
# Mapbox refuses for its language is repeated without one (English instructions)
MAPBOX_LANGUAGES = {"zh-CHT": "zh-Hant", "zh-CHS": "zh-Hans", "pt-BR": "pt-BR", "en": "en"}


def mapbox_language(setting) -> str | None:
  if not setting:
    return "en"  # no UI language set: ask for English names (Mapbox otherwise answers Taiwan's roads and exits in Chinese)
  code = str(setting).replace('main_', '')
  return MAPBOX_LANGUAGES.get(code, code.split('-')[0] or None)


def latest_gps(sm, now: float | None = None):
  """(service, message) of the freshest fix among GPS_SERVICES, or (None, None)."""
  now = time.monotonic() if now is None else now
  best = None
  for service in GPS_SERVICES:
    if service not in sm.data or not sm.valid[service]:
      continue
    if not sm[service].hasFix or not 0 <= now - sm.recv_time[service] < GPS_MAX_AGE:
      continue
    if best is None or sm.logMonoTime[service] > sm.logMonoTime[best]:
      best = service
  return (best, sm[best]) if best else (None, None)


GPS_NAMES = {'gpsLocationSP': 'fused GPS', 'gpsLocationExternal': 'u-blox', 'gpsLocation': 'Qualcomm GPS'}


def gps_wait_detail(sm, now: float | None = None) -> str:
  """Why there is no fix: no receiver sending at all (its daemon not running, or no GPS hardware), or which receiver
  is talking and how many satellites it sees."""
  now = time.monotonic() if now is None else now
  talking = [s for s in GPS_SERVICES if s in sm.data and 0 <= now - sm.recv_time[s] < 5]
  if not talking:
    return "no GPS receiver is sending data"
  parts = []
  for s in talking:
    count = getattr(sm[s], 'satelliteCount', 0)
    parts.append(f"{GPS_NAMES.get(s, s)} sees {count} satellite{'s' if count != 1 else ''}" if count else
                 f"{GPS_NAMES.get(s, s)} has no fix yet")
  return ", ".join(parts) + " (needs open sky; a cold start can take minutes)"


def mapbox_error(resp) -> str:
  """'<status> <Mapbox message>' without the request URL (it holds the token)."""
  try:
    body = resp.json()
    message = body.get("message") or body.get("code") or ""
  except ValueError:
    message = ""
  return f"{resp.status_code} {message}".strip()


# snjvirtual C3XL: Mapbox lane directions -> navInstruction.lanes (log.capnp NavInstruction.Direction)
LANE_DIRECTIONS = {"straight": "straight", "left": "left", "sharp left": "left", "right": "right", "sharp right": "right",
                   "slight left": "slightLeft", "slight right": "slightRight"}


def banner_lanes(banners, distance_to_maneuver: float) -> list[dict]:
  """The lanes of the banner shown now (its "sub" lane components): directions, and whether the route uses the lane."""
  if not banners:
    return []
  banner = next((b for b in reversed(banners) if distance_to_maneuver < b.get('distanceAlongGeometry', 0)), banners[0])
  lanes = []
  for component in ((banner.get('sub') or {}).get('components') or []):
    if component.get('type') != 'lane':
      continue
    directions = [LANE_DIRECTIONS[d] for d in component.get('directions') or [] if d in LANE_DIRECTIONS]
    active = bool(component.get('active'))
    active_direction = LANE_DIRECTIONS.get(component.get('active_direction') or '', directions[0] if directions else 'none')
    lanes.append({'directions': directions or ['none'], 'active': active, 'activeDirection': active_direction if active else 'none'})
  return lanes


CAR_SERVICES = ('carState', 'deviceMotion')  # snjvirtual C3XL: wheel speed and gyro for the route matcher (onroad only)
FRESH_S = 2.0


def set_curve_targets(out, targets) -> None:
  """navRouteSP's curve lists: capnp refuses numpy numbers (the whole message was dropped every second on a route with a light round a
  bend), so they are plain floats."""
  out.curveDistances = [float(d) for d, _ in targets]
  out.curveSpeeds = [float(v) for _, v in targets]


class RouteEngineSP(RouteEngine):
  def __init__(self, sm, pm, params=None):
    os.environ.setdefault("MAPBOX_TOKEN", "")  # upstream then makes no comma Api client and uses Mapbox's host
    super().__init__(sm, pm, params)
    self.api = None
    self.mapbox_host = MAPBOX_HOST
    self.nav_waypoints = ()  # the waypoints of the current route, (longitude, latitude, via)
    self.last_speed = 0.0
    self.last_accuracy = 0.0
    self.status = None
    # snjvirtual C3XL: the route matcher (route_matcher.py) for the current route
    self.route_model: RouteModel | None = None
    self.matcher: RouteMatcher | None = None
    self.match = None
    self.route_id = 0
    self.last_match_t: float | None = None
    self.off_route_logged = False
    self.route_cache = Path(os.environ.get("NAV_ROUTE_CACHE", ROUTE_CACHE))
    self.cache_checked = False  # the cache is only read once, by a navd (re)started with a destination set
    self.offline = False  # the last route request found no internet: the kept route guides on
    self.offline_tries = 0
    self.last_fix_t: float | None = None
    self.paused = False  # guidance paused for want of a GPS fix

  def set_status(self, state: str, detail: str = ""):
    if (state, detail) != self.status or self.sm.frame % 5 == 0:  # rewritten every 5 s: proves navd is alive
      write_status(state, detail)
    self.status = (state, detail)

  def select_mapbox_token(self):
    """Before each route request: the saved token (file-first, see mapbox.py), which can change while navd runs."""
    self.mapbox_token = get_mapbox_token(self.params) or ""
    self.mapbox_host = MAPBOX_HOST

  def update(self):
    self.sm.update(0)
    service, gps = latest_gps(self.sm)
    now = time.monotonic()
    if gps is not None:
      self.last_fix_t = now
      self.last_position, self.last_bearing = (gps.longitude, gps.latitude), gps.bearingDeg
      self.last_speed = gps.speed
      self.last_accuracy = float(getattr(gps, "horizontalAccuracy", 0.0) or 0.0)
    try:
      self.update_match(service, gps)
    except Exception:
      cloudlog.exception("navd.route_matcher_failed")
      self.match = None
    route = self.route
    was_paused, self.paused = self.paused, self.guidance_paused(now)
    if self.paused != was_paused:
      cloudlog.warning("navd: guidance " + ("paused: no GPS fix" if self.paused else "resumed"))
    try:
      self.recompute_route(gps_ok=service is not None)
      if not self.paused:
        self.send_instruction()
    except Exception:
      cloudlog.exception("navd.failed_to_compute")
    if self.route is not route or self.sm.frame % 10 == 0:
      self.send_route()
    try:
      if not self.paused:
        self.send_route_sp()
    except Exception:
      cloudlog.exception("navd.route_sp_failed")
    if self.params.get(DESTINATION_PARAM) is None:
      self.set_status("idle")
    elif self.last_position is None:
      self.set_status("no_gps", gps_wait_detail(self.sm))
    elif self.route is not None and self.paused:
      self.set_status("gps_paused", "the route is kept; guidance resumes with the next fix")
    elif self.route is not None and self.offline:
      on_route = self.match is None or self.match.on_route
      self.set_status("offline" if on_route else "offline_off_route", "using the saved route" if on_route else "off the saved route")
    elif self.route is not None and self.status and self.status[0] in ("routing", "requesting"):
      self.set_status("routing", self.status[1])
    elif self.status is not None:
      self.set_status(*self.status)

  def guidance_paused(self, now: float) -> bool:
    """No GPS fix for GPS_PAUSE_S with a route: pause, unless the car is in a tunnel the route marks (for up to TUNNEL_CARRY_S)."""
    if self.route is None or self.last_fix_t is None:
      return False
    lost = now - self.last_fix_t
    if lost < GPS_PAUSE_S:
      return False
    match = getattr(self, 'match', None)
    in_tunnel = match is not None and match.tunnel and match.on_route
    return not (in_tunnel and lost <= TUNNEL_CARRY_S)

  def _fresh(self, service: str, now: float) -> bool:
    return service in self.sm.data and self.sm.valid[service] and 0 <= now - self.sm.recv_time[service] < FRESH_S

  def update_match(self, service, gps, now: float | None = None) -> None:
    """snjvirtual C3XL: move the car along the route: the wheel speed and the gyro (or the steering angle) since the last update,
    then the GPS fix, if there is a usable one."""
    now = time.monotonic() if now is None else now
    dt = 1.0 if self.last_match_t is None else now - self.last_match_t
    self.last_match_t = now
    if self.matcher is None or self.route is None:
      self.match = None
      return
    fix = None
    if gps is not None:
      accuracy = float(getattr(gps, "horizontalAccuracy", 0.0) or 0.0)
      fix = GpsFix(float(gps.latitude), float(gps.longitude), accuracy if accuracy > 0 else 10.0, float(gps.bearingDeg), float(gps.speed),
                   max(0.0, now - self.sm.recv_time[service]))
    v_ego = rate = None
    if self._fresh('carState', now):
      cs = self.sm['carState']
      v_ego = float(cs.vEgo)
      gyro = None
      if self._fresh('deviceMotion', now) and self.sm['deviceMotion'].angularVelocityDevice.valid:
        gyro = float(self.sm['deviceMotion'].angularVelocityDevice.z)
      rate = bearing_rate_estimate(gyro, float(cs.steeringAngleDeg), v_ego)
    was_on = self.match is None or self.match.on_route
    self.match = self.matcher.update(dt, v_ego, rate, fix)
    if was_on and not self.match.on_route:
      where = ", motorway" if self.match.motorway else ""
      cloudlog.warning(f"navd: left the route at {self.match.progress:.0f} m (off by {self.match.lateral:.0f} m{where}): re-routing")

  def reroute_distance(self) -> float:
    """How far from the route the car must be before it counts as off it: upstream's fixed 25 m, or twice the GPS's own accuracy
    when that is worse (the first fix of a drive had 94 m, 32 m a minute later: with 25 m the route was recalculated every 15 s)."""
    return min(REROUTE_MAX_DISTANCE, max(REROUTE_DISTANCE, REROUTE_ACCURACY_FACTOR * self.last_accuracy))

  def should_recompute(self):
    """snjvirtual C3XL: with the route matcher, only when it says the car has left the route. Without it (no update yet):
    upstream's rule (more than the reroute distance from the current step for REROUTE_COUNTER_MIN seconds), with the distance
    scaled to the GPS accuracy."""
    if self.step_idx is None:
      return True
    match = getattr(self, 'match', None)
    if match is not None and getattr(self, 'matcher', None) is not None:
      if self.step_idx == len(self.route) - 1:
        return False  # last segment: assume the destination is reached
      return not match.on_route
    assert self.route is not None and self.route_geometry is not None and self.last_position is not None
    if self.step_idx == len(self.route) - 1:
      return False  # last segment: assume the destination is reached
    if along_path(self.route_geometry[self.step_idx], self.last_position)[1] > self.reroute_distance():
      self.reroute_counter += 1
    else:
      self.reroute_counter = 0
    return self.reroute_counter > REROUTE_COUNTER_MIN

  def recompute_route(self, gps_ok: bool):
    if self.last_position is None:
      return

    destination = self.params.get(DESTINATION_PARAM)
    waypoints = self.drop_passed_waypoints(destination, waypoints_from_param(destination))
    if not waypoints and not self.nav_waypoints:
      super().recompute_route(gps_ok)
      return
    if destination is None:
      super().recompute_route(gps_ok)  # clears the route
      return
    new_destination = (destination['longitude'], destination['latitude'])

    # Same rules as upstream: no recompute while the GPS drifts in tunnels, and at most one every RECOMPUTE_HOLD
    if not gps_ok and self.step_idx is not None:
      return

    self.recompute_hold -= 1
    changed = new_destination != self.nav_destination or waypoints != self.nav_waypoints
    if (self.should_recompute() or changed) and self.recompute_hold <= 0:
      self.recompute_hold = RECOMPUTE_HOLD
      self.calculate_route(new_destination, waypoints)
      if self.offline and not changed:  # no internet: ask less and less often (each request counts toward the month)
        self.recompute_hold = OFFLINE_RETRY_S[min(self.offline_tries, len(OFFLINE_RETRY_S) - 1)]
      self.reroute_counter = 0

  def drop_passed_waypoints(self, destination, waypoints):
    """The waypoints still ahead: up to the last one within PASSED_DISTANCE they are dropped, here and in the param."""
    if not waypoints or self.last_position is None:
      return waypoints

    passed = 0
    for index, (longitude, latitude, _) in enumerate(waypoints):
      if np.linalg.norm(local_meters((longitude, latitude), self.last_position)) < PASSED_DISTANCE:
        passed = index + 1
    if passed == 0:
      return waypoints

    remaining = waypoints[passed:]
    cloudlog.warning(f"Passed {passed} waypoint(s), {len(remaining)} left")
    # the route already goes past them: dropping them must not trigger a new route request
    if self.nav_waypoints == waypoints:
      self.nav_waypoints = remaining
    self.params.put(DESTINATION_PARAM, param_with_waypoints(destination, remaining))
    return remaining

  def calculate_route(self, destination, waypoints=()):
    """Mapbox Directions with the saved token: ego -> waypoints -> destination (no waypoints: ego -> destination)."""
    self.select_mapbox_token()
    assert self.last_position is not None
    same_trip = destination == self.nav_destination and tuple(waypoints) == self.nav_waypoints and self.route is not None
    self.nav_destination = destination
    self.nav_waypoints = tuple(waypoints)
    if not self.cache_checked:
      self.cache_checked = True
      cached = self.load_cached_route(destination, waypoints)
      if cached is not None:
        cloudlog.warning("navd: route taken from the cache (navd restarted)")
        self.use_route(cached, save=False)
        return
    if not self.mapbox_token:
      self.set_status("no_token")
      self.clear_route()
      self.nav_destination = destination  # retried when a token is saved (after RECOMPUTE_HOLD)
      return
    cloudlog.warning(f"Calculating route {self.last_position} -> {len(waypoints)} waypoint(s) -> {destination}")
    self.set_status("requesting")

    coordinates = [self.last_position] + [(longitude, latitude) for longitude, latitude, _ in waypoints] + [destination]
    # Indices of the coordinates that start or end a leg: the ego, every stop and the destination
    leg_indices = [0] + [index + 1 for index, (_, _, via) in enumerate(waypoints) if not via] + [len(coordinates) - 1]
    params = {
      'access_token': self.mapbox_token,
      'geometries': 'geojson',
      'overview': 'full',
      'steps': 'true',
      'banner_instructions': 'true',
      'alternatives': 'false',
      'annotations': 'maxspeed',
      'waypoints': ';'.join(str(index) for index in leg_indices),
    }
    language = mapbox_language(self.params.get('LanguageSetting'))
    if language:
      params['language'] = language
    if self.last_bearing is not None and self.last_speed >= MIN_BEARING_SPEED:
      # one entry per coordinate: the ego's bearing, then no constraint
      params['bearings'] = f"{(self.last_bearing + 360) % 360:.0f},90" + ';' * (len(coordinates) - 1)

    coords_str = ';'.join(f'{lon},{lat}' for lon, lat in coordinates)
    url = self.mapbox_host + '/directions/v5/mapbox/driving-traffic/' + coords_str
    usage = mapbox_usage.shared()
    if not usage.reserve('directions'):  # the month's limit: no route or re-route until the next month (the screen says so)
      self.set_status("limit", usage.reason('directions'))
      self.clear_route()
      self.nav_destination = destination
      return
    try:
      resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
      if resp.status_code == 422 and 'language' in params and usage.reserve('directions'):  # a language Mapbox doesn't offer: English instead
        params.pop('language')
        resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
      if resp.status_code != 200:
        error = mapbox_error(resp)
        cloudlog.event("Mapbox route request failed", error=error)
        self.set_status("error", error)
        self.clear_route()
        self.nav_destination = destination
        return

      r = resp.json()
      if r.get('routes'):
        self.offline, self.offline_tries = False, 0
        self.use_route(r['routes'][0])
      else:
        cloudlog.warning("Got empty route response")
        self.set_status("no_route", str(r.get('code', '')))
        self.clear_route()
        self.nav_destination = destination

    except requests.exceptions.RequestException as e:
      cloudlog.exception("failed to get route")
      if same_trip:  # no internet, same trip: keep guiding with the route kept so far
        self.offline, self.offline_tries = True, self.offline_tries + 1
        self.set_status("offline", "using the saved route")
        return
      self.set_status("error", f"no connection to Mapbox ({type(e).__name__})")
      self.clear_route()
      self.nav_destination = destination

  def use_route(self, route: dict, save: bool = True) -> None:
    """Follow one Mapbox route (from the answer, or from the cache)."""
    self.route = leg_steps(route['legs'])
    self.route_geometry = [np.array(step['geometry']['coordinates'], dtype=np.float64).reshape((-1, 2)) for step in self.route]
    self.step_idx = 0
    self.start_matcher(route['legs'])
    self.set_status("routing", f"{route.get('distance', 0) / 1000:.1f} km, {route.get('duration', 0) / 60:.0f} min")
    if save:
      self.save_route(route)

  def save_route(self, route: dict) -> None:
    try:
      tmp = self.route_cache.with_suffix(".tmp")
      tmp.write_text(json.dumps({"destination": list(self.nav_destination or ()), "waypoints": [list(w) for w in self.nav_waypoints],
                                 "route": route}), encoding="utf-8")
      os.replace(tmp, self.route_cache)
    except (OSError, TypeError, ValueError):
      cloudlog.exception("navd: route not cached")

  def load_cached_route(self, destination, waypoints) -> dict | None:
    try:
      data = json.loads(self.route_cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
      return None
    if not isinstance(data, dict) or not isinstance(data.get("route"), dict):
      return None
    if data.get("destination") != list(destination) or data.get("waypoints") != [list(w) for w in waypoints]:
      return None
    return data["route"]

  def forget_route(self) -> None:
    try:
      self.route_cache.unlink(missing_ok=True)
    except OSError:
      pass

  def start_matcher(self, legs) -> None:
    """snjvirtual C3XL: a new route: a new route model (limits, curves, junctions) and a matcher that knows nothing yet."""
    self.route_id = (getattr(self, 'route_id', 0) + 1) % (1 << 32)
    self.match = None
    try:
      self.route_model = RouteModel.from_legs(legs)
      if len(self.route_model.steps) != len(self.route):
        raise ValueError(f"{len(self.route_model.steps)} steps in the model, {len(self.route)} followed")
      self.matcher = RouteMatcher(self.route_model)
    except Exception:
      cloudlog.exception("navd: no route matcher for this route (upstream's step following)")
      self.route_model = self.matcher = None

  def send_instruction(self):
    """snjvirtual C3XL: with the route matcher, the step and the distance to its maneuver come from the matched progress (carried
    through tunnels, never skipped by a GPS jump); without it, upstream's."""
    match, model = getattr(self, 'match', None), getattr(self, 'route_model', None)
    if match is None or model is None or self.step_idx is None or self.route is None or len(model.steps) != len(self.route):
      super().send_instruction()
      return
    from openpilot.selfdrive.navigation.navd import set_all_maneuvers, set_banner
    msg = messaging.new_message('navInstruction', valid=True)
    progress = match.progress
    self.step_idx = max(self.step_idx, model.step_at(progress))
    step, info = self.route[self.step_idx], model.steps[self.step_idx]
    distance_to_maneuver = info.end - progress

    banner_step = step
    if not len(banner_step.get('bannerInstructions') or []) and self.step_idx == len(self.route) - 1:
      banner_step = self.route[max(self.step_idx - 1, 0)]
    msg.navInstruction.maneuverDistance = distance_to_maneuver
    set_banner(msg.navInstruction, banner_step.get('bannerInstructions') or [], distance_to_maneuver)
    msg.navInstruction.lanes = banner_lanes(banner_step.get('bannerInstructions') or [], distance_to_maneuver)
    set_all_maneuvers(msg.navInstruction, self.route, self.step_idx, distance_to_maneuver)

    remaining = max(0.0, distance_to_maneuver) / max(info.end - info.start, 1.0)
    future = self.route[self.step_idx + 1:]
    msg.navInstruction.distanceRemaining = max(0.0, model.length - progress)
    msg.navInstruction.timeRemaining = step.get('duration', 0.0) * remaining + sum(s.get('duration', 0.0) for s in future)
    self.pm.send('navInstruction', msg)

    if self.step_idx == len(self.route) - 1 and model.length - progress < 15.0:
      # at the destination: the route ends once the car drives away from it (upstream's rule)
      if self.nav_destination is not None and np.linalg.norm(local_meters(self.last_position, self.nav_destination)) > REROUTE_DISTANCE:
        cloudlog.warning("Destination reached")
        self.params.remove(DESTINATION_PARAM)
        self.clear_route()
        self.forget_route()

  def curve_a_lat(self) -> float:
    """snjvirtual C3XL: the curve speed limit (Settings > Steering, less what plannerd has learned for this car: curve_learning.py)
    and the ramps' share of it, read every 30 s."""
    now = time.monotonic()
    if now - getattr(self, '_a_lat_read', -1e9) > 30.0:
      from openpilot.sunnypilot.c3xl import settings as c3xl_settings
      from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.curve_learning import load_a_lat
      self._a_lat, self._a_lat_read = load_a_lat(), now
      self._ramp_factor = c3xl_settings.curve_ramp_factor()
    return self._a_lat

  def curve_ramp_factor(self) -> float:
    self.curve_a_lat()
    return self._ramp_factor

  def send_route_sp(self) -> None:
    """snjvirtual C3XL: navRouteSP: the matched position and what the route says lies ahead."""
    msg = messaging.new_message('navRouteSP', valid=True)
    out = msg.navRouteSP
    out.routeId = int(getattr(self, 'route_id', 0))
    out.branchLeftDistance = out.branchRightDistance = out.signalDistance = out.stopSignDistance = NONE_DISTANCE
    out.turnDistance = out.exitDistance = out.nextTurnDistance = out.nextExitDistance = out.mergeDistance = NONE_DISTANCE
    match, model = getattr(self, 'match', None), getattr(self, 'route_model', None)
    if match is not None and model is not None and self.route is not None:
      out.active = True
      out.onRoute = bool(match.on_route)
      out.deadReckoning = bool(match.dead_reckoning)
      out.progress = float(match.progress)
      out.distanceRemaining = float(max(0.0, model.length - match.progress))
      out.latitude, out.longitude, out.bearingDeg = float(match.latitude), float(match.longitude), float(match.bearing)
      out.lateralOffset = float(match.lateral)
      out.offRouteConfidence = float(match.off_confidence)
      out.motorway, out.tunnel = bool(match.motorway), bool(match.tunnel)
      if match.on_route:
        out.speedLimit = float(model.limit_at(match.progress))
        limit_ahead = model.next_limit(match.progress)
        out.speedLimitAhead, out.speedLimitAheadDistance = float(limit_ahead[0]), float(limit_ahead[1])
        targets = model.curve_targets(match.progress, a_lat=self.curve_a_lat(), ramp_factor=self.curve_ramp_factor())
        set_curve_targets(out, targets)
      none = NONE_DISTANCE
      out.branchLeftDistance = float(model.branch_distance(match.progress, "left")) if match.on_route else none
      out.branchRightDistance = float(model.branch_distance(match.progress, "right")) if match.on_route else none
      out.signalDistance = float(model.signal_distance(match.progress)) if match.on_route else none
      out.stopSignDistance = float(model.stop_sign_distance(match.progress)) if match.on_route else none
      turn = model.nearest_turn(match.progress) if match.on_route else None
      out.turnDistance, out.turnModifier, out.turnAngle = (float(turn[0]), str(turn[1]), float(turn[2])) if turn is not None else (none, "", 0.0)
      exit_ = model.nearest_exit(match.progress, ahead=EXIT_REPORT_AHEAD) if match.on_route else None
      out.exitDistance, out.exitModifier = (float(exit_[0]), str(exit_[1])) if exit_ is not None else (none, "")
      merge = model.nearest_merge(match.progress) if match.on_route else None
      if merge is not None:
        out.mergeDistance, out.mergeModifier = float(merge[0]), str(merge[1])
      if match.on_route and turn is not None:  # the maneuver after these (a quick second turn or fork): the signal can prepare for it
        following = model.following_turn(match.progress, turn[0])
        if following is not None:
          out.nextTurnDistance, out.nextTurnModifier = float(following[0]), str(following[1])
      if match.on_route and exit_ is not None:
        following_exit = model.following_exit(match.progress, exit_[0])
        if following_exit is not None:
          out.nextExitDistance, out.nextExitModifier = float(following_exit[0]), str(following_exit[1])
      if self.step_idx is not None and self.step_idx + 1 < len(model.steps):
        nxt = model.steps[self.step_idx + 1]
        out.maneuverDistance = float(max(0.0, model.steps[self.step_idx].end - match.progress))
        out.maneuverType, out.maneuverModifier = nxt.maneuver_type, nxt.modifier
    self.pm.send('navRouteSP', msg)

  def clear_route(self):
    super().clear_route()
    self.nav_waypoints = ()
    self.route_model = self.matcher = self.match = None
    self.offline, self.paused = False, False
    if self.params.get(DESTINATION_PARAM) is None:  # cancelled or reached: the cached route goes too
      self.forget_route()


def forget_last_boot_destination(params, marker: str = BOOT_MARKER) -> bool:
  """The first navd start of a boot: the destination (and the route) of the last boot are forgotten. True when cleared."""
  path = Path(marker)
  if path.exists():
    return False
  try:
    path.write_text("1")
  except OSError:
    return False  # no RAM disk: keep the destination
  if params.get(DESTINATION_PARAM) is not None:
    params.remove(DESTINATION_PARAM)
    cloudlog.warning("navd: destination of the last boot forgotten")
    return True
  return False


def main():
  pm = messaging.PubMaster(['navInstruction', 'navRoute', 'navRouteSP'])
  sm = messaging.SubMaster(list(GPS_SERVICES) + list(CAR_SERVICES))

  rk = Ratekeeper(1.0)
  route_engine = RouteEngineSP(sm, pm)
  forget_last_boot_destination(route_engine.params)
  while True:
    route_engine.update()
    rk.keep_time()


if __name__ == "__main__":
  main()
