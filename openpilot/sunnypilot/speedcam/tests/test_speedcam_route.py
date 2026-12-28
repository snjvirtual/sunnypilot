"""snjvirtual C3XL: speed cameras judged along the navigation route: a camera round a bend is found and its distance is the
driving distance; a camera on the road beside the route, or facing the other way, is not ours."""
import math
from types import SimpleNamespace as NS

from openpilot.sunnypilot.speedcam import data
from openpilot.sunnypilot.speedcam.detector import SpeedCamDetector, applies, applies_on_route
from openpilot.sunnypilot.speedcam.speedcamd import RouteCameras

LAT0, LON0 = 25.0, 121.5
M_LAT = 111_195.0
M_LON = M_LAT * math.cos(math.radians(LAT0))


def ll(x, y):
  return LAT0 + y / M_LAT, LON0 + x / M_LON


def bend_route():
  """North 400 m, then a 90 degree bend (radius 100 m) to the east, then east 600 m."""
  pts = [(0.0, float(y)) for y in range(0, 401, 20)]
  pts += [(100 - 100 * math.cos(t), 400 + 100 * math.sin(t)) for t in [i * math.pi / 40 for i in range(1, 21)]]
  pts += [(float(x), 500.0) for x in range(120, 721, 20)]
  coords = []
  for x, y in pts:
    lat, lon = ll(x, y)
    coords.append(NS(latitude=lat, longitude=lon))
  return coords


def cam_at(x, y, headings=(90.0,), limit=50):
  lat, lon = ll(x, y)
  return {"lat": lat, "lon": lon, "headings": list(headings), "limit_kmh": limit, "kind": "fixed", "address": ""}


def test_a_camera_round_the_bend_is_found_along_the_route():
  rc = RouteCameras()
  rc.set_route(bend_route())
  cam = cam_at(400, 500)  # 300 m east after the bend, facing east
  lat, lon = ll(0, 250)  # the car: 250 m up the northbound part, heading north
  ok_line, _ = applies(lat, lon, 0.0, cam)
  assert not ok_line  # the straight line ahead (north) misses it
  rel = rc.relation(250.0)
  ok, ahead = applies_on_route(cam, rel(cam))
  route_distance = 150 + math.pi / 2 * 100 + 300  # the rest of the straight, the bend, then east
  assert ok and abs(ahead - route_distance) < 20  # the driving distance, not the 330 m straight line


def test_a_camera_beside_the_route_or_facing_the_other_way_is_not_ours():
  rc = RouteCameras()
  rc.set_route(bend_route())
  rel = rc.relation(100.0)
  assert not applies_on_route(cam_at(60, 300, headings=(0.0,)), rel(cam_at(60, 300, headings=(0.0,))))[0]  # 60 m beside it
  assert not applies_on_route(cam_at(0, 300, headings=(180.0,)), rel(cam_at(0, 300, headings=(180.0,))))[0]  # the other way
  assert applies_on_route(cam_at(0, 300, headings=(0.0,)), rel(cam_at(0, 300, headings=(0.0,))))[0]
  assert not applies_on_route(cam_at(0, 50, headings=(0.0,)), rel(cam_at(0, 50, headings=(0.0,))))[0]  # behind the car


def test_the_detector_warns_along_the_route():
  rc = RouteCameras()
  rc.set_route(bend_route())
  cam = cam_at(300, 500)
  det = SpeedCamDetector(data.CameraIndex([cam]), margin_kmh=9.0)
  beeps = 0
  for i in range(60):
    progress = 100.0 + 10.0 * i
    y = min(progress, 400.0)
    lat, lon = ll(0, y)
    det.update(float(i), lat, lon, 0.0, 20.0, 80 / 3.6, route=rc.relation(progress))
    beeps = det.beep_count
    if det.camera is not None:
      assert det.distance <= 800
  assert beeps >= 1


def test_the_same_route_is_not_rebuilt():
  rc = RouteCameras()
  coords = bend_route()
  rc.set_route(coords)
  model = rc.model
  rc.set_route(coords)
  assert rc.model is model
  rc.set_route([])
  assert rc.model is None and rc.relation(0.0) is None
