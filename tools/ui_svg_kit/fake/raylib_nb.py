"""
A recording stand-in for raylib_nb: the real UI code runs unchanged, and every draw call becomes an SVG element.
Only for tools/ui_svg_kit (design export), never on the device.
"""
import base64
import colorsys
import io
import math
import sys
from dataclasses import dataclass, field

from PIL import Image as PILImage, ImageFont

W, H = 2160, 1080


# ---------------------------------------------------------------- value types

@dataclass
class Color:
  r: int = 0
  g: int = 0
  b: int = 0
  a: int = 255

  def __iter__(self):
    return iter((self.r, self.g, self.b, self.a))


@dataclass
class Vector2:
  x: float = 0.0
  y: float = 0.0


@dataclass
class Vector3:
  x: float = 0.0
  y: float = 0.0
  z: float = 0.0


@dataclass
class Rectangle:
  x: float = 0.0
  y: float = 0.0
  width: float = 0.0
  height: float = 0.0


_tex_ids = iter(range(1, 10**9))


@dataclass
class Image:
  width: int = 0
  height: int = 0
  mipmaps: int = 1
  format: int = 7
  data: object = None
  img: object = None  # PIL image
  path: str = ""


@dataclass
class Texture:
  id: int = 0
  width: int = 0
  height: int = 0
  mipmaps: int = 1
  format: int = 7
  img: object = None
  path: str = ""


Texture2D = Texture


@dataclass
class RenderTexture:
  id: int = 0
  texture: Texture = field(default_factory=Texture)
  depth: Texture = field(default_factory=Texture)


@dataclass
class Font:
  baseSize: int = 200
  glyphCount: int = 0
  glyphPadding: int = 0
  texture: Texture = field(default_factory=Texture)
  recs: object = None
  glyphs: object = None
  path: str = ""


@dataclass
class Shader:
  id: int = 0
  locs: object = None


class _Enum:
  def __init__(self, name):
    self._name = name

  def __getattr__(self, item):
    if item.startswith("__"):
      raise AttributeError(item)
    return abs(hash(item)) % 100000


for _n in ("TextureFilter", "TextureWrap", "TraceLogLevel", "ConfigFlags", "MouseButton", "KeyboardKey", "PixelFormat",
           "BlendMode", "ShaderUniformDataType", "GamepadButton", "MouseCursor", "Gesture"):
  setattr(sys.modules[__name__], _n, _Enum(_n))

WHITE, BLACK, BLANK = Color(255, 255, 255, 255), Color(0, 0, 0, 255), Color(0, 0, 0, 0)
RED, GREEN, BLUE = Color(230, 41, 55, 255), Color(0, 228, 48, 255), Color(0, 121, 241, 255)
GRAY, LIGHTGRAY, DARKGRAY = Color(130, 130, 130, 255), Color(200, 200, 200, 255), Color(80, 80, 80, 255)
GOLD, PURPLE, YELLOW, ORANGE = Color(255, 203, 0, 255), Color(200, 122, 255, 255), Color(253, 249, 0, 255), Color(255, 161, 0, 255)
SKYBLUE, DARKBLUE, MAROON, LIME = Color(102, 191, 255, 255), Color(0, 82, 172, 255), Color(190, 33, 55, 255), Color(0, 158, 47, 255)


class _Cpu:
  def __getattr__(self, item):
    return _noop


cpu = _Cpu()
ffi = _Cpu()


def _noop(*args, **kwargs):
  return 0


# ---------------------------------------------------------------- recorder

class Recorder:
  def __init__(self):
    self.reset()

  def reset(self):
    self.root = {"name": "screen", "children": []}
    self.stack = [self.root]
    self.clip = []
    self.matrix = [(1.0, 1.0, 0.0, 0.0)]
    self.target = None
    self.counts = {}

  def push(self, name):
    g = {"name": name, "children": []}
    self.stack[-1]["children"].append(g)
    self.stack.append(g)

  def pop(self):
    g = self.stack.pop()
    if not g["children"]:
      self.stack[-1]["children"].remove(g)

  def add(self, kind, **kw):
    if self.target is not None:
      return  # drawn into an offscreen texture: not part of the screen
    kw["clip"] = self.clip[-1] if self.clip else None
    kw["m"] = self.matrix[-1]
    self.stack[-1]["children"].append({"kind": kind, **kw})


