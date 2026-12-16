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

  # ------------------------------------------------------------------ photo: the owner's car picture

  TINTS = {MOVING: (236, 240, 244), STOPPED: (255, 212, 150), ONCOMING: (255, 172, 160)}  # soft: the picture is pearl white
  SPOT = (96, 214, 168)  # the green spotlight under the car openpilot follows
  IMAGE_W = 1.02  # the picture's width / the car's projected width (its body fills the picture)
  IMAGE_BELOW = 0.0  # the tyres sit on the picture's bottom edge

  def _texture(self):
    if getattr(self, "_tex", None) is None:
      from openpilot.system.ui.lib.application import ASSETS_DIR
      tex = rl.load_texture(str(ASSETS_DIR.joinpath("images/c3xl_car_rear.png")))
      try:  # crisp from a few pixels to full size
        rl.gen_texture_mipmaps(tex)
        rl.set_texture_filter(tex, rl.TextureFilter.TEXTURE_FILTER_TRILINEAR)
      except Exception:
        try:
          rl.set_texture_filter(tex, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
        except Exception:
          pass
      self._tex = tex
    return self._tex

  def _spotlight(self, cx, base, w, a) -> None:
    """A soft mint pool of light on the road under the car (wide, flat, brightest in the middle)."""
    for i in range(12):  # many faint layers: a smooth falloff, no bands
      k = 1.6 - i * 0.09
      sw, sh, alpha = w * k, w * 0.15 * k, 0.03 + 0.003 * i
      rl.draw_rectangle_rounded(rl.Rectangle(cx - sw / 2, base - sh * 0.45, sw, sh), 1.0, 20,
                                rl.Color(self.SPOT[0], self.SPOT[1], self.SPOT[2], int(a * alpha)))

  def _style_photo(self, x0, base, w, h, body, lamp, a, obj) -> None:
    tex = self._texture()
    tw, th = float(tex.width), float(tex.height)
    if tw <= 0 or th <= 0:
      return self._style_flat(x0, base, w, h, body, lamp, a, obj)
    dw = w * self.IMAGE_W
    dh = dw * th / tw
    cx = x0 + w / 2
    if obj.lead:
      self._spotlight(cx, base, dw, a)
    tint = (255, 255, 255) if obj.lead else self.TINTS[obj.motion]
    dst = rl.Rectangle(cx - dw / 2, base - dh * (1 - self.IMAGE_BELOW), dw, dh)
    rl.draw_texture_pro(tex, rl.Rectangle(0, 0, tw, th), dst, rl.Vector2(0, 0), 0.0, rl.Color(tint[0], tint[1], tint[2], a))

  def close(self) -> None:
    self._sock = None
