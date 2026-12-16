"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.selfdrive.ui.onroad.hud_renderer import FONT_SIZES, COLORS

# snjvirtual C3XL: with Settings > Display > New UI the speed is bigger (the mockup's 92 km/h)
NEW_UI_SPEED_SIZE = 238
NEW_UI_UNIT_SIZE = 76
NEW_UI_MIN_WIDTH = 1500  # only on a wide view: with both sidebars open the bigger speed would run into the speed limit sign
SIGNS_RIGHT = 580  # the set speed box and the speed limit sign end about this far into the view: the speed stays right of them


class SpeedRenderer:
  def __init__(self):
    self.speed: float = 0.0
    self.v_ego_cluster_seen: bool = False

    self._font_bold: rl.Font = gui_app.font(FontWeight.BOLD)
    self._font_medium: rl.Font = gui_app.font(FontWeight.MEDIUM)
    self._big = False
    self._big_read_at = -1e9

  def _sizes(self, width: float) -> tuple[int, int, float]:
    """(speed size, unit size, unit centre y)."""
    now = rl.get_time()
    if now - self._big_read_at > 2.0:
      self._big_read_at = now
      try:
        from openpilot.sunnypilot.c3xl import IS_C3XL, settings as c3xl_settings
        self._big = IS_C3XL and c3xl_settings.new_nav_ui_enabled()
      except Exception:
        self._big = False
    if self._big and width >= NEW_UI_MIN_WIDTH:
      return NEW_UI_SPEED_SIZE, NEW_UI_UNIT_SIZE, 316
    return FONT_SIZES.current_speed, FONT_SIZES.speed_unit, 290

  def update(self) -> None:
    car_state = ui_state.sm['carState']
    v_ego_cluster = car_state.vEgoCluster
    self.v_ego_cluster_seen = self.v_ego_cluster_seen or v_ego_cluster != 0.0
    v_ego = v_ego_cluster if self.v_ego_cluster_seen and not ui_state.true_v_ego_ui else car_state.vEgo
    speed_conversion = CV.MS_TO_KPH if ui_state.is_metric else CV.MS_TO_MPH
    self.speed = max(0.0, v_ego * speed_conversion)

  def render(self, rect: rl.Rectangle) -> None:
    if ui_state.hide_v_ego_ui:
      return

    # Draw current speed and unit
    speed_size, unit_size, unit_y = self._sizes(rect.width)
    speed_text = str(round(self.speed))
    speed_text_size = measure_text_cached(self._font_bold, speed_text, speed_size)
    # centred, but on a narrow view (both C3XL sidebars open) moved right so it does not run into the speed limit sign
    cx = max(rect.x + rect.width / 2, rect.x + SIGNS_RIGHT + speed_text_size.x / 2) if rect.width < NEW_UI_MIN_WIDTH else rect.x + rect.width / 2
    speed_pos = rl.Vector2(cx - speed_text_size.x / 2, 180 - speed_text_size.y / 2)
    rl.draw_text_ex(self._font_bold, speed_text, speed_pos, speed_size, 0, COLORS.WHITE)

    unit_text = tr("km/h") if ui_state.is_metric else tr("mph")
    unit_text_size = measure_text_cached(self._font_medium, unit_text, unit_size)
    unit_pos = rl.Vector2(cx - unit_text_size.x / 2, unit_y - unit_text_size.y / 2)
    rl.draw_text_ex(self._font_medium, unit_text, unit_pos, unit_size, 0, COLORS.WHITE_TRANSLUCENT)