REC = Recorder()


def _c(color):
  return color if isinstance(color, Color) else Color(*color)


# ---------------------------------------------------------------- window / timing / input (static frame)

FRAME_TIME = 1000.0


def get_time():
  return FRAME_TIME


def get_frame_time():
  return 1 / 60


def get_fps():
  return 60


def get_screen_width():
  return W


def get_screen_height():
  return H


get_render_width, get_render_height = get_screen_width, get_screen_height


def get_monitor_width(*a):
  return W


def get_monitor_height(*a):
  return H


def is_window_ready():
  return True


def window_should_close():
  return False


def get_mouse_position():
  return Vector2(-100, -100)


def get_touch_position(*a):
  return Vector2(-100, -100)


def get_mouse_wheel_move():
  return 0.0


def get_mouse_wheel_move_v():
  return Vector2(0, 0)


def is_mouse_button_down(*a):
  return False


is_mouse_button_pressed = is_mouse_button_released = is_mouse_button_up = is_mouse_button_down
is_key_down = is_key_pressed = is_key_released = is_key_pressed_repeat = is_mouse_button_down


def get_key_pressed():
  return 0


def get_char_pressed():
  return 0


def get_touch_point_count():
  return 0


def check_collision_point_rec(p, r):
  return r.x <= p.x <= r.x + r.width and r.y <= p.y <= r.y + r.height


def check_collision_recs(a, b):
  return a.x < b.x + b.width and a.x + a.width > b.x and a.y < b.y + b.height and a.y + a.height > b.y


def get_collision_rec(a, b):
  x1, y1 = max(a.x, b.x), max(a.y, b.y)
  x2, y2 = min(a.x + a.width, b.x + b.width), min(a.y + a.height, b.y + b.height)
  return Rectangle(x1, y1, max(0, x2 - x1), max(0, y2 - y1))


# ---------------------------------------------------------------- colors

def fade(color, alpha):
  c = _c(color)
  return Color(c.r, c.g, c.b, int(255 * max(0.0, min(1.0, alpha))))


color_alpha = fade


def color_from_hsv(h, s, v):
  r, g, b = colorsys.hsv_to_rgb((h % 360) / 360, s, v)
  return Color(int(r * 255), int(g * 255), int(b * 255), 255)


def color_to_hsv(color):
  c = _c(color)
  h, s, v = colorsys.rgb_to_hsv(c.r / 255, c.g / 255, c.b / 255)
  return Vector3(h * 360, s, v)


def color_lerp(a, b, t):
  a, b = _c(a), _c(b)
  return Color(*(int(x + (y - x) * t) for x, y in zip(a, b, strict=True)))


def color_brightness(color, factor):
  c = _c(color)
  f = 1 + factor
  return Color(min(255, int(c.r * f)), min(255, int(c.g * f)), min(255, int(c.b * f)), c.a)


# ---------------------------------------------------------------- images / textures / fonts

def load_image(path):
  img = PILImage.open(path).convert("RGBA")
  return Image(img.width, img.height, img=img, path=path)


def gen_image_color(w, h, color):
  c = _c(color)
  img = PILImage.new("RGBA", (int(w), int(h)), tuple(c))
  return Image(int(w), int(h), img=img)


def image_resize(image, w, h):
  image.img = image.img.resize((int(w), int(h)), PILImage.LANCZOS)
  image.width, image.height = int(w), int(h)


def image_flip_horizontal(image):
  image.img = image.img.transpose(PILImage.FLIP_LEFT_RIGHT)


def image_alpha_premultiply(image):
  pass


def load_texture_from_image(image):
  return Texture(next(_tex_ids), image.width, image.height, img=image.img, path=image.path)


