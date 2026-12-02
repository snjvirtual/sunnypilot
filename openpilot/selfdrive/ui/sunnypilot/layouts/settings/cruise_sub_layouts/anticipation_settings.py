"""
snjvirtual/sp: Settings > Cruise > Radar & Traffic Lights. The switches of sunnypilot/anticipation, kept in
/data/params_extra/Anticipation.json (sunnypilot/anticipation/settings.py) because this prebuilt build can't register new
param keys. Rows appear only for the features this branch has: the radar rows with providers/radar.py, the traffic
light rows with providers/traffic_light.py.
"""
import importlib.util
import time
from collections.abc import Callable

import pyray as rl

from openpilot.sunnypilot.anticipation import settings
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.sunnypilot.widgets.list_view import toggle_item_sp, multiple_button_item_sp
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller

SETTINGS_REFRESH_S = 1.0
MODE_TEXTS = [lambda: tr("Shadow"), lambda: tr("Caps"), lambda: tr("Caps + Braking")]
MODE_DESC = ("Shadow: computes and logs what it would do, changes nothing. Caps: may stop the car from speeding up. "
             "Caps + Braking: may also brake gently (at most 1.0 m/s²) for a stop it is sure of. Acts only while "
             "sunnypilot controls the speed; the gas pedal always overrides.")


def has_feature(name: str) -> bool:
  return importlib.util.find_spec(f"openpilot.sunnypilot.anticipation.providers.{name}") is not None


class AnticipationSettingsLayout(Widget):
  def __init__(self, back_btn_callback: Callable):
    super().__init__()
    self._back_button = NavButton(tr("Back"))
    self._back_button.set_click_callback(back_btn_callback)
    self._values = settings.load()
    self._read_at = time.monotonic()
    self._toggles: dict[str, object] = {}
    self._modes: dict[str, object] = {}
    self._scroller = Scroller(self._initialize_items(), line_separator=True, spacing=0)

  def _toggle(self, name: str, title: str, enabled: Callable[[], bool] | bool = True):
    item = toggle_item_sp(title=lambda t=title: tr(t), description=lambda n=name: tr(settings.FIELDS[n][1]),
                          initial_state=bool(self._values[name]), enabled=enabled,
                          callback=lambda state, n=name: self._put(n, state))
    self._toggles[name] = item
    return item

  def _mode(self, name: str, title: str, enabled: Callable[[], bool]):
    item = multiple_button_item_sp(title=lambda t=title: tr(t), description=lambda: tr(MODE_DESC), buttons=MODE_TEXTS,
                                   selected_index=int(self._values[name]), button_width=300,
                                   callback=lambda index, n=name: self._put(n, index), inline=False)
    item.action_item.set_enabled(enabled())
    self._modes[name] = (item, enabled)
    return item

  def _choice(self, name: str, title: str, texts):
    """A row of buttons for an integer setting whose values are 0..len(texts)-1."""
    item = multiple_button_item_sp(title=lambda t=title: tr(t), description=lambda n=name: tr(settings.FIELDS[n][1]),
                                   buttons=texts, selected_index=int(self._values[name]), button_width=200,
                                   callback=lambda index, n=name: self._put(n, index), inline=False)
    self._modes[name] = (item, lambda: True)
    return item

  def _initialize_items(self):
    items = []
    if has_feature("radar"):
      items += [
        self._toggle("radar_tracks", "Hyundai/Kia CAN FD Radar Tracks"),
        self._toggle("radar_lead_guards", "Radar Lead Guards"),
        self._toggle("radar_anticipation", "Radar Anticipation"),
        self._mode("radar_mode", "Radar Anticipation Mode", lambda: bool(self._values["radar_anticipation"])),
        self._toggle("radar_cutin_exception", "Cut-in Safety Exception",
                     enabled=lambda: bool(self._values["radar_anticipation"])),
        self._choice("stop_gap_extra", "Standstill Gap", [lambda: tr("6 m"), lambda: tr("7 m"), lambda: tr("8 m"),
                                                          lambda: tr("9 m")]),
        self._toggle("radar_go", "Faster Pull-away"),
      ]
    if has_feature("traffic_light"):
      items += [
        self._toggle("tlight", "Traffic Lights"),
        self._mode("tlight_mode", "Traffic Light Mode", lambda: bool(self._values["tlight"])),
        self._toggle("tlight_priority", "Traffic Lights Before Speed Signs", enabled=lambda: bool(self._values["tlight"])),
      ]
    return items

  def _put(self, name: str, value) -> None:
    self._values = settings.put(name, value)
    self._read_at = time.monotonic()

  def _update_state(self):
    super()._update_state()
    now = time.monotonic()
    if now - self._read_at > SETTINGS_REFRESH_S:
      self._read_at = now
      self._values = settings.load()
    for name, item in self._toggles.items():
      item.action_item.set_state(bool(self._values[name]))
    for name, (item, enabled) in self._modes.items():
      item.action_item.set_selected_button(int(self._values[name]))
      item.action_item.set_enabled(enabled())

  def _render(self, rect):
    self._back_button.set_position(self._rect.x, self._rect.y + 20)
    self._back_button.render()
    content_rect = rl.Rectangle(rect.x, rect.y + self._back_button.rect.height + 40, rect.width,
                                rect.height - self._back_button.rect.height - 40)
    self._scroller.render(content_rect)

  def show_event(self):
    self._values = settings.load()
    self._scroller.show_event()

  def hide_event(self):
    self._scroller.hide_event()
