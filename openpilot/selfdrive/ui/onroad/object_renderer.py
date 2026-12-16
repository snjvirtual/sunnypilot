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
    self.style = "soft"  # flat / soft / glow / halo / pebble / capsule / line / silk / graphite / frost / wedge / img_porcelain / img_ink / img_studio / img_pearl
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

  def _shadow(self, x0, base, w, h, a, rgb=(0, 0, 0), strength=0.45, spread=0.12) -> None:
    for i, k in enumerate((1.0, 0.7, 0.45)):
      sw, sh = w * (1.0 + spread * k * 2), h * 0.10 * (1 + k)
      rl.draw_rectangle_rounded(rl.Rectangle(x0 + (w - sw) / 2, base - sh * 0.45, sw, sh), 1.0, 12,
                                rl.Color(rgb[0], rgb[1], rgb[2], int(a * strength * (0.35 + 0.25 * i))))

  def _style_soft(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Soft 3D: a shadow on the road, shaded paint (light on top, darker below), a full-width light bar, a dark bumper."""
    self._shadow(x0, base, w, h, a)
    b, c, win = self._parts(x0, base, w, h)
    rl.draw_rectangle_rounded(c, 0.5, 10, self._c(body, a, 0.92))
    rl.draw_rectangle_gradient_v(int(win.x), int(win.y), int(win.width), int(win.height), rl.Color(70, 86, 100, a), rl.Color(22, 28, 34, a))
    rl.draw_rectangle_rounded(rl.Rectangle(win.x + win.width * 0.08, win.y + win.height * 0.12, win.width * 0.35, win.height * 0.14), 1.0, 6,
                              rl.Color(255, 255, 255, int(a * 0.18)))  # a glint on the glass
    rl.draw_rectangle_rounded(b, 0.4, 10, self._c(body, a, 0.75))
    rl.draw_rectangle_gradient_v(int(b.x + w * 0.04), int(b.y + 1), int(b.width - w * 0.08), int(b.height * 0.55),
                                 self._c(body, a, 1.12), self._c(body, a, 0.85))
    bar = rl.Rectangle(b.x + w * 0.06, b.y + b.height * 0.28, w * 0.88, max(2.0, h * 0.06))
    rl.draw_rectangle_rounded(bar, 1.0, 8, rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.85)))
    for fx in (0.06, 0.78):
      rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * fx, bar.y - h * 0.02, w * 0.16, bar.height + h * 0.04), 0.6, 6, rl.Color(*lamp, a))
    rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * 0.03, b.y + b.height * 0.72, w * 0.94, b.height * 0.3), 0.5, 8, rl.Color(25, 30, 35, a))
    if obj.lead:
      self._halo(x0, base, w, h, a, LEAD_EDGE)

  def _halo(self, x0, base, w, h, a, rgb) -> None:
    for i, k in enumerate((0.55, 0.35, 0.2)):
      sw, sh = w * (1.25 + 0.25 * i), h * (0.18 + 0.06 * i)
      rl.draw_rectangle_rounded(rl.Rectangle(x0 + (w - sw) / 2, base - sh * 0.5, sw, sh), 1.0, 14, rl.Color(rgb[0], rgb[1], rgb[2], int(a * k * 0.6)))

  def _style_glow(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Glow: see-through glass bodies with a neon outline that glows (a sci-fi look)."""
    b, c, win = self._parts(x0, base, w, h)
    tint = LEAD_EDGE if obj.lead else body
    rl.draw_rectangle_rounded(b, 0.4, 10, self._c(tint, int(a * 0.16)))
    rl.draw_rectangle_rounded(c, 0.5, 10, self._c(tint, int(a * 0.12)))
    for thick, k in ((max(6.0, w * 0.10), 0.12), (max(4.0, w * 0.06), 0.25), (max(2.0, w * 0.025), 1.0)):
      rl.draw_rectangle_rounded_lines_ex(b, 0.4, 10, thick, self._c(tint, int(a * k)))
      rl.draw_rectangle_rounded_lines_ex(c, 0.5, 10, thick, self._c(tint, int(a * k)))
    bar = rl.Rectangle(b.x + w * 0.08, b.y + b.height * 0.32, w * 0.84, max(2.0, h * 0.05))
    rl.draw_rectangle_rounded(rl.Rectangle(bar.x - 2, bar.y - 3, bar.width + 4, bar.height + 6), 1.0, 8, rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.25)))
    rl.draw_rectangle_rounded(bar, 1.0, 8, rl.Color(*lamp, a))

  # muted colours for the softer styles
  MUTED = {MOVING: (148, 162, 176), STOPPED: (214, 172, 96), ONCOMING: (204, 112, 102)}
  MUTED_LEAD = (236, 240, 243)
  MINT = (126, 214, 170)

  def _muted(self, obj):
    return self.MUTED_LEAD if obj.lead else self.MUTED[obj.motion]

  def _soft_shadow(self, x0, base, w, h, a) -> None:
    for k, alpha in ((1.25, 0.10), (1.1, 0.16), (0.95, 0.22)):
      sw, sh = w * k, h * 0.13 * k
      rl.draw_rectangle_rounded(rl.Rectangle(x0 + (w - sw) / 2, base - sh * 0.55, sw, sh), 1.0, 16, rl.Color(0, 0, 0, int(a * alpha)))

  def _style_pebble(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Pebble: one smooth silhouette in a muted colour, a faint glass tint, two small soft lights; nothing else."""
    tone = self._muted(obj)
    self._soft_shadow(x0, base, w, h, a)
    if obj.lead:
      self._halo(x0, base, w, h, int(a * 0.8), self.MINT)
    b = rl.Rectangle(x0, base - h * 0.58, w, h * 0.52)
    c = rl.Rectangle(x0 + w * 0.16, base - h * 0.96, w * 0.68, h * 0.5)
    rl.draw_rectangle_rounded(c, 0.85, 16, self._c(tone, a, 0.94))
    rl.draw_rectangle_rounded(rl.Rectangle(c.x + w * 0.07, c.y + h * 0.08, c.width - w * 0.14, c.height * 0.5), 0.8, 12,
                              self._c(tone, int(a * 0.55), 0.62))
    rl.draw_rectangle_rounded(b, 0.6, 16, self._c(tone, a))
    lr = max(2.0, h * 0.035)
    for fx in (0.15, 0.85):
      rl.draw_circle_v(rl.Vector2(x0 + w * fx, b.y + b.height * 0.36), lr, rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.7)))

  def _style_capsule(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Capsule: a single rounded pill per object, lit softly from above, with a thin light line: the most minimal."""
    tone = self._muted(obj)
    self._soft_shadow(x0, base, w, h, a)
    if obj.lead:
      self._halo(x0, base, w, h, int(a * 0.8), self.MINT)
    pill = rl.Rectangle(x0, base - h * 0.78, w, h * 0.72)
    rl.draw_rectangle_rounded(pill, 0.7, 20, self._c(tone, a, 0.86))
    top = rl.Rectangle(pill.x + w * 0.08, pill.y + h * 0.05, pill.width - w * 0.16, pill.height * 0.38)
    rl.draw_rectangle_rounded(top, 0.9, 16, self._c(tone, int(a * 0.6), 1.12))
    line = rl.Rectangle(pill.x + w * 0.12, pill.y + pill.height * 0.62, pill.width - w * 0.24, max(2.0, h * 0.035))
    rl.draw_rectangle_rounded(line, 1.0, 8, rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.65)))

  def _style_line(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Line: a fine outline of the silhouette over a faint fill, like a drawing."""
    tone = self.MINT if obj.lead else self._muted(obj)
    b = rl.Rectangle(x0, base - h * 0.58, w, h * 0.52)
    c = rl.Rectangle(x0 + w * 0.16, base - h * 0.96, w * 0.68, h * 0.5)
    rl.draw_rectangle_rounded(c, 0.85, 16, self._c(tone, int(a * 0.10)))
    rl.draw_rectangle_rounded(b, 0.6, 16, self._c(tone, int(a * 0.14)))
    thick = max(1.5, w * 0.022)
    rl.draw_rectangle_rounded_lines_ex(c, 0.85, 16, thick, self._c(tone, int(a * 0.9)))
    rl.draw_rectangle_rounded_lines_ex(b, 0.6, 16, thick, self._c(tone, a))
    rl.draw_line_ex(rl.Vector2(x0 + w * 0.22, b.y + b.height * 0.36), rl.Vector2(x0 + w * 0.78, b.y + b.height * 0.36), thick,
                    rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.6)))

  def _style_halo(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Halo: every car the same pearl white with soft shading; how it moves is the coloured glow on the road under it."""
    self._shadow(x0, base, w, h, a, strength=0.25, spread=0.0)
    self._halo(x0, base, w, h, a, LEAD_EDGE if obj.lead else body)
    pearl = (226, 232, 238)
    b, c, win = self._parts(x0, base, w, h)
    rl.draw_rectangle_rounded(c, 0.55, 10, self._c(pearl, a, 0.9))
    rl.draw_rectangle_gradient_v(int(win.x), int(win.y), int(win.width), int(win.height), rl.Color(80, 94, 108, a), rl.Color(30, 36, 44, a))
    rl.draw_rectangle_rounded(b, 0.45, 10, self._c(pearl, a, 0.78))
    rl.draw_rectangle_gradient_v(int(b.x + w * 0.04), int(b.y + 1), int(b.width - w * 0.08), int(b.height * 0.6),
                                 self._c(pearl, a, 1.05), self._c(pearl, a, 0.82))
    for fx in (0.05, 0.79):
      rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * fx, b.y + b.height * 0.25, w * 0.16, max(2.0, h * 0.08)), 0.6, 6, rl.Color(*lamp, a))
    rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * 0.04, b.y + b.height * 0.74, w * 0.92, b.height * 0.28), 0.5, 8, rl.Color(40, 46, 52, a))

  # ------------------------------------------------------------------ design round 3: calm, muted, one silhouette language
  # One restrained palette for the styles below: slate (same way), sand (stopped), clay (oncoming), pearl (lead), mint accent.
  CALM = {MOVING: (136, 150, 164), STOPPED: (208, 172, 112), ONCOMING: (198, 120, 108)}
  PEARL = (236, 240, 243)
  GRAPHITE = (112, 124, 136)
  SOFT_TAIL = (226, 96, 86)
  SOFT_HEAD = (250, 238, 210)

  def _calm(self, obj):
    return self.PEARL if obj.lead else self.CALM[obj.motion]

  def _soft_lamp(self, obj):
    return self.SOFT_HEAD if obj.motion == ONCOMING else self.SOFT_TAIL

  @staticmethod
  def _quad(tl, tr, br, bl, color) -> None:
    rl.draw_triangle_fan([tl, bl, br, tr], 4, color)

  def _silhouette(self, x0, base, w, h, color, roof_color=None) -> tuple:
    """A rear view as one smooth form: a wide body, a narrower rounded roof, the shoulders filled so they read as one shape."""
    body = rl.Rectangle(x0, base - h * 0.60, w, h * 0.54)
    roof = rl.Rectangle(x0 + w * 0.15, base - h * 0.97, w * 0.70, h * 0.50)
    rl.draw_rectangle_rounded(roof, 0.8, 16, roof_color or color)
    self._quad(rl.Vector2(x0 + w * 0.17, body.y - h * 0.02), rl.Vector2(x0 + w * 0.83, body.y - h * 0.02),
               rl.Vector2(x0 + w * 0.97, body.y + h * 0.10), rl.Vector2(x0 + w * 0.03, body.y + h * 0.10), roof_color or color)
    rl.draw_rectangle_rounded(body, 0.55, 16, color)
    return body, roof

  def _underline(self, x0, base, w, h, a, rgb, k: float = 1.0) -> None:
    """A slim pill of light on the road under the car (the lead's or a state's marker)."""
    t = max(2.0, h * 0.05)
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.10, base + h * 0.02 - t * 0.6, w * 0.80, t * 2.2), 1.0, 12,
                              rl.Color(rgb[0], rgb[1], rgb[2], int(a * 0.22 * k)))
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.20, base + h * 0.02, w * 0.60, t), 1.0, 12, rl.Color(rgb[0], rgb[1], rgb[2], int(a * k)))

  def _style_silk(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Silk (pebble refined): one continuous silhouette in a muted colour, a faint glass band, a thin light line, a soft
    contact shadow. The lead is pearl with a slim mint line on the road under it instead of a glow."""
    tone, lamp = self._calm(obj), self._soft_lamp(obj)
    self._soft_shadow(x0, base, w, h, a)
    b, r = self._silhouette(x0, base, w, h, self._c(tone, a), self._c(tone, a, 0.93))
    rl.draw_rectangle_rounded(rl.Rectangle(r.x + w * 0.07, r.y + h * 0.08, r.width - w * 0.14, r.height * 0.46), 0.8, 12,
                              self._c(tone, int(a * 0.6), 0.6))
    rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * 0.05, b.y + h * 0.03, b.width - w * 0.10, b.height * 0.28), 1.0, 12,
                              rl.Color(255, 255, 255, int(a * 0.07)))  # light from above on the shoulders
    rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * 0.10, b.y + b.height * 0.42, b.width - w * 0.20, max(2.0, h * 0.035)), 1.0, 10,
                              rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.7)))
    if obj.lead:
      self._underline(x0, base, w, h, a, self.MINT)

  def _style_graphite(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Graphite: every car the same quiet graphite form, so the screen stays calm; only what matters is coloured: the lead is
    pearl with a mint line under it, a stopped car has a sand line under it, an oncoming one a clay line (and shows white
    headlights). Cars moving with us carry no marker at all."""
    tone = self.PEARL if obj.lead else self.GRAPHITE
    lamp = self._soft_lamp(obj)
    self._soft_shadow(x0, base, w, h, a)
    b, r = self._silhouette(x0, base, w, h, self._c(tone, a), self._c(tone, a, 0.92))
    rl.draw_rectangle_rounded(rl.Rectangle(r.x + w * 0.07, r.y + h * 0.08, r.width - w * 0.14, r.height * 0.46), 0.8, 12,
                              self._c(tone, int(a * 0.7), 0.55))
    rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * 0.10, b.y + b.height * 0.42, b.width - w * 0.20, max(2.0, h * 0.035)), 1.0, 10,
                              rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.6)))
    if obj.lead:
      self._underline(x0, base, w, h, a, self.MINT)
    elif obj.motion != MOVING:
      self._underline(x0, base, w, h, a, self.CALM[obj.motion], 0.9)

  BG = (18, 24, 30)

  def _frosted(self, rgb, k: float):
    """rgb seen through frosted glass over the dark road: mixed with the background, but opaque (no overlaps show)."""
    return tuple(int(self.BG[i] + (rgb[i] - self.BG[i]) * k) for i in range(3))

  def _style_frost(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Frost: frosted-glass silhouettes (the colour seen through glass, only 40 % strong) with a fine rim of light. Close
    cars stay light on the eye; the lead is solid pearl with a mint rim, the one bright thing on the road."""
    tone, lamp = self._calm(obj), self._soft_lamp(obj)
    fill = self._frosted(tone, 0.9 if obj.lead else 0.40)
    rim = self.MINT if obj.lead else self._frosted(tone, 0.85)
    thick = max(1.5, w * 0.018)
    roof = rl.Rectangle(x0 + w * 0.15, base - h * 0.97, w * 0.70, h * 0.50)
    rl.draw_rectangle_rounded_lines_ex(roof, 0.8, 16, thick, rl.Color(*rim, a))
    b, r = self._silhouette(x0, base, w, h, rl.Color(*fill, a), self._c(fill, a, 0.94))
    rl.draw_rectangle_rounded_lines_ex(b, 0.55, 16, thick, rl.Color(*rim, int(a * 0.8)))
    rl.draw_rectangle_rounded(rl.Rectangle(r.x + w * 0.07, r.y + h * 0.08, r.width - w * 0.14, r.height * 0.46), 0.8, 12,
                              self._c(fill, a, 0.7))
    rl.draw_rectangle_rounded(rl.Rectangle(b.x + w * 0.10, b.y + b.height * 0.42, b.width - w * 0.20, max(2.0, h * 0.035)), 1.0, 10,
                              rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.75)))
    if obj.lead:
      self._underline(x0, base, w, h, int(a * 0.7), self.MINT)

  def _style_wedge(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Wedge: a truer rear silhouette (the glasshouse tapers to a narrower roof, like a real car from behind), flat muted
    colour, a dark rear window, two slim lamps at the corners. Reads as a car even when tiny."""
    tone, lamp = self._calm(obj), self._soft_lamp(obj)
    self._soft_shadow(x0, base, w, h, a)
    col = self._c(tone, a)
    top, belt = base - h * 0.98, base - h * 0.56
    self._quad(rl.Vector2(x0 + w * 0.24, top), rl.Vector2(x0 + w * 0.76, top), rl.Vector2(x0 + w * 0.93, belt + h * 0.04),
               rl.Vector2(x0 + w * 0.07, belt + h * 0.04), self._c(tone, a, 0.92))
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.22, top - h * 0.01, w * 0.56, h * 0.08), 1.0, 10, self._c(tone, a, 0.92))  # round the roof
    g = h * 0.07
    self._quad(rl.Vector2(x0 + w * 0.28, top + g), rl.Vector2(x0 + w * 0.72, top + g), rl.Vector2(x0 + w * 0.84, belt - g * 0.2),
               rl.Vector2(x0 + w * 0.16, belt - g * 0.2), self._c(tone, a, 0.55))
    b = rl.Rectangle(x0, belt, w, h * 0.50)
    rl.draw_rectangle_rounded(b, 0.5, 16, col)
    lw, lh = w * 0.20, max(2.0, h * 0.06)
    for fx in (0.05, 0.75):
      rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * fx, b.y + b.height * 0.22, lw, lh), 1.0, 8, rl.Color(lamp[0], lamp[1], lamp[2], int(a * 0.85)))
    rl.draw_rectangle_rounded(rl.Rectangle(x0 + w * 0.06, b.y + b.height * 0.74, w * 0.88, b.height * 0.18), 1.0, 10, self._c(tone, a, 0.78))
    if obj.lead:
      self._underline(x0, base, w, h, a, self.MINT)

  # ------------------------------------------------------------------ image sets (selfdrive/assets/c3xl/vehicles/<set>/)
  # Light neutral art, tinted per state with the calm palette (raylib's tint multiplies). Front view for oncoming cars,
  # three-quarter views for close cars in the side lanes; the shadow and the lead's mint line are drawn shapes under it.
  IMG_W, IMG_H = 512, 412  # the art's canvas is the car's 1.8 x 1.45 m box seen from behind

  def _vehicle_texture(self, vset: str, view: str):
    cache = self.__dict__.setdefault("_vehicle_tex", {})
    key = (vset, view)
    if key not in cache:
      from openpilot.system.ui.lib.application import gui_app
      tex = gui_app.texture(f"c3xl/vehicles/{vset}/{view}.png", self.IMG_W, self.IMG_H)
      try:  # mipmaps keep the art clean when it is drawn a few pixels wide
        rl.gen_texture_mipmaps(tex)
        rl.set_texture_filter(tex, rl.TextureFilter.TEXTURE_FILTER_TRILINEAR)
      except Exception:
        pass
      cache[key] = tex
    return cache[key]

  @staticmethod
  def _view_for(obj) -> str:
    if obj.motion == ONCOMING:
      return "front"
    if obj.d < 25.0 and abs(obj.y) > 2.5:
      return "rear_left" if obj.y > 0 else "rear_right"
    return "rear"

  def _draw_image(self, vset, x0, base, w, h, a, obj, tint=None) -> None:
    self._soft_shadow(x0, base, w, h, a)
    tex = self._vehicle_texture(vset, self._view_for(obj))
    dh = w * self.IMG_H / self.IMG_W  # keep the art's aspect, bottom edge on the road
    tone = tint or self._calm(obj)
    rl.draw_texture_pro(tex, rl.Rectangle(0, 0, tex.width, tex.height), rl.Rectangle(x0, base - dh, w, dh), rl.Vector2(0, 0), 0.0,
                        rl.Color(tone[0], tone[1], tone[2], a))
    if obj.lead:
      self._underline(x0, base, w, h, a, self.MINT)

  def _style_img_porcelain(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Porcelain (image): a smooth, toy-like car softly lit from above, tinted by state."""
    self._draw_image("porcelain", x0, base, w, h, a, obj)

  def _style_img_ink(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Ink (image): a fine light line drawing over a faint fill, tinted by state; the lead is drawn in mint."""
    self._draw_image("ink", x0, base, w, h, a, obj, self.MINT if obj.lead else None)

  def _style_img_studio(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Studio (image): a modelled car (mirrors, glass reflection, light signatures, diffuser), tinted by state."""
    self._draw_image("studio", x0, base, w, h, a, obj)

  # pearl: after the owner's reference image. The art stays near pearl white (a light wash of the state colour); the light
  # bar is drawn on top in its own colour (red behind, warm white in front) and the lead sits on a soft mint underglow.
  PEARL_BARS = {"rear": (24, 156, 92, 4.2), "front": (30, 150, 88, 3.6), "rear_left": (22, 120, 92, 4.2), "rear_right": (60, 158, 92, 4.2)}
  BAR_TAIL = ((255, 200, 186), (238, 84, 72))  # core, glow
  BAR_HEAD = ((255, 248, 236), (255, 226, 180))

  def _underglow(self, x0, base, w, h, a, rgb) -> None:
    for k in (1.45, 1.3, 1.15, 1.0, 0.85, 0.7):  # many faint layers so the glow fades without visible steps
      sw, sh = w * k, h * 0.13 * k
      rl.draw_rectangle_rounded(rl.Rectangle(x0 + (w - sw) / 2, base - sh * 0.4, sw, sh), 1.0, 16, rl.Color(rgb[0], rgb[1], rgb[2], int(a * 0.095)))

  def _style_img_pearl(self, x0, base, w, h, body, lamp, a, obj) -> None:
    """Pearl (image): a soft pearl coupe after the owner's reference: one glowing light bar across the back, dark tyres
    under the body, a mint underglow under the lead. State is a light wash of colour over the pearl."""
    view = self._view_for(obj)
    tone = (255, 255, 255) if obj.lead else tuple(int(255 - (255 - c) * 0.6) for c in self.CALM[obj.motion])
    self._soft_shadow(x0, base, w, h, a)
    if obj.lead:
      self._underglow(x0, base, w, h, a, self.MINT)
    tex = self._vehicle_texture("pearl", view)
    dh = w * self.IMG_H / self.IMG_W
    rl.draw_texture_pro(tex, rl.Rectangle(0, 0, tex.width, tex.height), rl.Rectangle(x0, base - dh, w, dh), rl.Vector2(0, 0), 0.0,
                        rl.Color(tone[0], tone[1], tone[2], a))
    bx0, bx1, by, bt = self.PEARL_BARS[view]
    sx, sy = w / 180.0, dh / 145.0
    core, glow = self.BAR_HEAD if view == "front" else self.BAR_TAIL
    t = max(1.5, bt * sy)
    bar = rl.Rectangle(x0 + bx0 * sx, base - dh + by * sy - t / 2, (bx1 - bx0) * sx, t)
    for grow, alpha in ((3.2, 0.12), (1.9, 0.28)):
      rl.draw_rectangle_rounded(rl.Rectangle(bar.x - t * (grow - 1) * 0.6, bar.y - t * (grow - 1) / 2, bar.width + t * (grow - 1) * 1.2, t * grow),
                                1.0, 12, rl.Color(glow[0], glow[1], glow[2], int(a * alpha)))
    rl.draw_rectangle_rounded(bar, 1.0, 12, rl.Color(core[0], core[1], core[2], a))

  def close(self) -> None:
    self._sock = None
