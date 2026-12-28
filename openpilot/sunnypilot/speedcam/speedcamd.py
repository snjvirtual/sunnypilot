#!/usr/bin/env python3
# ruff: noqa: TID251  (stored timestamps and file dates are wall-clock times)
"""snjvirtual/sp: speed-camera warnings (onroad, 4 Hz). Publishes speedCameraSP for the UI (blue camera icon) and the
beeper (beep.py plays the "speedCamera" tune when beepCounter increments). Driver information only: never acts on the car.

snjvirtual C3XL: on a navigation route the cameras are judged along the route (navRoute's line, navRouteSP's progress): RouteCameras."""
import time

from openpilot.sunnypilot.navd.route_slot import route_message

from openpilot.sunnypilot.speedcam import data, settings
from openpilot.sunnypilot.speedcam.detector import SpeedCamDetector

RATE_HZ = 4
RELOAD_S = 600.0


class RouteCameras:
  """The route's line (navRoute), rebuilt when navd sends a new one, and the car's progress on it (navRouteSP, moved on by the
  wheel speed since): gives the detector a camera's distance along the route, its distance off it and the route's bearing there."""

  def __init__(self):
    self.model = None
    self._key = None

  def set_route(self, coordinates) -> None:
    from openpilot.sunnypilot.navd.route_matcher import RouteModel
    points = [(c.longitude, c.latitude) for c in coordinates]
    key = (len(points), points[0] if points else None, points[-1] if points else None)
    if key == self._key:
      return
    self._key = key
    try:
      self.model = RouteModel(points) if len(points) >= 2 else None
    except ValueError:
      self.model = None

  def relation(self, progress: float):
    model = self.model
    if model is None:
      return None
    from openpilot.sunnypilot.speedcam.detector import LOOKAHEAD_M

    def rel(cam):
      s_cam, off = model.locate(cam["lon"], cam["lat"], progress - 50.0, progress + LOOKAHEAD_M + 50.0)
      return s_cam - progress, off, model.pose(s_cam)[2]
    return rel


def main():
  import openpilot.cereal.messaging as messaging
  from openpilot.common.realtime import Ratekeeper
  from openpilot.common.swaglog import cloudlog

  sm = messaging.SubMaster(['gpsLocationSP', 'gpsLocation', 'gpsLocationExternal', 'carState', 'navRoute', 'navRouteSP'])
  pm = messaging.PubMaster(['speedCameraSP'])
  rk = Ratekeeper(RATE_HZ, print_delay_threshold=None)
  stored, detector, loaded_at = None, None, -1e9
  route_cameras = RouteCameras()

  while True:
    sm.update(0)
    now = time.monotonic()
    if now - loaded_at > (RELOAD_S if stored is not None else 30.0):  # no list yet: look for a fresh download often
      loaded_at = now
      fresh = data.load()
      if fresh is not None and (stored is None or fresh.get("sha256") != stored.get("sha256")):
        stored = fresh
        detector = SpeedCamDetector(data.CameraIndex(stored["cameras"]), settings.margin_kmh())
        cloudlog.warning(f"speedcamd: {stored.get('count')} cameras")
      if detector is not None:
        detector.margin_kmh = settings.margin_kmh()

    msg = messaging.new_message('speedCameraSP', valid=True)
    out = msg.speedCameraSP
    out.dataAgeDays = (time.time() - float(stored.get("fetched", 0))) / 86400 if stored else -1.0
    fix = None
    for service in ('gpsLocationSP', 'gpsLocation', 'gpsLocationExternal'):
      if sm.seen[service] and sm.alive[service] and 0 <= now - sm.recv_time[service] < 2.0:
        g = sm[service]
        if getattr(g, 'hasFix', True):
          fix = g
          break
    if sm.updated['navRoute']:
      route_cameras.set_route(sm['navRoute'].coordinates)
    route_rel = None
    route = route_message(sm, now)
    if route is not None:
      progress = float(route.progress) + max(0.0, sm['carState'].vEgo) * max(0.0, now - sm.recv_time['navRouteSP'])
      route_rel = route_cameras.relation(progress)
    if detector is not None and fix is not None and settings.enabled():
      detector.update(now, fix.latitude, fix.longitude, fix.bearingDeg, fix.speed, sm['carState'].vEgoCluster, route=route_rel)
      if detector.camera is not None:
        out.active = True
        out.distance = float(detector.distance)
        out.limitKmh = float(detector.camera["limit_kmh"])
        out.overLimit = detector.over
        out.kind = detector.camera.get("kind", "fixed")
        out.address = detector.camera.get("address", "")[:80]
      out.beepCounter = detector.beep_count
    pm.send('speedCameraSP', msg)
    rk.keep_time()


if __name__ == "__main__":
  main()
