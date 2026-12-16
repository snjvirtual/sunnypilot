# ruff: noqa
"""Writes the C3XL vehicle image sets (Road Camera View "Off") as SVG sources:
openpilot/selfdrive/assets/c3xl/vehicles/<set>/{rear,front,rear_left,rear_right}.svg

The canvas is the car's box seen from behind, 1.8 m x 1.45 m (viewBox 180 x 145, bottom edge = road), so the renderer can
stretch the image to the projected w x h. The art is light neutral grey/white: raylib's tint multiplies it with the state
colour. rear_left = a car in the lane to our left (its rear and right flank show); rear_right is its mirror image.

  python3 tools/ui_svg_kit/vehicle_images.py         # then make the PNGs (512 px wide, transparent), see README
"""
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "openpilot/selfdrive/assets/c3xl/vehicles"

HEAD = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 145" width="512" height="412">\n'
DEFS = """<defs>
 <linearGradient id="body" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F7F9FA"/><stop offset="1" stop-color="#D5DBE0"/></linearGradient>
 <linearGradient id="roof" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F2F4F6"/><stop offset="1" stop-color="#E2E6EA"/></linearGradient>
 <linearGradient id="flank" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#E4E8EC"/><stop offset="1" stop-color="#BFC6CD"/></linearGradient>
 <linearGradient id="glass" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#A3ACB5"/><stop offset="1" stop-color="#7C8690"/></linearGradient>
 <linearGradient id="refl" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#FFFFFF" stop-opacity="0.45"/><stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/></linearGradient>
</defs>
"""
TYRE = "#565D66"


def wrap(body: str, mirror: bool = False) -> str:
  inner = f'<g transform="translate(180 0) scale(-1 1)">\n{body}</g>\n' if mirror else body
  return HEAD + DEFS + inner + "</svg>\n"


# ---------------------------------------------------------------- shapes shared by the sets (rear / front / three-quarter)
GH_REAR = "M34 78 C38 42 52 22 70 20 L110 20 C128 22 142 42 146 78 Z"
GLASS_REAR = "M46 72 C50 47 60 33 74 32 L106 32 C120 33 130 47 134 72 Z"
GLASS_FRONT = "M40 74 C44 46 56 30 72 28 L108 28 C124 30 136 46 140 74 Z"
Q_BODY_REAR = "M4 98 Q4 76 24 76 L108 76 Q128 76 128 98 L128 120 Q128 136 112 136 L20 136 Q4 136 4 120 Z"
Q_FLANK = "M96 24 L134 23 Q144 24 154 42 L169 66 Q177 70 177 79 L176 126 Q176 132 169 132 L110 136 Z"
Q_GH = "M24 80 C28 46 40 26 56 24 L90 24 C104 26 114 46 120 80 Z"
Q_GLASS = "M34 74 C38 50 46 36 60 35 L86 35 C98 36 106 50 110 74 Z"
Q_SIDEGLASS = "M115 32 L133 30 Q140 31 147 44 L160 67 L122 74 Z"
GH_OPEN = "M35 75 C38 42 52 22 70 20 L110 20 C128 22 142 42 145 75"