def load_texture(path):
  return load_texture_from_image(load_image(path))


def load_render_texture(w, h):
  return RenderTexture(next(_tex_ids), Texture(next(_tex_ids), int(w), int(h)))


def unload_texture(*a):
  pass


unload_image = unload_font = unload_render_texture = unload_shader = set_texture_filter = set_texture_wrap = unload_texture
update_texture = gen_texture_mipmaps = unload_texture


def load_image_from_memory(ext, data, size):
  img = PILImage.open(io.BytesIO(bytes(data))).convert("RGBA")
  return Image(img.width, img.height, img=img)


def load_font_ex(path, size, codepoints=None, count=0):
  return Font(int(size), texture=Texture(next(_tex_ids)), path=path)


def load_font(path):
  return load_font_ex(path, 32)


def get_font_default():
  import os
  return Font(200, texture=Texture(next(_tex_ids)),
              path=os.path.join(os.path.dirname(__file__), "../../../openpilot/selfdrive/assets/fonts/Inter-Regular.ttf"))


_pil_fonts = {}
_em_ratio = {}


def em_ratio(path):
  """raylib font size = ascent+descent in px; SVG/PIL font size = em. Returns em per raylib size unit."""
  if path not in _em_ratio:
    f = ImageFont.truetype(path, 1000)
    asc, desc = f.getmetrics()
    _em_ratio[path] = 1000 / (asc + desc)
  return _em_ratio[path]


def pil_font(path, em):
  key = (path, round(em * 4) / 4)
  if key not in _pil_fonts:
    _pil_fonts[key] = ImageFont.truetype(path, max(1, round(em * 4) / 4))
  return _pil_fonts[key]


def measure_text_ex(font, text, size, spacing):
  lines = str(text).split("\n")
  em = size * em_ratio(font.path)
  f = pil_font(font.path, em)
  w = max((f.getlength(line) + spacing * max(0, len(line) - 1)) for line in lines) if lines else 0
  return Vector2(w, size * len(lines))


def measure_text(text, size):
  return int(measure_text_ex(get_font_default(), text, size, 1).x)


# ---------------------------------------------------------------- draw state

def begin_drawing():
  pass


def end_drawing():
  pass


def clear_background(color):
  REC.add("rect", x=0, y=0, w=W, h=sys.modules[__name__].H, r=0, fill=_c(color), label="background")


def begin_scissor_mode(x, y, w, h):
  REC.clip.append((x, y, w, h))


def end_scissor_mode():
  if REC.clip:
    REC.clip.pop()


def begin_texture_mode(rt):
  REC.target = rt


def end_texture_mode():
  REC.target = None


def begin_shader_mode(*a):
  pass


end_shader_mode = begin_blend_mode = end_blend_mode = begin_shader_mode


def rl_push_matrix():
  REC.matrix.append(REC.matrix[-1])


def rl_pop_matrix():
  if len(REC.matrix) > 1:
    REC.matrix.pop()


def rl_translatef(x, y, z=0):
  sx, sy, tx, ty = REC.matrix[-1]
  REC.matrix[-1] = (sx, sy, tx + x * sx, ty + y * sy)


def rl_scalef(x, y, z=1):
  sx, sy, tx, ty = REC.matrix[-1]
  REC.matrix[-1] = (sx * x, sy * y, tx, ty)


# ---------------------------------------------------------------- shapes

def draw_rectangle(x, y, w, h, color):
  REC.add("rect", x=x, y=y, w=w, h=h, r=0, fill=_c(color))


def draw_rectangle_rec(rec, color):
  draw_rectangle(rec.x, rec.y, rec.width, rec.height, color)


def draw_rectangle_v(pos, size, color):
  draw_rectangle(pos.x, pos.y, size.x, size.y, color)


def draw_rectangle_pro(rec, origin, rotation, color):
  draw_rectangle(rec.x - origin.x, rec.y - origin.y, rec.width, rec.height, color)


