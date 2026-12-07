"""
snjvirtual/sp: the maths of the full-screen navigation map. No raylib, no messaging: the UI draws with it and `maptiled`
fetches with it, so both agree on which tiles the screen needs.

The map is made of Mapbox raster tiles ("@2x", 1024 px each, TILE_PX). The world at zoom z is TILE_PX * 2**z pixels wide.
The view zoom is continuous (it follows the speed); tiles come at the nearest whole zoom and are scaled on screen.
The car sits at an anchor low on the screen and the map turns so the heading is up (like Google Maps navigation).
"""
import math

import numpy as np

TILE_PX = 1024
MIN_TILE_ZOOM, MAX_TILE_ZOOM = 12, 17
ANCHOR = (0.5, 0.72)  # the car, as a fraction of the map's width and height from the top-left
TILE_ZOOM_BIAS = 0.25  # tiles a little finer than the view: scaled down they stay sharp
TILE_ZOOM_HYSTERESIS = 0.65  # the view zoom must be this far from the tile zoom before the tile zoom changes
EARTH_CIRCUMFERENCE_M = 40_075_016.686
# view zoom by speed (m/s -> zoom): town streets close in, a motorway shows about a kilometre ahead
# snjvirtual C3XL note: a closer view does not save Mapbox tiles. To stay sharp it needs finer tiles, and those cover less road, so
# more are fetched per km (measured: +0.6 closer = ~40% more per km for ~5% fewer on screen). Coarser tiles would save requests
# but stretch the 1024 px pictures and blur them; the cache (tile_cache.py) is what saves requests on roads driven again.
ZOOM_BY_SPEED = ((0.0, 16.4), (8.0, 16.2), (14.0, 15.8), (22.0, 15.3), (30.0, 14.9))
MAX_LAT = 85.0511

Tile = tuple[int, int, int]  # zoom, x, y


def view_zoom_for_speed(speed_ms: float) -> float:
  speeds, zooms = zip(*ZOOM_BY_SPEED, strict=True)
  return float(np.interp(max(speed_ms, 0.0), speeds, zooms))


def pick_tile_zoom(view_zoom: float, current: int | None = None) -> int:
  """The whole zoom the tiles are fetched at; it only changes once the view zoom has moved well away from it (no flapping)."""
  if current is not None and abs(view_zoom + TILE_ZOOM_BIAS - current) <= TILE_ZOOM_HYSTERESIS:
    return current
  return int(min(max(round(view_zoom + TILE_ZOOM_BIAS), MIN_TILE_ZOOM), MAX_TILE_ZOOM))


def world_px(lat, lon, zoom: float):
  """Web-mercator pixels (x east, y south) of a point, or arrays of points, at a zoom."""
  size = TILE_PX * 2.0 ** zoom
  lat = np.clip(lat, -MAX_LAT, MAX_LAT)
  s = np.sin(np.radians(lat))
  x = (np.asarray(lon, dtype=np.float64) + 180.0) / 360.0 * size
  y = (0.5 - np.log((1.0 + s) / (1.0 - s)) / (4.0 * math.pi)) * size
  return x, y


def meters_per_px(lat: float, zoom: float) -> float:
  return EARTH_CIRCUMFERENCE_M * math.cos(math.radians(lat)) / (TILE_PX * 2.0 ** zoom)


def heading_rotate(east, north, bearing_deg: float):
  """(right, forward) of an (east, north) offset for a car heading `bearing_deg` (clockwise from north)."""
  th = math.radians(bearing_deg)
  return east * math.cos(th) - north * math.sin(th), east * math.sin(th) + north * math.cos(th)


def to_screen(lat, lon, car_lat: float, car_lon: float, bearing_deg: float, view_zoom: float, anchor_xy: tuple[float, float]):
  """Screen pixels of point(s) with the car at anchor_xy and the heading up; one view pixel is one screen pixel."""
  wx, wy = world_px(lat, lon, view_zoom)
  cx, cy = world_px(car_lat, car_lon, view_zoom)
  right, forward = heading_rotate(wx - cx, cy - wy, bearing_deg)
  return anchor_xy[0] + right, anchor_xy[1] - forward


def from_screen(sx, sy, car_lat: float, car_lon: float, bearing_deg: float, view_zoom: float, anchor_xy: tuple[float, float]):
  """World pixels at the view zoom of screen point(s): the inverse of to_screen."""
  right, forward = np.asarray(sx) - anchor_xy[0], anchor_xy[1] - np.asarray(sy)
  th = math.radians(bearing_deg)
  east = right * math.cos(th) + forward * math.sin(th)
  north = -right * math.sin(th) + forward * math.cos(th)
  cx, cy = world_px(car_lat, car_lon, view_zoom)
  return cx + east, cy - north


