# ruff: noqa: TID251  (stored timestamps and file dates are wall-clock times)
"""
snjvirtual/sp: blue speed-camera badge on the driving screen (speedCameraSP from speedcamd): a camera glyph, the camera's
limit and the distance. A pulsing red border while over the limit by more than the margin.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.onroad.hud_renderer import UI_CONFIG
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.widgets import Widget

BLUE = rl.Color(22, 119, 255, 235)
RED = rl.Color(255, 59, 48, 255)


class SpeedCameraRenderer(Widget):
  def __init__(self):
    super().__init__()
    self._font = gui_app.font(FontWeight.BOLD)
    self._font_small = gui_app.font(FontWeight.SEMI_BOLD)

  def _render(self, rect: rl.Rectangle):
    if 'speedCameraSP' not in ui_state.sm.data:
      return
    cam = ui_state.sm['speedCameraSP']
    if not (cam.active and ui_state.sm.alive['speedCameraSP']):
      return
    width = UI_CONFIG.set_speed_width_metric if ui_state.is_metric else UI_CONFIG.set_speed_width_imperial
    box = rl.Rectangle(rect.x + 60, rect.y + 45 + UI_CONFIG.set_speed_height + 30, width, 190)
    rl.draw_rectangle_rounded(box, 0.25, 10, BLUE)
    if cam.overLimit and int(rl.get_time() * 4) % 2 == 0:
      rl.draw_rectangle_rounded_lines_ex(box, 0.25, 10, 8, RED)
    # camera glyph: body, lens, flash
    cx, top = box.x + box.width / 2, box.y + 18
    rl.draw_rectangle_rounded(rl.Rectangle(cx - 38, top + 10, 76, 46), 0.3, 6, rl.WHITE)
    rl.draw_rectangle(int(cx - 14), int(top + 2), 28, 10, rl.WHITE)
    rl.draw_circle(int(cx), int(top + 33), 15, BLUE)
    rl.draw_circle(int(cx), int(top + 33), 9, rl.WHITE)
    limit = round(cam.limitKmh if ui_state.is_metric else cam.limitKmh * 0.621371)
    label = f"{'AVG ' if cam.kind == 'average' else ''}{limit}"
    size = 56
    tw = rl.measure_text_ex(self._font, label, size, 0).x
    rl.draw_text_ex(self._font, label, rl.Vector2(cx - tw / 2, box.y + 82), size, 0, rl.WHITE)
    dist = f"{round(cam.distance / 10) * 10} m" if ui_state.is_metric else f"{round(cam.distance * 3.28084 / 50) * 50} ft"
    tw = rl.measure_text_ex(self._font_small, dist, 36, 0).x
    rl.draw_text_ex(self._font_small, dist, rl.Vector2(cx - tw / 2, box.y + 142), 36, 0, rl.WHITE)
