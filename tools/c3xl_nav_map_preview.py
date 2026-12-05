#!/usr/bin/env python3
"""
snjvirtual/sp: a picture of the full-screen navigation map made on a PC, with no device and no Mapbox: the REAL widget
(openpilot/selfdrive/ui/onroad/nav_map_view.py) runs against the stand-ins of tools/ui_svg_kit, the tiles are drawn here
(a grid, labelled z/x/y, with a road under the route), and what the widget asks raylib to draw is composited with PIL.
If the blue route lies exactly on the road, the tile placement and the route projection agree. The real HUD (set speed, speed)
is drawn over it, and the dashed box marks where the sunnypilot speed-limit sign goes, so the layout can be judged. Day and night.

    python3 tools/c3xl_nav_map_preview.py out_dir

Not used on the device.
"""
import math
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/ui_svg_kit"))
import stubs

stubs.install()

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import raylib_nb as rl
from openpilot.sunnypilot.navd import map_view as mv

W, H = 2160, 1080
START = (25.0330, 121.5654)  # a neutral point; the route is made up


def made_up_route():
  """North 700 m, a quarter-circle to the east (radius 150 m), then east 2.5 km, every 8 m."""
  pts, lat, lon, step = [], START[0], START[1], 8.0
  per_m_lat, per_m_lon = 1 / 111_320.0, 1 / (111_320.0 * math.cos(math.radians(START[0])))
  for _ in range(int(700 / step)):
    lat += step * per_m_lat
    pts.append((lat, lon))
  cx_lat, cx_lon = lat, lon + 150 * per_m_lon  # the circle's centre, 150 m east of the end of the straight
  for i in range(1, 30):
    a = math.radians(90 * i / 29)
    pts.append((cx_lat + 150 * math.sin(a) * per_m_lat, cx_lon - 150 * math.cos(a) * per_m_lon))
  lat, lon = pts[-1]
  for _ in range(int(2500 / step)):
    lon += step * per_m_lon
    pts.append((lat, lon))
  return pts


def tile_image(tile, route, theme="night", zoom_px=mv.TILE_PX):
  """A synthetic 1024 px tile: grid, label, and the road (the route, as a wide road) as the real tile would have it."""
  z, x, y = tile
  day = theme == "day"
  base = (236 - (x * 3 + y * 5) % 10, 234 - (x * 3 + y * 5) % 10, 229) if day else (24 + (x * 7 + y * 13) % 24, 32, 40)
  img = Image.new("RGB", (zoom_px, zoom_px), base)
  d = ImageDraw.Draw(img)
  grid, frame = ((222, 220, 214), (190, 190, 186)) if day else ((50, 62, 74), (120, 140, 160))
  for i in range(0, zoom_px, 128):
    d.line([(i, 0), (i, zoom_px)], fill=grid)
    d.line([(0, i), (zoom_px, i)], fill=grid)
  d.rectangle([0, 0, zoom_px - 1, zoom_px - 1], outline=frame, width=3)
  lat, lon = np.array([p[0] for p in route]), np.array([p[1] for p in route])
  wx, wy = mv.world_px(lat, lon, z)
  px = [tuple(p) for p in np.stack([wx - x * mv.TILE_PX, wy - y * mv.TILE_PX], axis=1)]
  if day:
    d.line(px, fill=(206, 206, 204), width=18)
    d.line(px, fill=(255, 255, 255), width=12)
  else:
    d.line(px, fill=(150, 150, 150), width=10)
  d.text((20, 20), f"{z}/{x}/{y}", fill=(90, 90, 90) if day else (220, 230, 240), font=ImageFont.load_default(size=44))
  return img


def _pack(color) -> int:
  r, g, b, a = tuple(color)
  return int(r) | int(g) << 8 | int(b) << 16 | int(a) << 24


def _segment(a, b, width):
  """A line as the rectangle around it."""
  dx, dy = b.x - a.x, b.y - a.y
  length = math.hypot(dx, dy) or 1.0
  nx, ny = -dy / length * width / 2, dx / length * width / 2
  return np.array([[a.x + nx, a.y + ny], [b.x + nx, b.y + ny], [b.x - nx, b.y - ny], [a.x - nx, a.y - ny]])