def tile_scale(view_zoom: float, tile_zoom: int) -> float:
  """Screen pixels per tile pixel."""
  return 2.0 ** (view_zoom - tile_zoom)


def tile_of(lat: float, lon: float, zoom: int) -> Tile:
  x, y = world_px(lat, lon, zoom)
  n = 2 ** zoom
  return zoom, int(min(max(math.floor(x / TILE_PX), 0), n - 1)), int(min(max(math.floor(y / TILE_PX), 0), n - 1))


def visible_tiles(car_lat: float, car_lon: float, bearing_deg: float, view_zoom: float, tile_zoom: int, width: float, height: float,
                  step: float = 256.0) -> list[Tile]:
  """Every tile the map screen shows, nearest the car first. The screen's area (the heading is up, so the tiles are seen turned)
  is sampled on a grid and each sample's tile collected; the grid is finer than a tile on screen."""
  anchor = (width * ANCHOR[0], height * ANCHOR[1])
  xs = np.append(np.arange(0.0, width, step), width)
  ys = np.append(np.arange(0.0, height, step), height)
  gx, gy = np.meshgrid(xs, ys)
  wx, wy = from_screen(gx.ravel(), gy.ravel(), car_lat, car_lon, bearing_deg, view_zoom, anchor)
  size = TILE_PX * tile_scale(view_zoom, tile_zoom)
  n = 2 ** tile_zoom
  tx = np.clip(np.floor(wx / size), 0, n - 1).astype(int)
  ty = np.clip(np.floor(wy / size), 0, n - 1).astype(int)
  tiles = {(tile_zoom, int(x), int(y)) for x, y in zip(tx, ty, strict=True)}
  car_x, car_y = world_px(car_lat, car_lon, view_zoom)
  return sorted(tiles, key=lambda t: math.hypot((t[1] + 0.5) * size - car_x, (t[2] + 0.5) * size - car_y))


def route_tiles(lat, lon, tile_zoom: int, spacing_m: float = 250.0, limit: int = 40) -> list[Tile]:
  """Tiles under the route ahead (and the four around each) for fetching before the car gets there. `lat`, `lon`: the route points
  from the car on, in order."""
  lat, lon = np.asarray(lat, dtype=np.float64), np.asarray(lon, dtype=np.float64)
  if len(lat) == 0:
    return []
  step = np.hypot((lat[1:] - lat[:-1]) * 111_320.0, (lon[1:] - lon[:-1]) * 111_320.0 * np.cos(np.radians(lat[:-1])))
  along = np.concatenate([[0.0], np.cumsum(step)])
  picks = np.unique(np.searchsorted(along, np.arange(0.0, along[-1] + spacing_m, spacing_m)).clip(0, len(lat) - 1))
  n = 2 ** tile_zoom
  seen: list[Tile] = []
  for i in picks:
    _, x, y = tile_of(float(lat[i]), float(lon[i]), tile_zoom)
    for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
      tile = (tile_zoom, x + dx, y + dy)
      if 0 <= tile[1] < n and 0 <= tile[2] < n and tile not in seen:
        seen.append(tile)
        if len(seen) >= limit:
          return seen
  return seen


def smooth_angle(current: float, target: float, dt: float, tau: float) -> float:
  """`current` moved toward `target` degrees the short way round, with time constant tau."""
  delta = (target - current + 180.0) % 360.0 - 180.0
  return (current + delta * (1.0 - math.exp(-dt / tau))) % 360.0 if tau > 0 else target % 360.0


