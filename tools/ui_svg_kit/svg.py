# ruff: noqa: ISC002
"""Writes a raylib_nb recorder tree (fake/raylib_nb.py) as an SVG whose groups are the UI's widgets, named after them."""
import itertools
import math
import os
from html import escape

FONT_FAMILY = {
  "Inter-Regular": ("Inter", 400), "Inter-Medium": ("Inter", 500), "Inter-SemiBold": ("Inter", 600),
  "Inter-Bold": ("Inter", 700), "Inter-Light": ("Inter", 300), "Inter-ExtraBold": ("Inter", 800),
  "Inter-Black": ("Inter", 900), "Inter-Thin": ("Inter", 100), "Inter-ExtraLight": ("Inter", 200),
  "Audiowide-Regular": ("Audiowide", 400), "JetBrainsMono-Medium": ("JetBrains Mono", 500),
}


def _col(c):
  return f"rgb({c.r},{c.g},{c.b})", c.a / 255


def _num(v):
  return f"{v:.2f}".rstrip("0").rstrip(".")


class SvgWriter:
  def __init__(self, rl, width, height, font_scale):
    self.rl, self.w, self.h, self.font_scale = rl, width, height, font_scale
    self.defs, self.ids = [], itertools.count()
    self.clips = {}
    self.images = {}

  def _clip(self, clip):
    if clip is None:
      return ""
    if clip not in self.clips:
      cid = f"clip{next(self.ids)}"
      x, y, w, h = clip
      self.defs.append(f'<clipPath id="{cid}"><rect x="{_num(x)}" y="{_num(y)}" width="{_num(w)}" height="{_num(h)}"/></clipPath>')
      self.clips[clip] = cid
    return f' clip-path="url(#{self.clips[clip]})"'

  def _paint(self, op, attr="fill"):
    out = ""
    if "fill" in op:
      c, a = _col(op["fill"])
      out += f' fill="{c}"' + (f' fill-opacity="{_num(a)}"' if a < 1 else "")
    elif "grad" in op:
      kind, c1, c2 = op["grad"]
      gid = f"grad{next(self.ids)}"
      (s1, a1), (s2, a2) = _col(c1), _col(c2)
      stops = (f'<stop offset="0" stop-color="{s1}" stop-opacity="{_num(a1)}"/>'
               f'<stop offset="1" stop-color="{s2}" stop-opacity="{_num(a2)}"/>')
      if kind == "r":
        self.defs.append(f'<radialGradient id="{gid}">{stops}</radialGradient>')
      else:
        x2, y2 = ("1", "0") if kind == "h" else ("0", "1")
        self.defs.append(f'<linearGradient id="{gid}" x1="0" y1="0" x2="{x2}" y2="{y2}">{stops}</linearGradient>')
      out += f' fill="url(#{gid})"'
    else:
      out += ' fill="none"'
    if "stroke" in op:
      c, a = _col(op["stroke"])
      out += f' stroke="{c}" stroke-width="{_num(op["sw"])}"' + (f' stroke-opacity="{_num(a)}"' if a < 1 else "")
    return out

  @staticmethod
  def _transform(op):
    sx, sy, tx, ty = op["m"]
    if (sx, sy, tx, ty) == (1.0, 1.0, 0.0, 0.0):
      return ""
    return f' transform="matrix({_num(sx)} 0 0 {_num(sy)} {_num(tx)} {_num(ty)})"'

  def _op(self, op, name):
    k = op["kind"]
    attrs = self._clip(op["clip"]) + self._transform(op)
    if k == "rect":
      if op["w"] <= 0 or op["h"] <= 0:
        return ""
      r = f' rx="{_num(op["r"])}"' if op.get("r") else ""
      label = op.get("label", name)
      return (f'<rect id="{escape(label)}" x="{_num(op["x"])}" y="{_num(op["y"])}" width="{_num(op["w"])}" '
              f'height="{_num(op["h"])}"{r}{self._paint(op)}{attrs}/>')
    if k == "circle":
      return (f'<circle id="{escape(name)}" cx="{_num(op["cx"])}" cy="{_num(op["cy"])}" r="{_num(op["rad"])}"'
              f'{self._paint(op)}{attrs}/>')
    if k == "poly":
      pts = " ".join(f"{_num(x)},{_num(y)}" for x, y in op["pts"])
      tag = "polygon" if op.get("closed") else "polyline"
      cap = "" if op.get("closed") else ' stroke-linecap="round" stroke-linejoin="round"'
      return f'<{tag} id="{escape(name)}" points="{pts}"{self._paint(op)}{cap}{attrs}/>'
    if k == "ring":
      return self._ring(op, name, attrs)
    if k == "text":
      return self._text(op, attrs)
    if k == "image":
      return self._image(op, name, attrs)
    return ""

  def _ring(self, op, name, attrs):
    cx, cy, r1, r2, a0, a1 = op["cx"], op["cy"], op["r1"], op["r2"], op["a0"], op["a1"]
    if abs(a1 - a0) >= 360:
      d = (f"M{_num(cx + r2)},{_num(cy)} A{_num(r2)},{_num(r2)} 0 1 1 {_num(cx - r2)},{_num(cy)} "
           f"A{_num(r2)},{_num(r2)} 0 1 1 {_num(cx + r2)},{_num(cy)} Z")
      if r1 > 0:
        d += (f" M{_num(cx + r1)},{_num(cy)} A{_num(r1)},{_num(r1)} 0 1 0 {_num(cx - r1)},{_num(cy)} "
              f"A{_num(r1)},{_num(r1)} 0 1 0 {_num(cx + r1)},{_num(cy)} Z")
    else:
      def p(r, a):
        return cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
      large = 1 if abs(a1 - a0) > 180 else 0
      sweep = 1 if a1 > a0 else 0
      (x0, y0), (x1, y1) = p(r2, a0), p(r2, a1)
      (x2, y2), (x3, y3) = p(r1, a1), p(r1, a0)
      d = (f"M{_num(x0)},{_num(y0)} A{_num(r2)},{_num(r2)} 0 {large} {sweep} {_num(x1)},{_num(y1)} "
           f"L{_num(x2)},{_num(y2)} A{_num(r1)},{_num(r1)} 0 {large} {1 - sweep} {_num(x3)},{_num(y3)} Z")
    return f'<path id="{escape(name)}" d="{d}"{self._paint(op)} fill-rule="evenodd"{attrs}/>'

  def _text(self, op, attrs):
    rl = self.rl
    path = op["font"]
    stem = os.path.splitext(os.path.basename(path))[0]
    family, weight = FONT_FAMILY.get(stem, ("Inter", 400))
    em = op["size"] * rl.em_ratio(path)
    asc, _ = rl.pil_font(path, em).getmetrics()
    c, a = _col(op["fill"])
    ls = f' letter-spacing="{_num(op["spacing"])}"' if op.get("spacing") else ""
    rot = f' transform="rotate({_num(op["rot"])} {_num(op["rx"])} {_num(op["ry"])})"' if op.get("rot") else ""
    lines = op["text"].split("\n")
    out = []
    for i, line in enumerate(lines):
      if not line.strip():
        continue
      y = op["y"] + asc + i * op["size"]
      out.append(f'<text id="{escape(line[:60])}" x="{_num(op["x"])}" y="{_num(y)}" font-family="{family}" '
                 f'font-weight="{weight}" font-size="{_num(em)}" fill="{c}"'
                 + (f' fill-opacity="{_num(a)}"' if a < 1 else "")
                 + f'{ls}{rot}{attrs} xml:space="preserve">{escape(line)}</text>')
    return "".join(out)

  def _image(self, op, name, attrs):
    tex = op["tex"]
    key = (tex.id, op["src"], tuple(op["tint"]))
    if key not in self.images:
      iid = f"img{next(self.ids)}"
      uri = self.rl.png_data_uri(tex, op["src"], op["tint"])
      self.images[key] = (iid, uri)
    iid, uri = self.images[key]
    label = os.path.splitext(os.path.basename(tex.path))[0] if tex.path else name
    rot = f' transform="rotate({_num(op["rot"])} {_num(op["rx"])} {_num(op["ry"])})"' if op.get("rot") else ""
    return (f'<image id="{escape(label)}" x="{_num(op["x"])}" y="{_num(op["y"])}" width="{_num(op["w"])}" '
            f'height="{_num(op["h"])}" preserveAspectRatio="none" href="{uri}"{rot}{attrs}/>')

  def _group(self, g, depth=0):
    parts = []
    for ch in g["children"]:
      if "kind" in ch:
        s = self._op(ch, g["name"])
        if s:
          parts.append(s)
      else:
        inner = self._group(ch, depth + 1)
        if inner:
          parts.append(inner)
    if not parts:
      return ""
    if depth == 0:
      return "\n".join(parts)
    return f'<g id="{escape(g["name"])}">' + "\n".join(parts) + "</g>"

  def write(self, root, title):
    body = self._group(root)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}">\n<title>{escape(title)}</title>\n<defs>{"".join(self.defs)}</defs>\n'
            f'<g id="{escape(title)}">\n{body}\n</g>\n</svg>\n')
