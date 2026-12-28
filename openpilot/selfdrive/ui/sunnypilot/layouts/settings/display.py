"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import os
from enum import IntEnum

from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.system.ui.sunnypilot.widgets.list_view import toggle_item_sp, option_item_sp, multiple_button_item_sp
from openpilot.sunnypilot.system.params_migration import ONROAD_BRIGHTNESS_TIMER_VALUES


C3XL = os.environ.get("C3XL") == "1"


class OnroadBrightness(IntEnum):
  AUTO = 0
  AUTO_DARK = 1
  SCREEN_OFF = 2


class DisplayLayout(Widget):
  def __init__(self):
    super().__init__()

    items = self._initialize_items()
    self._scroller = Scroller(items, line_separator=True, spacing=0)

  def _initialize_items(self):
    self._onroad_brightness = option_item_sp(
      param="OnroadScreenOffBrightness",
      title=lambda: tr("Onroad Brightness"),
      description="",
      min_value=0,
      max_value=22,
      value_change_step=1,
      label_callback=lambda value: self.update_onroad_brightness(value),
      inline=True
    )
    self._onroad_brightness_timer = option_item_sp(
      param="OnroadScreenOffTimer",
      title=lambda: tr("Onroad Brightness Delay"),
      description="",
      min_value=0,
      max_value=15,
      value_change_step=1,
      value_map=ONROAD_BRIGHTNESS_TIMER_VALUES,
      label_callback=lambda value: f"{value} s" if value < 60 else f"{int(value/60)} m",
      inline=True
    )
    self._interactivity_timeout = option_item_sp(
      param="InteractivityTimeout",
      title=lambda: tr("Interactivity Timeout"),
      description=lambda: tr("Apply a custom timeout for settings UI." +
                             "<br>This is the time after which settings UI closes automatically " +
                             "if user is not interacting with the screen."),
      min_value=0,
      max_value=120,
      value_change_step=10,
      label_callback=lambda value: (tr("Default") if not value or value == 0 else
                                    f"{value} s" if value < 60 else f"{int(value/60)} m"),
      inline=True
    )
    self._screensaver_toggle = toggle_item_sp(
      param="ScreenSaverEnabled",
      title=lambda: tr("Screen Saver"),
      description=lambda: tr("Show a screen saver when the device is offroad and idle, instead of turning the screen off."),
    )
    self._screensaver_timeout = option_item_sp(
      param="ScreenSaverTimeout",
      title=lambda: tr("Screen Saver Duration"),
      description=lambda: tr("How long the screen saver runs before the screen turns off."),
      min_value=60,
      max_value=600,
      value_change_step=60,
      label_callback=lambda value: f"{int(value/60)} m"
    )
    items = [
      self._onroad_brightness,
      self._onroad_brightness_timer,
      self._interactivity_timeout,
      self._screensaver_toggle,
      self._screensaver_timeout,
    ]
    # snjvirtual C3XL: the route on a full-screen map instead of the camera (Navigation (Alpha) and a Mapbox token needed)
    self._nav_fullscreen = None
    self._nav_source = None
    self._new_ui = None
    if C3XL:
      self._new_ui = toggle_item_sp(
        title=lambda: tr("New UI"),
        description=lambda: tr("The driving screen's navigation: a guidance panel (the next turn or exit, the lanes, the arrival time, " +
                               "the minutes and the distance left; no map picture, so nothing is downloaded for it) and, while the " +
                               "left sidebar is open, a right sidebar with your saved places, or with a route set, a Turn Signal " +
                               "Assist switch and a Cancel route button. The speed is shown bigger. Off: the map panel of before."),
        initial_state=c3xl_settings.new_nav_ui_enabled(),
        callback=c3xl_settings.set_new_nav_ui_enabled,
      )
      items.append(self._new_ui)
      self._nav_fullscreen = toggle_item_sp(
        title=lambda: tr("Full-Screen Navigation Map"),
        description=lambda: tr("While a navigation route is active, show a full-screen map (heading up, with the route, the next " +
                               "turn and the time left) instead of the camera view. Without a route the normal camera view " +
                               "is shown, even with this on. The map needs an internet connection; map tiles are saved on the " +
                               "device as you drive, so places you have been before still show without one. Off: no map " +
                               "tiles are loaded or downloaded at all, and the swipe to the map is off."),
        initial_state=c3xl_settings.nav_fullscreen_enabled(),
        callback=c3xl_settings.set_nav_fullscreen_enabled,
      )
      items.append(self._nav_fullscreen)
      self._nav_source = multiple_button_item_sp(
        title=lambda: tr("Map Source"),
        description=lambda: tr("Mapbox: sharper navigation map, needs your Mapbox token; the tiles along the route are saved ahead " +
                               "of the car. OpenStreetMap: no token, standard map, only the tiles on screen are loaded (as its tile " +
                               "policy asks) and it is dark after sunset. Either way tiles are kept on the device (they survive " +
                               "software updates and are used first, so the map also shows without a connection). If your Mapbox " +
                               "monthly limit is reached, the map uses OpenStreetMap until the next month."),
        buttons=[lambda: tr("Mapbox"), lambda: tr("OpenStreetMap")],
        selected_index=c3xl_settings.NAV_MAP_SOURCES.index(c3xl_settings.nav_map_source()),
        button_width=330,
        callback=lambda index: c3xl_settings.set_nav_map_source(c3xl_settings.NAV_MAP_SOURCES[index]),
        inline=False,
      )
      items.append(self._nav_source)
    return items

  @staticmethod
  def update_onroad_brightness(val):
    if val == OnroadBrightness.AUTO:
      return tr("Auto (Default)")

    if val == OnroadBrightness.AUTO_DARK:
      return tr("Auto (Dark)")

    if val == OnroadBrightness.SCREEN_OFF:
      return tr("Screen Off")

    return f"{(val - 2) * 5} %"

  def _update_state(self):
    super()._update_state()

    brightness_val = self._onroad_brightness.action_item.current_value
    self._onroad_brightness_timer.action_item.set_enabled(brightness_val not in (OnroadBrightness.AUTO, OnroadBrightness.AUTO_DARK))

    self._screensaver_timeout.set_visible(self._screensaver_toggle.action_item.get_state())
    if self._nav_fullscreen is not None:
      self._nav_fullscreen.action_item.set_state(c3xl_settings.nav_fullscreen_enabled())
    if self._new_ui is not None:
      self._new_ui.action_item.set_state(c3xl_settings.new_nav_ui_enabled())
    if self._nav_source is not None:
      self._nav_source.set_visible(c3xl_settings.nav_fullscreen_enabled())  # only matters with the map on
      self._nav_source.action_item.set_selected_button(c3xl_settings.NAV_MAP_SOURCES.index(c3xl_settings.nav_map_source()))

  def _render(self, rect):
    self._scroller.render(rect)

  def show_event(self):
    self._scroller.show_event()
