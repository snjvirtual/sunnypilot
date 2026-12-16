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
from openpilot.sunnypilot.c3xl.object_view import MOVING, ONCOMING, STOPPED, ObjectView, ShownObject, detections_from, toward_sides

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
    self.style = "photo"  # photo (the car picture) / flat (drawn blocks)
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
    cs = sm['carState']
    px, py = list(model.position.x), list(model.position.y)
    try:
      toward = toward_sides(bool(cs.leftBlinker), bool(cs.rightBlinker), str(model.meta.laneChangeDirection), list(model.meta.desireState), px, py)
    except Exception:
      toward = (0, 0)
    return self.view.update(now, dets, v_ego, px, py, lead_key, toward)

  def render(self, model_renderer) -> None:
    """Never takes the UI down: a failure is logged once and the shapes are left out for the rest of this run."""
    if getattr(self, "_failed", False):
      return
    try:
      for obj in self.update():
        self._draw(model_renderer, obj)
    except Exception:
      self._failed = True
      from openpilot.common.swaglog import cloudlog
      cloudlog.exception("c3xl object renderer failed: vehicles not drawn until the UI restarts")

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
    lamp = HEAD if obj.motion == ONCOMING else TAIL
    getattr(self, f"_style_{self.style}", self._style_flat)(x0, base, w, h, body, lamp, a, obj)

  # ------------------------------------------------------------------ styles (Settings > Visuals > Vehicle Style)

  @staticmethod
  def _c(rgb, a, f: float = 1.0):
    return rl.Color(min(255, int(rgb[0] * f)), min(255, int(rgb[1] * f)), min(255, int(rgb[2] * f)), a)

  @staticmethod
  def _parts(x0, base, w, h):
    body = rl.Rectangle(x0, base - h * 0.62, w, h * 0.5)
    cabin = rl.Rectangle(x0 + w * 0.14, base - h, w * 0.72, h * 0.42)
    window = rl.Rectangle(cabin.x + w * 0.06, cabin.y + h * 0.07, cabin.width - w * 0.12, cabin.height * 0.62)
    return body, cabin, window

  def _style_flat(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Flat: plain colour blocks (the first version)."""
    tyre_w, tyre_h = w * 0.16, h * 0.16
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.06, base - tyre_h, tyre_w, tyre_h), 0.3, 4, rl.Color(*TYRE, a))
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.78, base - tyre_h, tyre_w, tyre_h), 0.3, 4, rl.Color(*TYRE, a))
    b, c, win = self._parts(x0, base, w, h)
    rl.draw_rectangle_rounded(b, 0.35, 8, self._c(body, a))
    rl.draw_rectangle_rounded(c, 0.45, 8, self._c(body, a))
    rl.draw_rectangle_rounded(win, 0.4, 8, rl.Color(*WINDOW, a))
    lw, lh = w * 0.16, h * 0.09
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.05, b.y + h * 0.08, lw, lh), 0.4, 4, rl.Color(*lamp, a))
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.79, b.y + h * 0.08, lw, lh), 0.4, 4, rl.Color(*lamp, a))
    if obj.lead:
      thick = max(2.0, w * 0.04)
      rl.draw_rectangle_rounded_lines_ex(b, 0.35, 8, thick, rl.Color(*LEAD_EDGE, a))
      rl.draw_rectangle_rounded_lines_ex(c, 0.45, 8, thick, rl.Color(*LEAD_EDGE, a))

  # ------------------------------------------------------------------ photo: the owner's pictures

  IMAGES = {"rear": "images/c3xl_car_rear.png", "front": "images/c3xl_car_front.png",
            "glow_green": "images/c3xl_glow_green.png", "glow_red": "images/c3xl_glow_red.png"}
  IMAGE_W = 1.02  # a car picture's width / the car's projected width (its body fills the picture)
  GLOW_W = 0.78  # a glow's width / the car picture's width (half the first size: owner)
  GLOW_Y = 0.0  # the glow's centre sits on the road contact line

  def _texture(self, name: str):
    cache = self.__dict__.setdefault("_textures", {})
    if name not in cache:
      # the UI's own image loader (every icon goes through it: bilinear, clamped); no mipmap call into the native library
      from openpilot.system.ui.lib.application import gui_app
      cache[name] = gui_app.texture(self.IMAGES[name])
    return cache[name]

  @staticmethod
  def _blit(tex, cx: float, bottom: float, width: float, a: int, center_y: float | None = None) -> bool:
    tw, th = float(tex.width), float(tex.height)
    if tw <= 0 or th <= 0:
      return False
    h = width * th / tw
    y = (center_y - h / 2) if center_y is not None else (bottom - h)
    rl.draw_texture_pro(tex, rl.Rectangle(0, 0, tw, th), rl.Rectangle(cx - width / 2, y, width, h), rl.Vector2(0, 0), 0.0,
                        rl.Color(255, 255, 255, a))
    return True

  def _style_photo(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """The car from behind, or from the front when it comes toward us; a green glow under the car openpilot follows, a red one
    under a stopped car."""
    cx, dw = x0 + w / 2, w * self.IMAGE_W
    glow = "glow_green" if obj.lead else ("glow_red" if obj.motion == STOPPED else None)
    if glow is not None:
      self._blit(self._texture(glow), cx, base, dw * self.GLOW_W, a, center_y=base + dw * self.GLOW_Y)
    car = self._texture("front" if obj.motion == ONCOMING else "rear")
    if not self._blit(car, cx, base, dw, a):
      self._style_flat(x0, base, w, h, body, lamp, a, obj)

  def close(self) -> None:
    self._sock = None
