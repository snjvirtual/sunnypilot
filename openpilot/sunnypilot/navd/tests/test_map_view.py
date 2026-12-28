"""The maths of the full-screen navigation map: tiles, heading-up projection, the route ahead, the ribbon polygon."""
import math

import numpy as np

from openpilot.sunnypilot.navd import map_view as mv

TAIPEI = (25.0330, 121.5654)  # a neutral well-known point (Taipei 101's area), not a user location


def slippy(lat, lon, z):
  """The standard slippy-map tile of a point (independent of the module under test)."""
  n = 2 ** z
  x = math.floor((lon + 180.0) / 360.0 * n)
  y = math.floor((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
  return x, y


def test_tiles_match_the_standard_slippy_numbering():
  for lat, lon in [TAIPEI, (0.0, 0.0), (51.5, -0.12), (-33.9, 151.2), (60.0, 24.9)]:
    for z in (12, 15, 16, 17):
      assert mv.tile_of(lat, lon, z) == (z, *slippy(lat, lon, z))


def test_metres_per_pixel_of_the_2x_tile():
  # the 1024 px tile at zoom 16 on latitude 25 covers 40075017 * cos(25) / 2**16 = 554 m, so 0.54 m a pixel
  assert abs(mv.meters_per_px(25.0, 16) - 0.541) < 0.005
  assert abs(mv.meters_per_px(0.0, 0) - 40_075_016.686 / 1024) < 1e-6


def to_screen(lat, lon, car, bearing, zoom=16.0, anchor=(1080.0, 778.0)):
  return mv.to_screen(lat, lon, car[0], car[1], bearing, zoom, anchor)


def offset(car, east_m=0.0, north_m=0.0):
  return car[0] + north_m / 111_320.0, car[1] + east_m / (111_320.0 * math.cos(math.radians(car[0])))


def test_the_heading_is_up_for_every_heading():
  anchor = (1080.0, 778.0)
  for bearing in (0, 45, 90, 180, 270, 333):
    th = math.radians(bearing)
    ahead = offset(TAIPEI, 200 * math.sin(th), 200 * math.cos(th))  # 200 m along the heading
    x, y = to_screen(*ahead, TAIPEI, bearing)
    assert abs(x - anchor[0]) < 0.5 and y < anchor[1] - 300  # straight up, well above the car
    right = offset(TAIPEI, 200 * math.cos(th), -200 * math.sin(th))  # 200 m to the car's right
    x, y = to_screen(*right, TAIPEI, bearing)
    assert x > anchor[0] + 300 and abs(y - anchor[1]) < 0.5


def test_screen_and_world_are_inverse():
  anchor = (1080.0, 778.0)
  for bearing in (0, 77, 200):
    for zoom in (14.9, 16.4):
      sx, sy = np.array([100.0, 1500.0, 2000.0]), np.array([50.0, 600.0, 1000.0])
      wx, wy = mv.from_screen(sx, sy, *TAIPEI, bearing, zoom, anchor)
      lon = wx / (mv.TILE_PX * 2.0 ** zoom) * 360.0 - 180.0
      lat = np.degrees(np.arctan(np.sinh(math.pi * (1 - 2 * wy / (mv.TILE_PX * 2.0 ** zoom)))))
      bx, by = mv.to_screen(lat, lon, *TAIPEI, bearing, zoom, anchor)
      assert np.allclose(bx, sx, atol=0.01) and np.allclose(by, sy, atol=0.01)


def test_one_view_pixel_is_the_metres_per_pixel_of_the_view_zoom():
  east = offset(TAIPEI, east_m=100.0)
  x, _ = to_screen(*east, TAIPEI, 0.0, zoom=16.0)
  assert abs((x - 1080.0) * mv.meters_per_px(TAIPEI[0], 16.0) - 100.0) < 0.2


def test_the_zoom_follows_the_speed_and_the_tile_zoom_does_not_flap():
  zooms = [mv.view_zoom_for_speed(v) for v in (0, 8, 14, 22, 30, 45)]
  assert zooms == sorted(zooms, reverse=True) and zooms[0] == 16.4 and zooms[-1] == 14.9  # faster: further out, clamped at both ends
  assert mv.pick_tile_zoom(16.4) == 17 and mv.pick_tile_zoom(14.9) == 15
  assert mv.pick_tile_zoom(1.0) == mv.MIN_TILE_ZOOM and mv.pick_tile_zoom(30.0) == mv.MAX_TILE_ZOOM
  # a view zoom wobbling around a boundary keeps the tile zoom it had
  current = mv.pick_tile_zoom(15.8)
  for z in (15.9, 15.6, 15.8, 16.0, 15.5):
    assert mv.pick_tile_zoom(z, current) == current
  assert mv.pick_tile_zoom(14.9, 16) == 15  # but a real change goes through


def test_the_visible_tiles_cover_the_screen_with_the_cars_tile_first():
  for bearing in (0, 90, 215):
    for speed in (0.0, 14.0, 30.0):
      view = mv.view_zoom_for_speed(speed)
      zoom = mv.pick_tile_zoom(view)
      tiles = mv.visible_tiles(*TAIPEI, bearing, view, zoom, 2160.0, 1080.0)
      assert tiles[0] == mv.tile_of(*TAIPEI, zoom) or len(tiles) > 1
      assert all(t[0] == zoom for t in tiles) and len(set(tiles)) == len(tiles)
      assert 4 <= len(tiles) <= 40, (bearing, speed, len(tiles))
      # every corner of the screen lies in one of the tiles
      for sx, sy in ((0, 0), (2160, 0), (0, 1080), (2160, 1080), (1080, 540)):
        wx, wy = mv.from_screen(sx, sy, *TAIPEI, bearing, view, (1080.0, 777.6))
        size = mv.TILE_PX * mv.tile_scale(view, zoom)
        assert (zoom, int(wx // size), int(wy // size)) in tiles


def test_a_smaller_map_needs_fewer_tiles():
  view = 15.8
  zoom = mv.pick_tile_zoom(view)
  full = mv.visible_tiles(*TAIPEI, 30.0, view, zoom, 2160.0, 1080.0)
  small = mv.visible_tiles(*TAIPEI, 30.0, view, zoom, 1700.0, 1000.0)
  assert set(small) <= set(full) or len(small) <= len(full)


def test_route_tiles_follow_the_route_and_stay_in_the_world():
  lat = np.linspace(25.0, 25.1, 200)
  lon = np.full(200, 121.5)
  tiles = mv.route_tiles(lat, lon, 16, limit=500)
  assert tiles[0][0] == 16 and len(tiles) > 10 and len(set(tiles)) == len(tiles)
  ys = {t[2] for t in tiles}
  assert max(ys) - min(ys) >= 18  # 11 km north-south, a 554 m tile: the whole length is covered
  assert mv.route_tiles([], [], 16) == []
  assert len(mv.route_tiles(lat, lon, 16, limit=5)) == 5
  edge = mv.route_tiles([0.0], [-179.99999], 3)  # next to the date line: no negative or out of range tile
  assert all(0 <= x < 8 and 0 <= y < 8 for _, x, y in edge)


def test_smooth_angle_takes_the_short_way_round_north():
  a = 350.0
  for _ in range(10):
    a = mv.smooth_angle(a, 10.0, 0.05, 0.35)
    assert a >= 350.0 or a <= 10.0  # never swings through south
  assert abs(((a - 10.0 + 180) % 360) - 180) < 12
  assert mv.smooth_angle(10.0, 200.0, 0.05, 0.0) == 200.0


def straight_route(n=300, step_m=10.0):
  return mv.Route([TAIPEI[0] + i * step_m / 111_320.0 for i in range(n)], [TAIPEI[1]] * n)


def test_the_route_ahead_starts_at_the_car_and_has_a_length_limit():
  route = straight_route()
  car = offset(TAIPEI, north_m=505.0)  # between points 50 and 51
  lat, lon = route.ahead(car[0], car[1], 0.0, max_m=1000.0)
  assert route.index in (50, 51)
  first = (lat[0] - car[0]) * 111_320.0
  assert 0 <= first <= 10.5  # the first point is ahead of the car, not behind it
  length = (lat[-1] - lat[0]) * 111_320.0
  assert 990 <= length <= 1020
  lat_all, _ = route.ahead(car[0], car[1], 0.0, max_m=None)
  assert len(lat_all) == 300 - 51  # from the first point ahead of the car (51) to the end of the route
  assert len(route.ahead(car[0], car[1], 0.0, max_m=0.0)[0]) <= 2


def test_a_route_that_passes_the_same_place_twice_is_followed_in_order():
  out = [(25.0 + i * 1e-4, 121.5) for i in range(100)]
  back = [(25.0 + (99 - i) * 1e-4, 121.5003) for i in range(100)]  # 30 m east of the way out
  route = mv.Route(*zip(*(out + back), strict=True))
  assert route.locate(25.0 + 50 * 1e-4, 121.5)[0] == 50
  assert route.locate(25.0 + 99 * 1e-4, 121.5002)[0] in (99, 100)  # the turning point
  # on the way back, a point nearer the start of the route is no longer matched to the way out
  index, dist = route.locate(25.0 + 60 * 1e-4, 121.5003)
  assert index == 139 and dist < 1.0


def test_locate_looks_everywhere_when_the_car_left_the_route():
  route = straight_route()
  route.index = 5
  index, dist = route.locate(*offset(TAIPEI, north_m=2500.0, east_m=0.0))
  assert abs(index - 250) <= 1 and dist < 6
  assert mv.Route().locate(0.0, 0.0)[1] == math.inf


def test_thin_keeps_the_ends_and_the_spacing():
  points = np.stack([np.arange(0, 100, 0.5), np.zeros(200)], axis=1)
  thinned = mv.thin(points, 5.0)
  assert thinned[0].tolist() == points[0].tolist() and thinned[-1].tolist() == points[-1].tolist()
  assert len(thinned) < 30
  assert np.all(np.diff(thinned[:-1, 0]) >= 4.9)
  assert mv.thin(points[:2], 5.0).shape == (2, 2)


def test_the_ribbon_is_a_closed_polygon_of_the_right_width():
  line = np.array([[0.0, 0.0], [100.0, 0.0]])
  poly = mv.ribbon(line, 20.0)
  assert poly.shape == (4, 2)
  assert poly[:, 1].max() == 10.0 and poly[:, 1].min() == -10.0 and poly[:, 0].min() == 0.0 and poly[:, 0].max() == 100.0
  corner = np.array([[0.0, 0.0], [100.0, 0.0], [100.0, 100.0]])
  poly = mv.ribbon(corner, 20.0)
  assert poly.shape == (6, 2) and np.isfinite(poly).all()
  assert poly.max() < 125  # the mitre at the corner stays near the corner
  hairpin = np.array([[0.0, 0.0], [100.0, 0.0], [0.0, 1.0]])
  assert np.abs(mv.ribbon(hairpin, 20.0)).max() < 150  # a hairpin doesn't throw a spike
  assert mv.ribbon(np.array([[1.0, 1.0]]), 10.0).shape == (0, 2)
  dup = np.array([[0.0, 0.0], [0.0, 0.0], [10.0, 0.0]])
  assert np.isfinite(mv.ribbon(dup, 10.0)).all()  # a repeated point doesn't make NaN


def test_the_route_is_cut_exactly_on_the_circle():
  line = np.array([[0.0, 0.0], [1000.0, 0.0], [1000.0, 3000.0]])
  cut = mv.cut_at_radius(line, (0.0, 0.0), 2600.0)
  assert cut.shape == (3, 2) and cut[0].tolist() == [0.0, 0.0] and cut[1].tolist() == [1000.0, 0.0]
  assert abs(math.hypot(*cut[-1]) - 2600.0) < 1e-6  # the last segment ends on the circle, not at its far end
  assert mv.cut_at_radius(line[:2], (0.0, 0.0), 2600.0).tolist() == line[:2].tolist()  # inside: unchanged
  assert mv.cut_at_radius(np.array([[5000.0, 0.0], [6000.0, 0.0]]), (0.0, 0.0), 2600.0).shape == (1, 2)  # starts outside
  assert mv.cut_at_radius(np.empty((0, 2)), (0.0, 0.0), 10.0).shape == (0, 2)
  long = np.array([[0.0, 0.0], [10_000.0, 0.0]])  # one very long segment
  assert abs(mv.cut_at_radius(long, (0.0, 0.0), 2600.0)[-1][0] - 2600.0) < 1e-6