class Route:
  """The route polyline for the map: where the car is along it, and the part ahead as screen points."""

  def __init__(self, lat=(), lon=()):
    self.lat = np.asarray(lat, dtype=np.float64)
    self.lon = np.asarray(lon, dtype=np.float64)
    self.index = 0
    self._cos = math.cos(math.radians(float(self.lat[0]))) if len(self.lat) else 1.0

  def __len__(self) -> int:
    return len(self.lat)

  def metres_to(self, lat: float, lon: float, lo: int, hi: int) -> np.ndarray:
    return np.hypot((self.lat[lo:hi] - lat) * 111_320.0, (self.lon[lo:hi] - lon) * 111_320.0 * self._cos)

  def locate(self, lat: float, lon: float) -> tuple[int, float]:
    """(index of the route point nearest the car, its distance in metres). The search stays near the last answer while the car is
    on the route, so a route that passes the same place twice isn't confused; it looks everywhere when the car has gone off it."""
    if not len(self):
      return 0, math.inf
    lo, hi = max(0, self.index - 30), min(len(self), self.index + 1500)
    near = self.metres_to(lat, lon, lo, hi)
    best = int(np.argmin(near))
    if near[best] > 120.0:
      near = self.metres_to(lat, lon, 0, len(self))
      best, lo = int(np.argmin(near)), 0
    self.index = lo + best
    return self.index, float(near[best])

  def ahead(self, car_lat: float, car_lon: float, bearing_deg: float, max_m: float | None = 6000.0):
    """(lat, lon) of the route from just ahead of the car for max_m metres (None: to the end). The nearest point is skipped when it
    is behind."""
    if not len(self):
      return self.lat, self.lon
    i, _ = self.locate(car_lat, car_lon)
    east = (self.lon[i] - car_lon) * 111_320.0 * self._cos
    north = (self.lat[i] - car_lat) * 111_320.0
    if i + 1 < len(self) and heading_rotate(east, north, bearing_deg)[1] < 0:
      i += 1
    j = len(self) - 1 if max_m is None else i
    if max_m is not None and i + 1 < len(self):
      step = np.hypot(np.diff(self.lat[i:]) * 111_320.0, np.diff(self.lon[i:]) * 111_320.0 * self._cos)
      j = i + int(np.searchsorted(np.cumsum(step), max_m)) + 1
    return self.lat[i:j + 1], self.lon[i:j + 1]


def cut_at_radius(points: np.ndarray, center: tuple[float, float], radius: float) -> np.ndarray:
  """The polyline up to where it first leaves the circle (the last segment is cut exactly on it). Far points add nothing to a
  screen and are risky for a rasteriser, so the route stops at a radius a little beyond the screen."""
  if len(points) == 0:
    return points
  dist = np.hypot(points[:, 0] - center[0], points[:, 1] - center[1])
  outside = np.nonzero(dist > radius)[0]
  if len(outside) == 0:
    return points
  k = int(outside[0])
  if k == 0:
    return points[:1]
  a, b = points[k - 1], points[k]
  d = b - a
  f = a - np.asarray(center)
  qa, qb, qc = float(d @ d), 2.0 * float(f @ d), float(f @ f) - radius * radius
  t = 1.0
  if qa > 1e-12:
    t = (-qb + math.sqrt(max(qb * qb - 4.0 * qa * qc, 0.0))) / (2.0 * qa)
  return np.vstack([points[:k], a + d * min(max(t, 0.0), 1.0)])


def thin(points: np.ndarray, min_gap: float) -> np.ndarray:
  """Points kept at least min_gap pixels apart along the line (the first and the last stay)."""
  if len(points) < 3:
    return points
  gaps = np.hypot(*np.diff(points, axis=0).T)
  along = np.concatenate([[0.0], np.cumsum(gaps)])
  picks = np.unique(np.concatenate([np.searchsorted(along, np.arange(0.0, along[-1], min_gap)), [len(points) - 1]])).clip(0, len(points) - 1)
  return points[picks]


def ribbon(points: np.ndarray, width: float) -> np.ndarray:
  """A polyline as one closed polygon of the given width (filled with the non-zero rule, so overlaps at tight corners are fine)."""
  if len(points) < 2:
    return np.empty((0, 2), dtype=np.float32)
  seg = np.diff(points, axis=0)
  length = np.maximum(np.hypot(seg[:, 0], seg[:, 1]), 1e-6)
  unit = seg / length[:, None]
  normal = np.stack([-unit[:, 1], unit[:, 0]], axis=1)
  vertex = np.empty_like(points)
  vertex[0], vertex[-1] = normal[0], normal[-1]
  if len(points) > 2:
    mid = normal[:-1] + normal[1:]
    size = np.maximum(np.hypot(mid[:, 0], mid[:, 1]), 1e-6)
    mid = mid / size[:, None]
    # a corner's miter is longer than the half width: 1 / cos(half the turn), capped so a hairpin doesn't throw a spike
    scale = 1.0 / np.maximum(np.einsum("ij,ij->i", mid, normal[:-1]), 0.5)
    vertex[1:-1] = mid * scale[:, None]
  half = width / 2.0
  return np.concatenate([points + vertex * half, (points - vertex * half)[::-1]]).astype(np.float32)