def porcelain(view: str) -> str:
  """Porcelain: a smooth, almost toy-like form; soft light from above, few details."""
  if view == "rear_left":
    return f"""<rect x="12" y="124" width="22" height="21" rx="5" fill="{TYRE}"/><rect x="98" y="124" width="22" height="21" rx="5" fill="{TYRE}"/>
<ellipse cx="154" cy="131" rx="9" ry="12" fill="{TYRE}"/>
<path d="{Q_FLANK}" fill="url(#flank)"/><path d="{Q_SIDEGLASS}" fill="url(#glass)" opacity="0.9"/>
<path d="M126 104 Q150 101 175 99" fill="none" stroke="#B3BBC3" stroke-width="1"/>
<path d="{Q_GH}" fill="url(#roof)"/><path d="{Q_BODY_REAR}" fill="url(#body)"/>
<path d="{Q_GLASS}" fill="url(#glass)"/><path d="M40 70 C43 52 50 40 60 39 L70 39 L48 70 Z" fill="url(#refl)"/>
<rect x="10" y="80" width="112" height="5" rx="2.5" fill="#FFFFFF" opacity="0.6"/>
<rect x="9" y="90" width="28" height="9" rx="4.5" fill="#FFFFFF" stroke="#BAC2CA" stroke-width="1"/><rect x="95" y="90" width="28" height="9" rx="4.5" fill="#FFFFFF" stroke="#BAC2CA" stroke-width="1"/>
<path d="M129 90 L142 88 L142 94 L129 96 Z" fill="#FFFFFF" stroke="#BAC2CA" stroke-width="1"/>
<rect x="12" y="120" width="108" height="10" rx="5" fill="#C9CFD5"/>
"""
  glass = GLASS_FRONT if view == "front" else GLASS_REAR
  s = f"""<rect x="14" y="124" width="26" height="21" rx="5" fill="{TYRE}"/><rect x="140" y="124" width="26" height="21" rx="5" fill="{TYRE}"/>
<path d="{GH_REAR}" fill="url(#roof)"/><rect x="4" y="74" width="172" height="62" rx="21" fill="url(#body)"/>
<path d="{glass}" fill="url(#glass)"/><path d="M52 68 C55 50 62 40 72 38 L84 38 L60 68 Z" fill="url(#refl)"/>
<rect x="12" y="78" width="156" height="5" rx="2.5" fill="#FFFFFF" opacity="0.6"/>
"""
  if view == "front":
    s += """<path d="M14 90 L52 87 Q55 87 55 90 L54 94 L17 98 Q13 98 13 94 Z" fill="#FFFFFF" stroke="#B4BCC4" stroke-width="1"/>
<path d="M166 90 L128 87 Q125 87 125 90 L126 94 L163 98 Q167 98 167 94 Z" fill="#FFFFFF" stroke="#B4BCC4" stroke-width="1"/>
<rect x="62" y="104" width="56" height="11" rx="5.5" fill="#AEB6BE"/><rect x="30" y="121" width="120" height="8" rx="4" fill="#C4CAD0"/>
"""
  else:
    s += """<rect x="12" y="88" width="34" height="10" rx="5" fill="#FFFFFF" stroke="#BAC2CA" stroke-width="1"/>
<rect x="134" y="88" width="34" height="10" rx="5" fill="#FFFFFF" stroke="#BAC2CA" stroke-width="1"/>
<rect x="46" y="91" width="88" height="3" rx="1.5" fill="#FFFFFF" opacity="0.9"/>
<rect x="14" y="120" width="152" height="10" rx="5" fill="#C9CFD5"/>
"""
  return s


def ink(view: str) -> str:
  """Ink: a fine light line drawing over a faint fill: the silhouette as a sketch."""
  st = 'fill="none" stroke="#FFFFFF" stroke-width="3.2" stroke-linejoin="round"'
  fill = 'fill="#FFFFFF" fill-opacity="0.16"'
  if view == "rear_left":
    return f"""<path d="{Q_GH}" {fill}/><path d="{Q_FLANK}" fill="#FFFFFF" fill-opacity="0.10"/><path d="{Q_BODY_REAR}" {fill}/>
<path d="M104 24 L134 23 Q144 24 154 42 L169 66 Q177 70 177 79 L176 126 Q176 132 169 132 L128 135" {st} stroke-opacity="0.7"/>
<path d="M120 31 L133 30 Q140 31 147 44 L160 67 L124 73" {st} stroke-opacity="0.5"/>
<path d="M25 77 C28 46 40 26 56 24 L90 24 C104 26 114 46 119 77" {st}/>
<path d="{Q_BODY_REAR}" {st}/><path d="{Q_GLASS}" {st} stroke-opacity="0.75"/>
<rect x="11" y="91" width="26" height="6" rx="3" fill="#FFFFFF"/><rect x="95" y="91" width="26" height="6" rx="3" fill="#FFFFFF"/>
<path d="M14 136 L14 142 M34 136 L34 142 M100 136 L100 142 M120 136 L120 142" {st} stroke-opacity="0.6"/>
"""
  glass = GLASS_FRONT if view == "front" else GLASS_REAR
  s = f"""<path d="{GH_REAR}" {fill}/><rect x="4" y="74" width="172" height="62" rx="21" {fill}/>
<path d="{GH_OPEN}" {st}/><rect x="4" y="74" width="172" height="62" rx="21" {st}/><path d="{glass}" {st} stroke-opacity="0.75"/>
<path d="M18 136 L18 142 M38 136 L38 142 M142 136 L142 142 M162 136 L162 142" {st} stroke-opacity="0.6"/>
"""
  if view == "front":
    s += """<path d="M16 92 L52 89 L52 94 L17 97 Z" fill="#FFFFFF"/><path d="M164 92 L128 89 L128 94 L163 97 Z" fill="#FFFFFF"/>
<rect x="62" y="105" width="56" height="9" rx="4.5" fill="none" stroke="#FFFFFF" stroke-width="2.4" stroke-opacity="0.75"/>
"""
  else:
    s += """<rect x="14" y="90" width="150" height="4" rx="2" fill="#FFFFFF" opacity="0.55"/>
<rect x="13" y="88" width="30" height="8" rx="4" fill="#FFFFFF"/><rect x="137" y="88" width="30" height="8" rx="4" fill="#FFFFFF"/>
"""
  return s