def composite(log, size=(W, H)):
  """What the widget drew, in order, as a picture."""
  canvas = Image.new("RGB", size, (0, 0, 0))
  for kind, args in log:
    if kind == "rect":
      rec, color = args
      ImageDraw.Draw(canvas, "RGBA").rectangle([rec.x, rec.y, rec.x + rec.width, rec.y + rec.height], fill=tuple(color))
    elif kind == "texture":
      tex, src, dst, origin, rotation, _ = args
      img = tex.img.convert("RGB")
      sx, sy = dst.width / img.width, dst.height / img.height
      th = math.radians(rotation)
      c, s = math.cos(th), math.sin(th)
      # source px -> screen px: scale, move by -origin, turn about the pivot (dst.x, dst.y), move to the pivot
      a, b, e, f = c * sx, -s * sy, s * sx, c * sy
      tx = dst.x - c * origin.x + s * origin.y
      ty = dst.y - s * origin.x - c * origin.y
      det = a * f - b * e
      inv = (f / det, -b / det, (b * ty - f * tx) / det, -e / det, a / det, (e * tx - a * ty) / det)
      layer = img.transform(size, Image.AFFINE, inv, resample=Image.BILINEAR, fillcolor=None)
      mask = Image.new("L", img.size, 255).transform(size, Image.AFFINE, inv)
      canvas.paste(layer, (0, 0), mask)
    elif kind == "polygon":
      pts, packed = args
      r, g, b_, a_ = packed & 255, (packed >> 8) & 255, (packed >> 16) & 255, (packed >> 24) & 255
      ImageDraw.Draw(canvas, "RGBA").polygon([tuple(p) for p in pts], fill=(r, g, b_, a_))
    elif kind == "circle":
      center, radius, color = args
      ImageDraw.Draw(canvas, "RGBA").ellipse([center.x - radius, center.y - radius, center.x + radius, center.y + radius], fill=tuple(color))
    elif kind == "text":
      rec, text, size_px, color = args
      ImageDraw.Draw(canvas, "RGBA").text((rec.x, rec.y), text, fill=tuple(color), font=ImageFont.load_default(size=int(size_px)))
    elif kind == "gradient":
      x, y, w, h, top, bottom = args
      band = Image.new("RGBA", (int(w), int(h)))
      for row in range(int(h)):
        t = row / max(h - 1, 1)
        band.paste(tuple(round(a + (b - a) * t) for a, b in zip(top, bottom, strict=True)), (0, row, int(w), row + 1))
      canvas.paste(band, (int(x), int(y)), band)
    elif kind == "text_ex":
      pos, text, size_px, color = args
      ImageDraw.Draw(canvas, "RGBA").text((pos.x, pos.y), text, fill=tuple(color), font=ImageFont.load_default(size=int(size_px)))
  return canvas


