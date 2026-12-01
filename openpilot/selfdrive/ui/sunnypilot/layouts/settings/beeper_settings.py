"""
snjvirtual/sp: Settings > Visuals > Alert Beeper. The master switch (BeepEnabled) plus one toggle per alert sound, for the
C3XL's hardware beeper (selfdrived/beep.py). Per-alert choices live in /data/params_extra/BeepAlerts.json
(selfdrived/beep_settings.py) because this prebuilt build can't register new param keys.
"""
import time
from collections.abc import Callable

import pyray as rl

from openpilot.selfdrive.selfdrived import beep_settings
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.sunnypilot.widgets.list_view import toggle_item_sp, simple_button_item_sp, LineSeparatorSP
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller

SETTINGS_REFRESH_S = 1.0


class BeeperSettingsLayout(Widget):
  def __init__(self, back_btn_callback: Callable):
    super().__init__()
    self._back_button = NavButton(tr("Back"))
    self._back_button.set_click_callback(back_btn_callback)
    self._settings = beep_settings.load()
    self._settings_read_at = time.monotonic()
    self._scroller = Scroller(self._initialize_items(), line_separator=True, spacing=0)

  def _initialize_items(self):
    self._master = toggle_item_sp(
      title=lambda: tr("Alert Beeper"),
      description=lambda: tr("Use the hardware beeper for the alerts selected below."),
      param="BeepEnabled",
      initial_state=ui_state.params.get_bool("BeepEnabled"),
    )
    self._alert_toggles = {}
    for name, (title, description, _default, _pattern) in beep_settings.ALERTS.items():
      self._alert_toggles[name] = toggle_item_sp(
        title=lambda t=title: tr(t),
        description=lambda d=description: tr(d),
        initial_state=self._settings.get(name, False),
        enabled=lambda: ui_state.params.get_bool("BeepEnabled"),
        callback=lambda state, n=name: self._on_alert_toggled(n, state),
      )
    self._test_engage = simple_button_item_sp(
      button_text=lambda: tr("Test Engage Beep"), button_width=720,
      callback=lambda: beep_settings.request_test("engage"))
    self._test_warning = simple_button_item_sp(
      button_text=lambda: tr("Test Take Control Beep"), button_width=720,
      callback=lambda: beep_settings.request_test("warningImmediate"))
    return [self._master, *self._alert_toggles.values(), LineSeparatorSP(40), self._test_engage, self._test_warning]

  def _on_alert_toggled(self, name: str, state: bool):
    self._settings = beep_settings.set_alert(name, state)
    self._settings_read_at = time.monotonic()

  def _update_state(self):
    super()._update_state()
    self._master.action_item.set_state(ui_state.params.get_bool("BeepEnabled"))
    now = time.monotonic()
    if now - self._settings_read_at > SETTINGS_REFRESH_S:
      self._settings_read_at = now
      self._settings = beep_settings.load()
    for name, toggle in self._alert_toggles.items():
      toggle.action_item.set_state(self._settings.get(name, False))

  def _render(self, rect):
    self._back_button.set_position(self._rect.x, self._rect.y + 20)
    self._back_button.render()
    content_rect = rl.Rectangle(rect.x, rect.y + self._back_button.rect.height + 40, rect.width,
                                rect.height - self._back_button.rect.height - 40)
    self._scroller.render(content_rect)

  def show_event(self):
    self._settings = beep_settings.load()
    self._scroller.show_event()

  def hide_event(self):
    self._scroller.hide_event()