def _radius(rec, roundness):
  return max(0.0, min(1.0, roundness)) * min(rec.width, rec.height) / 2


def draw_rectangle_rounded(rec, roundness, segments, color):
  REC.add("rect", x=rec.x, y=rec.y, w=rec.width, h=rec.height, r=_radius(rec, roundness), fill=_c(color))


def draw_rectangle_rounded_lines_ex(rec, roundness, segments, thick, color):
  REC.add("rect", x=rec.x - thick / 2, y=rec.y - thick / 2, w=rec.width + thick, h=rec.height + thick,
          r=_radius(rec, roundness) + thick / 2, stroke=_c(color), sw=thick)


def draw_rectangle_rounded_lines(rec, roundness, segments, color):
  draw_rectangle_rounded_lines_ex(rec, roundness, segments, 1, color)


def draw_rectangle_lines_ex(rec, thick, color):
  REC.add("rect", x=rec.x + thick / 2, y=rec.y + thick / 2, w=rec.width - thick, h=rec.height - thick, r=0,
          stroke=_c(color), sw=thick)


def draw_rectangle_lines(x, y, w, h, color):
  draw_rectangle_lines_ex(Rectangle(x, y, w, h), 1, color)


def draw_rectangle_gradient_h(x, y, w, h, left, right):
  REC.add("rect", x=x, y=y, w=w, h=h, r=0, grad=("h", _c(left), _c(right)))


def draw_rectangle_gradient_v(x, y, w, h, top, bottom):
  REC.add("rect", x=x, y=y, w=w, h=h, r=0, grad=("v", _c(top), _c(bottom)))


def draw_rectangle_gradient_ex(rec, tl, bl, tr, br):
  REC.add("rect", x=rec.x, y=rec.y, w=rec.width, h=rec.height, r=0, grad=("h", _c(tl), _c(tr)))


def draw_circle(cx, cy, radius, color):
  REC.add("circle", cx=cx, cy=cy, rad=radius, fill=_c(color))


def draw_circle_v(center, radius, color):
  draw_circle(center.x, center.y, radius, color)


def draw_circle_lines(cx, cy, radius, color):
  REC.add("circle", cx=cx, cy=cy, rad=radius, stroke=_c(color), sw=1)


def draw_circle_gradient(cx, cy, radius, inner, outer):
  REC.add("circle", cx=cx, cy=cy, rad=radius, grad=("r", _c(inner), _c(outer)))


def draw_ring(center, inner, outer, start, end, segments, color):
  REC.add("ring", cx=center.x, cy=center.y, r1=inner, r2=outer, a0=start, a1=end, fill=_c(color))


def draw_circle_sector(center, radius, start, end, segments, color):
  draw_ring(center, 0, radius, start, end, segments, color)


def draw_line(x1, y1, x2, y2, color):
  REC.add("poly", pts=[(x1, y1), (x2, y2)], stroke=_c(color), sw=1, closed=False)


def draw_line_v(a, b, color):
  draw_line(a.x, a.y, b.x, b.y, color)


def draw_line_ex(a, b, thick, color):
  REC.add("poly", pts=[(a.x, a.y), (b.x, b.y)], stroke=_c(color), sw=thick, closed=False)


def _pts(points, count=None):
  pts = list(points)[:count] if count else list(points)
  return [(p.x, p.y) if hasattr(p, "x") else (p[0], p[1]) for p in pts]


def draw_spline_linear(points, count, thick, color):
  REC.add("poly", pts=_pts(points, count), stroke=_c(color), sw=thick, closed=False)


def draw_line_strip(points, count, color):
  REC.add("poly", pts=_pts(points, count), stroke=_c(color), sw=1, closed=False)


def draw_triangle_fan(points, count, color):
  REC.add("poly", pts=_pts(points, count), fill=_c(color), closed=True)


def draw_triangle_strip(points, count, color):
  REC.add("poly", pts=_pts(points, count), fill=_c(color), closed=True)


def draw_triangle(a, b, c, color):
  REC.add("poly", pts=_pts([a, b, c]), fill=_c(color), closed=True)


