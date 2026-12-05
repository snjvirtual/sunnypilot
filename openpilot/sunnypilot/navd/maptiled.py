#!/usr/bin/env python3
"""
snjvirtual/sp: fills the tile cache of the full-screen navigation map (see tile_cache.py).

Runs with Navigation (Alpha). Does nothing (and asks Mapbox for nothing) unless Settings > Display > Full-Screen Navigation Map is
on and a destination is set. With both, it fetches the tiles the screen shows now and the tiles along the route ahead, so the map
is ready before the car gets there, also while parked. The UI only reads the cache.

Status for diagnosis: /data/params_extra/MapTiles.json (state, detail, cache size). Never holds the token.
"""
import time

from openpilot.sunnypilot.navd import map_view
from openpilot.sunnypilot.navd.map_view import Route, Tile
from openpilot.sunnypilot.navd.nav_theme import pick_theme, theme_setting, tile_style
from openpilot.sunnypilot.navd.tile_cache import MAX_CACHE_BYTES, TILE_ROOT, TileFetcher, TileStore

SCREEN_W, SCREEN_H = 2160.0, 1080.0  # the map as big as it can be: a smaller map (sidebar open) needs a subset
AHEAD_M = 5000.0
FETCH_PER_ROUND = 3
PLAN_EVERY_S = 1.0
PRUNE_EVERY_S = 600.0
STATUS_EVERY_S = 5.0
STATUS_FILE_NAME = "MapTiles.json"


def plan_tiles(car: tuple[float, float] | None, bearing: float, speed: float, route: Route,
               previous_zoom: int | None) -> tuple[list[Tile], int]:
  """(the tiles to have, in the order to fetch them, the tile zoom). The screen's own tiles come first, then the route ahead.
  Without a position (no GPS yet) the start of the route stands in, so a route set while parked is warm before the drive."""
  view_zoom = map_view.view_zoom_for_speed(speed)
  zoom = map_view.pick_tile_zoom(view_zoom, previous_zoom)
  if car is None and len(route):
    car = (float(route.lat[0]), float(route.lon[0]))
  if car is None:
    return [], zoom
  tiles = map_view.visible_tiles(car[0], car[1], bearing, view_zoom, zoom, SCREEN_W, SCREEN_H)
  if len(route):
    lat, lon = route.ahead(car[0], car[1], bearing, AHEAD_M)
    tiles += [t for t in map_view.route_tiles(lat, lon, zoom) if t not in tiles]
  return tiles, zoom


def style_for(car: tuple[float, float] | None, route: Route, unix_s: float, clock_trusted: bool) -> str:
  """The style to fetch: the day or night look (see nav_theme) at the car, or at the start of the route while there is no position."""
  if car is None and len(route):
    car = (float(route.lat[0]), float(route.lon[0]))
  lat, lon = car if car is not None else (None, None)
  return tile_style(pick_theme(theme_setting(), lat, lon, unix_s, clock_trusted))


def main():
  import openpilot.cereal.messaging as messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.selfdrive.navigation.helpers import latest_gps_source
  from openpilot.sunnypilot.c3xl import settings
  from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR, get_mapbox_token
  from openpilot.common.time_helpers import system_time_trusted
  from openpilot.sunnypilot.navd.status import write_status

  params = Params()
  sm = messaging.SubMaster(['navRoute', 'gpsLocation', 'gpsLocationExternal'])
  store = TileStore(TILE_ROOT, style_for(None, Route(), time.time(), False))  # noqa: TID251  (the sun's position: wall clock)
  fetcher = TileFetcher(store, lambda: get_mapbox_token(params))
  status_path = EXTRA_PARAMS_DIR / STATUS_FILE_NAME
  route = Route()
  car, bearing, speed = None, 0.0, 0.0
  tiles: list[Tile] = []
  zoom: int | None = None
  last_plan = last_prune = last_status = 0.0
  fetched = 0

  while True:
    sm.update(1000)
    now = time.monotonic()
    enabled = settings.nav_fullscreen_enabled()
    wanted = enabled and params.get("NavDestination") is not None
    if sm.updated['navRoute']:
      coords = sm['navRoute'].coordinates
      route = Route([c.latitude for c in coords], [c.longitude for c in coords])
    if not wanted:
      route, tiles = Route(), []
      if now - last_status > STATUS_EVERY_S:
        last_status = now
        write_status("off" if not enabled else "no_destination", "", status_path)
      continue
    source = latest_gps_source(sm)
    if source is not None:
      gps = sm[source]
      car, speed = (gps.latitude, gps.longitude), gps.speed
      if gps.speed > 2.0:
        bearing = gps.bearingDeg
    if now - last_plan >= PLAN_EVERY_S:
      last_plan = now
      store.style = style_for(car, route, time.time(), system_time_trusted())  # noqa: TID251  (the sun's position: wall clock)
      tiles, zoom = plan_tiles(car, bearing, speed, route, zoom)
    if tiles and get_mapbox_token(params):
      try:
        got = fetcher.fetch_missing(tiles, FETCH_PER_ROUND)
      except Exception:
        cloudlog.exception("maptiled: fetch failed")
        got = 0
      fetched += got
      if got:
        last_plan = 0.0  # more to do: plan again right away
    if now - last_prune > PRUNE_EVERY_S:
      last_prune = now
      try:
        store.prune(MAX_CACHE_BYTES)
      except OSError:
        cloudlog.exception("maptiled: prune failed")
    if now - last_status > STATUS_EVERY_S:
      last_status = now
      missing = sum(1 for t in tiles if not store.has(t))
      state = "no_token" if not get_mapbox_token(params) else ("error" if fetcher.last_error and missing else "ok")
      detail = fetcher.last_error if state == "error" else f"{len(tiles) - missing}/{len(tiles)} tiles ready, {fetched} fetched this run"
      write_status(state, detail, status_path)


if __name__ == "__main__":
  main()
