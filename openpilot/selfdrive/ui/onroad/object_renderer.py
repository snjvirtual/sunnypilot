"""
snjvirtual C3XL: with Road Camera View "Off", the objects around the car drawn as vehicle shapes in road perspective (the same
projection as the path and lane lines). One shape for every object: nothing on the device tells a car from a scooter or a cone.
Colour says how it moves: grey-blue same way, amber stopped, red oncoming; the lead openpilot follows is white with a green edge.
The logic (lanes, smoothing, 3 s hold) is sunnypilot/c3xl/object_view.py. The radar's points are read here, with its own socket,
only while the camera view is off: nothing is spent on them otherwise.
"""
import time

import raylib_nb as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.c3xl.object_view import MOVING, ONCOMING, STOPPED, ObjectView, ShownObject, detections_from

CAR_W, CAR_H = 1.8, 1.45  # m
COLORS = {MOVING: (170, 186, 200), STOPPED: (255, 176, 0), ONCOMING: (235, 80, 70)}
LEAD = (245, 248, 250)
LEAD_EDGE = (80, 220, 140)
WINDOW = (40, 52, 62)
TAIL = (220, 40, 40)
HEAD = (255, 244, 205)  # an oncoming car shows its front
TYRE = (15, 18, 20)


class ObjectRenderer:
  def __init__(self):
    self.view = ObjectView()
    self._sock = None
    self._points = []
    self._points_t = -1e9

  def _radar_points(self, now: float):
    if self._sock is None:
      import openpilot.cereal.messaging as messaging
      self._sock = messaging.sub_sock('radarTracks', conflate=True)
    msg = None
    try:
      import openpilot.cereal.messaging as messaging
      msg = messaging.recv_one_or_none(self._sock)
    except Exception:
      msg = None
    if msg is not None:
      self._points, self._points_t = list(msg.radarTracks.points), now
    elif now - self._points_t > 0.5:  # the radar stopped talking: its old points are not current
      self._points = []
    return self._points

  def update(self) -> list[ShownObject]:
    sm = ui_state.sm
    now = time.monotonic()
    v_ego = float(sm['carState'].vEgo)
    model = sm['modelV2']
    radar = sm['radarState'] if sm.alive['radarState'] else None
    dets, lead_key = detections_from(self._radar_points(now), model.leadsV3, radar.leadOne if radar else None, v_ego)
    return self.view.update(now, dets, v_ego, list(model.position.x), list(model.position.y), lead_key)

  def render(self, model_renderer) -> None:
    for obj in self.update():
      self._draw(model_renderer, obj)

  @staticmethod
  def _project(mr, d: float, y: float, z: float):
    return mr._map_to_screen(d, -y + mr._camera_offset, z + mr._path_offset_z)

  def _draw(self, mr, obj: ShownObject) -> None:
    z = 0.0
    try:
      pts = mr._path.raw_points
      if len(pts):
        idx = min(range(len(pts)), key=lambda i: abs(pts[i][0] - obj.d))
        z = float(pts[idx][2])
    except Exception:
      z = 0.0
    left = self._project(mr, obj.d, obj.y + CAR_W / 2, z)
    right = self._project(mr, obj.d, obj.y - CAR_W / 2, z)
    top = self._project(mr, obj.d, obj.y, z + CAR_H)
    if left is None or right is None or top is None:
      return
    w = abs(right[0] - left[0])
    h = abs(left[1] - top[1])
    if w < 6 or h < 4:
      return
    x0, base = min(left[0], right[0]), (left[1] + right[1]) / 2
    a = int(255 * max(0.0, min(1.0, obj.alpha)))
    body = LEAD if obj.lead else COLORS[obj.motion]
    col = rl.Color(body[0], body[1], body[2], a)
    # tyres, body, cabin with the rear window, tail lights: a car seen from behind
    tyre_w, tyre_h = w * 0.16, h * 0.16
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.06, base - tyre_h, tyre_w, tyre_h), 0.3, 4, rl.Color(*TYRE, a))
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.78, base - tyre_h, tyre_w, tyre_h), 0.3, 4, rl.Color(*TYRE, a))
    body_rect = rl.Rectangle(x0, base - h * 0.62, w, h * 0.5)
    rl.draw_rectangle_rounded(body_rect, 0.35, 8, col)
    cabin = rl.Rectangle(x0 + w * 0.14, base - h, w * 0.72, h * 0.42)
    rl.draw_rectangle_rounded(cabin, 0.45, 8, col)
    rl.draw_rectangle_rounded(rl.Rectangle(cabin.x + w * 0.06, cabin.y + h * 0.07, cabin.width - w * 0.12, cabin.height * 0.62), 0.4, 8,
                              rl.Color(*WINDOW, a))
    light_w, light_h = w * 0.16, h * 0.09
    lamp = HEAD if obj.motion == ONCOMING else TAIL
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.05, body_rect.y + h * 0.08, light_w, light_h), 0.4, 4, rl.Color(*lamp, a))
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.79, body_rect.y + h * 0.08, light_w, light_h), 0.4, 4, rl.Color(*lamp, a))
    if obj.lead:
      edge = rl.Color(*LEAD_EDGE, a)
      thick = max(2.0, w * 0.04)
      rl.draw_rectangle_rounded_lines_ex(body_rect, 0.35, 8, thick, edge)
      rl.draw_rectangle_rounded_lines_ex(cabin, 0.45, 8, thick, edge)

  def close(self) -> None:
    self._sock = None