def studio(view: str) -> str:
  """Studio: a modelled car (mirrors, a reflection on the glass, a diffuser, light signatures), still light and soft."""
  if view == "rear_left":
    return porcelain(view) + """<ellipse cx="24" cy="80" rx="7" ry="4" fill="#E6EAEE"/><rect x="40" y="126" width="52" height="6" rx="3" fill="#8C949C"/>"""
  glass = GLASS_FRONT if view == "front" else GLASS_REAR
  s = f"""<rect x="13" y="118" width="28" height="27" rx="6" fill="{TYRE}"/><rect x="139" y="118" width="28" height="27" rx="6" fill="{TYRE}"/>
<path d="{GH_REAR}" fill="url(#roof)"/>
<ellipse cx="27" cy="76" rx="9" ry="5" fill="#E8ECEF"/><ellipse cx="153" cy="76" rx="9" ry="5" fill="#E8ECEF"/>
<path d="M4 98 Q4 74 30 72 L150 72 Q176 74 176 98 L176 118 Q176 136 158 136 L22 136 Q4 136 4 118 Z" fill="url(#body)"/>
<path d="M10 84 Q12 76 30 75 L150 75 Q168 76 170 84 Z" fill="#FFFFFF" opacity="0.55"/>
<path d="{glass}" fill="url(#glass)"/><path d="M50 70 C54 50 62 38 74 36 L92 36 L58 70 Z" fill="url(#refl)"/>
<path d="M98 70 L112 40 L118 42 L106 70 Z" fill="#FFFFFF" opacity="0.18"/>
<path d="M8 104 Q90 112 172 104" fill="none" stroke="#C2C9D0" stroke-width="1.2"/>
"""
  if view == "front":
    s += """<path d="M12 88 Q30 84 54 86 L52 95 Q30 97 14 99 Z" fill="#FFFFFF" stroke="#AEB6BE" stroke-width="1"/>
<path d="M168 88 Q150 84 126 86 L128 95 Q150 97 166 99 Z" fill="#FFFFFF" stroke="#AEB6BE" stroke-width="1"/>
<path d="M18 92 L46 90" stroke="#C8CFD6" stroke-width="1.5"/><path d="M162 92 L134 90" stroke="#C8CFD6" stroke-width="1.5"/>
<path d="M56 106 Q90 102 124 106 L120 116 Q90 119 60 116 Z" fill="#9AA3AC"/>
<rect x="24" y="122" width="132" height="9" rx="4.5" fill="#8C949C"/>
<circle cx="32" cy="126" r="3" fill="#FFFFFF" opacity="0.9"/><circle cx="148" cy="126" r="3" fill="#FFFFFF" opacity="0.9"/>
"""
  else:
    s += """<path d="M10 86 L44 86 Q48 86 48 90 L48 92 L22 92 L22 98 L12 98 Q9 98 9 95 L9 89 Q9 86 12 86 Z" fill="#FFFFFF" stroke="#B4BCC4" stroke-width="1"/>
<path d="M170 86 L136 86 Q132 86 132 90 L132 92 L158 92 L158 98 L168 98 Q171 98 171 95 L171 89 Q171 86 168 86 Z" fill="#FFFFFF" stroke="#B4BCC4" stroke-width="1"/>
<rect x="48" y="89" width="84" height="2.5" rx="1.25" fill="#FFFFFF"/>
<rect x="70" y="100" width="40" height="12" rx="2.5" fill="#E2E6EA" stroke="#C2C9D0" stroke-width="1"/>
<path d="M20 122 L160 122 Q164 122 162 126 L156 132 L24 132 L18 126 Q16 122 20 122 Z" fill="#8C949C"/>
<rect x="44" y="124" width="10" height="5" rx="2.5" fill="#5E666E"/><rect x="126" y="124" width="10" height="5" rx="2.5" fill="#5E666E"/>
"""
  return s


SETS = {"porcelain": porcelain, "ink": ink, "studio": studio}

if __name__ == "__main__":
  for name, fn in SETS.items():
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    for view in ("rear", "front", "rear_left"):
      (d / f"{view}.svg").write_text(wrap(fn(view)))
    (d / "rear_right.svg").write_text(wrap(fn("rear_left"), mirror=True))
    print("wrote", d)