def main(out_dir: str) -> None:
  out = Path(out_dir)
  out.mkdir(parents=True, exist_ok=True)
  from openpilot.cereal import log as cereal_log
  from openpilot.selfdrive.ui.onroad import nav_map_view as nmv
  from openpilot.selfdrive.ui.onroad.hud_renderer import UI_CONFIG, HudRenderer
  from openpilot.sunnypilot.navd import nav_theme
  from openpilot.sunnypilot.navd import tile_cache as tc
  from openpilot.system.ui.lib.application import gui_app

  gui_app.init_window("preview")
  route = made_up_route()
  log: list = []

  # the fake raylib: record what is drawn, and keep the picture of each uploaded tile
  rl.load_texture_from_image = lambda image: NS(id=id(image), width=image.width, height=image.height, img=None)
  rl.update_texture = lambda tex, rgb: setattr(tex, "img", Image.fromarray(np.asarray(rgb)))
  rl.draw_texture_pro = lambda *a: log.append(("texture", a))
  rl.draw_rectangle_rec = lambda rec, color: log.append(("rect", (rec, color)))
  rl.draw_rectangle_rounded = lambda rec, r, seg, color: log.append(("rect", (rec, color)))
  rl.draw_circle_v = lambda center, radius, color: log.append(("circle", (center, radius, color)))
  rl.draw_line_ex = lambda a, b, w, color: log.append(("polygon", (_segment(a, b, w), _pack(color))))
  rl.draw_rectangle_gradient_v = lambda x, y, w, h, top, bottom: log.append(("gradient", (x, y, w, h, top, bottom)))
  rl.draw_text_ex = lambda font, text, pos, size, spacing, color: log.append(("text_ex", (pos, text, size, color)))
  rl.draw_rectangle_rounded_lines_ex = lambda *a: None
  rl.cpu.polygon = lambda pts, packed: log.append(("polygon", (np.array(pts), int(packed[0]))))
  nmv.gui_label = lambda rect, text, size, color, *a, **k: log.append(("text", (rect, text, size, color)))

  scenes = [("north_straight", 300, 0.0, 13.0), ("corner_heading_45", 760, 45.0, 10.0), ("east_highway", 1100, 90.0, 28.0)]
  for theme in ("day", "night"):
    style = nav_theme.tile_style(theme, "/nonexistent/MapboxStyle")
    store = tc.TileStore(out / "tiles", style)

    class Decode:
      def __call__(self, path, _theme=theme):
        z, x, y = (int(p) for p in (path.parent.parent.name, path.parent.name, path.stem))
        return np.asarray(tile_image((z, x, y), route, _theme))

    for name, along_m, bearing, speed in scenes:
      car = route[min(int(along_m / 8), len(route) - 1)]
      sm = _SM(car, bearing, speed, route, cereal_log)
      nmv.ui_state.sm = sm
      nmv.ui_state.navigation_enabled = True
      nmv.ui_state.nav_destination_set = True
      nmv.ui_state.is_metric = True
      textures = nmv.TileTextures(store, decode=Decode(), threaded=False)
      view = nmv.NavMapView(store, textures)
      view._style_checked = time.monotonic() + 1e6
      view._theme = theme
      view._enabled, view._enabled_checked = True, time.monotonic() + 1e6
      assert view.show()
      view._bearing, view._zoom = bearing, mv.view_zoom_for_speed(speed)
      view._tile_zoom = mv.pick_tile_zoom(view._zoom)
      # write every tile the screen needs (the preview's stand-in for maptiled)
      for tile in mv.visible_tiles(car[0], car[1], bearing, view._zoom, view._tile_zoom, W, H):
        store.write(tile, b"\x89PNG\r\n\x1a\n" + b"x" * 300)
      for _ in range(60):  # one tile reaches the GPU per frame
        log.clear()
        view.render(rl.Rectangle(0, 0, W, H))
        if not any(k == "text" and "Loading" in a[1] for k, a in log) and sum(k == "texture" for k, _ in log) >= 6:
          break
      hud = HudRenderer()
      hud.is_cruise_set, hud.set_speed, hud.speed = True, 60.0, speed * 3.6
      hud._render(rl.Rectangle(0, 0, W, H))
      picture = composite(log)
      # where the sunnypilot speed-limit sign is drawn (next to the set-speed box): dashed, so the layout can be judged
      width = UI_CONFIG.set_speed_width_metric
      box = [60 + width + 24, 39, 60 + 2 * width + 24, 39 + UI_CONFIG.set_speed_height + 12]
      draw = ImageDraw.Draw(picture)
      for x0 in range(int(box[0]), int(box[2]), 24):
        draw.line([(x0, box[1]), (min(x0 + 12, box[2]), box[1])], fill=(255, 80, 80), width=3)
        draw.line([(x0, box[3]), (min(x0 + 12, box[2]), box[3])], fill=(255, 80, 80), width=3)
      for y0 in range(int(box[1]), int(box[3]), 24):
        draw.line([(box[0], y0), (box[0], min(y0 + 12, box[3]))], fill=(255, 80, 80), width=3)
        draw.line([(box[2], y0), (box[2], min(y0 + 12, box[3]))], fill=(255, 80, 80), width=3)
      draw.text((box[0] + 12, box[1] + 90), "speed-limit\nsign (HUD)", fill=(255, 80, 80), font=ImageFont.load_default(size=30))
      picture.save(out / f"{name}_{theme}.png")
      print(theme, name, "tiles drawn:", sum(k == "texture" for k, _ in log))


class _SM:
  def __init__(self, car, bearing, speed, route, cereal_log):
    now = time.monotonic()
    names = ["gpsLocation", "gpsLocationExternal", "navInstruction", "navRoute"]
    self.valid, self.alive = dict.fromkeys(names, True), dict.fromkeys(names, True)
    self.updated = {"gpsLocation": False, "gpsLocationExternal": True, "navInstruction": False, "navRoute": True}
    self.recv_time, self.logMonoTime = dict.fromkeys(names, now), dict.fromkeys(names, 1)
    instruction = cereal_log.Event.new_message().init("navInstruction")
    instruction.maneuverDistance = 420.0
    instruction.maneuverType = "off ramp"
    instruction.maneuverModifier = "right"
    instruction.maneuverPrimaryText = "Exit 35"
    instruction.maneuverSecondaryText = "Example Expressway"
    instruction.timeRemaining = 900.0
    instruction.distanceRemaining = 12_300.0
    instruction.allManeuvers = [{"distance": 420.0, "type": "off ramp", "modifier": "right"},
                                {"distance": 720.0, "type": "turn", "modifier": "left"}]
    self.data = {
      "gpsLocation": NS(hasFix=False, latitude=0.0, longitude=0.0, speed=0.0, bearingDeg=0.0),
      "gpsLocationExternal": NS(hasFix=True, latitude=car[0], longitude=car[1], speed=speed, bearingDeg=bearing),
      "navRoute": NS(coordinates=[NS(latitude=p[0], longitude=p[1]) for p in route]),
      "navInstruction": instruction,
    }

  def __getitem__(self, key):
    return self.data[key]


if __name__ == "__main__":
  main(sys.argv[1] if len(sys.argv) > 1 else "out_nav_map")