def draw_poly(center, sides, radius, rotation, color):
  pts = [(center.x + radius * math.cos(math.radians(rotation + 360 * i / sides)),
          center.y + radius * math.sin(math.radians(rotation + 360 * i / sides))) for i in range(sides)]
  REC.add("poly", pts=pts, fill=_c(color), closed=True)


# ---------------------------------------------------------------- text

def draw_text_ex(font, text, pos, size, spacing, tint):
  REC.add("text", font=font.path, text=str(text), x=pos.x, y=pos.y, size=size, spacing=spacing, fill=_c(tint))


def draw_text_pro(font, text, pos, origin, rotation, size, spacing, tint):
  REC.add("text", font=font.path, text=str(text), x=pos.x - origin.x, y=pos.y - origin.y, size=size, spacing=spacing,
          fill=_c(tint), rot=rotation, rx=pos.x, ry=pos.y)


def draw_text(text, x, y, size, color):
  draw_text_ex(get_font_default(), text, Vector2(x, y), size, 1, color)


def draw_text_codepoint(font, cp, pos, size, tint):
  draw_text_ex(font, chr(cp), pos, size, 0, tint)


# ---------------------------------------------------------------- textures

def draw_texture_pro(tex, src, dst, origin, rotation, tint):
  if tex.img is None:  # camera / offscreen texture: placeholder box
    REC.add("rect", x=dst.x - origin.x, y=dst.y - origin.y, w=dst.width, h=dst.height, r=0, fill=Color(40, 40, 40, 255),
            label="camera")
    return
  REC.add("image", tex=tex, src=(src.x, src.y, src.width, src.height), x=dst.x - origin.x, y=dst.y - origin.y,
          w=dst.width, h=dst.height, rot=rotation, rx=dst.x, ry=dst.y, tint=_c(tint))


def draw_texture_ex(tex, pos, rotation, scale, tint):
  w, h = tex.width * scale, tex.height * scale
  draw_texture_pro(tex, Rectangle(0, 0, tex.width, tex.height), Rectangle(pos.x, pos.y, w, h), Vector2(0, 0), rotation, tint)


def draw_texture_v(tex, pos, tint):
  draw_texture_ex(tex, pos, 0, 1, tint)


def draw_texture(tex, x, y, tint):
  draw_texture_ex(tex, Vector2(x, y), 0, 1, tint)


def draw_texture_rec(tex, src, pos, tint):
  draw_texture_pro(tex, src, Rectangle(pos.x, pos.y, abs(src.width), abs(src.height)), Vector2(0, 0), 0, tint)


def draw_texture_n_patch(tex, info, dst, origin, rotation, tint):
  draw_texture_pro(tex, Rectangle(0, 0, tex.width, tex.height), dst, origin, rotation, tint)


def __getattr__(name):
  if name.startswith("__"):
    raise AttributeError(name)
  if name.isupper() or name.startswith(("KEY_", "FLAG_", "LOG_", "MOUSE_", "TEXTURE_", "PIXELFORMAT_")):
    return abs(hash(name)) % 100000
  return _noop


def png_data_uri(tex, src, tint):
  img = tex.img
  x, y, w, h = src
  if (x, y, abs(w), abs(h)) != (0, 0, img.width, img.height):
    img = img.crop((int(x), int(y), int(x + abs(w)), int(y + abs(h))))
  if w < 0:
    img = img.transpose(PILImage.FLIP_LEFT_RIGHT)
  if tuple(tint) != (255, 255, 255, 255):
    r, g, b, a = img.split()
    t = tint
    r = r.point(lambda v: v * t.r // 255)
    g = g.point(lambda v: v * t.g // 255)
    b = b.point(lambda v: v * t.b // 255)
    a = a.point(lambda v: v * t.a // 255)
    img = PILImage.merge("RGBA", (r, g, b, a))
  buf = io.BytesIO()
  img.save(buf, "PNG", optimize=True)
  return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
