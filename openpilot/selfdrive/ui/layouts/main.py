import os
import raylib_nb as rl
from enum import IntEnum
import openpilot.cereal.messaging as messaging
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.widgets import Widget
from openpilot.selfdrive.ui.layouts.sidebar import Sidebar, SIDEBAR_WIDTH
from openpilot.selfdrive.ui.layouts.home import HomeLayout
from openpilot.selfdrive.ui.onroad.augmented_road_view import AugmentedRoadView
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.selfdrive.ui.layouts.onboarding import OnboardingWindow
from openpilot.selfdrive.ui.body.layouts.onroad import BodyLayout
from openpilot.sunnypilot.navd.nav_screen import SwipeDetector, nav_view_choice, show_right_sidebar

C3XL = os.environ.get("C3XL") == "1"

if gui_app.sunnypilot_ui():
  from openpilot.selfdrive.ui.sunnypilot.layouts.home import HomeLayoutSP as HomeLayout


def _settings_cls():
  # the settings pages import several modules; load them when first needed, not before the first frame
  if gui_app.sunnypilot_ui():
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.settings import SettingsLayoutSP as SettingsLayout
  else:
    from openpilot.selfdrive.ui.layouts.settings.settings import SettingsLayout
  return SettingsLayout


def _panel(name: str):
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  return getattr(PanelType, name)


class _LazySettings:
  """Stands in for the settings layout until it is first shown, then builds it (on the main thread) and passes everything on."""
  def __init__(self, owner):
    self._owner = owner
    self._real = None

  def _get(self):
    if self._real is None:
      self._real = _settings_cls()()
      self._real.set_callbacks(on_close=self._owner._set_mode_for_state)
    return self._real

  def __getattr__(self, name):
    return getattr(self._get(), name)


class MainState(IntEnum):
  HOME = 0
  SETTINGS = 1
  ONROAD = 2


class MainLayout(Widget):
  def __init__(self):
    super().__init__()

    self._pm = messaging.PubMaster(['bookmarkButton', 'userBookmark'])

    self._sidebar = Sidebar()
    self._current_mode = MainState.HOME
    self._prev_onroad = False

    # Initialize layouts
    self._home_layout = HomeLayout()
    self._home_body_layout = BodyLayout()
    self._settings_layout = _LazySettings(self)
    self._layouts: dict[MainState, Widget] = {
      MainState.HOME: self._home_layout,
      MainState.SETTINGS: self._settings_layout,
      MainState.ONROAD: AugmentedRoadView(),
    }

    self._sidebar_rect = rl.Rectangle(0, 0, 0, 0)
    self._content_rect = rl.Rectangle(0, 0, 0, 0)
    self._swipe = SwipeDetector()  # snjvirtual C3XL: swipe left = full-screen navigation map, swipe right = back
    self._swipe_start_ok = False
    # snjvirtual C3XL: the New UI's right sidebar (saved places / Turn Signal Assist and cancel route), with the left one on the driving screen
    self._nav_sidebar = None
    self._right_rect = rl.Rectangle(0, 0, 0, 0)

    # Set callbacks
    self._setup_callbacks()

    gui_app.push_widget(self)

    # Start onboarding if terms or training not completed, make sure to push after self
    self._onboarding_window = OnboardingWindow()
    if not self._onboarding_window.completed:
      gui_app.push_widget(self._onboarding_window)

  def _render(self, _):
    self._handle_onroad_transition()
    self._handle_swipes()
    self._render_main_content()

  def _nav_map_view(self):
    return getattr(self._layouts[MainState.ONROAD], "nav_map_view", None)

  def _handle_swipes(self):
    """snjvirtual C3XL: a horizontal swipe anywhere on the home screen or the onroad view (not in Settings, not under a dialog):
    right to left opens the full-screen navigation map, left to right goes back to the camera / home screen."""
    if not C3XL or self._nav_map_view() is None or ui_state.is_body:
      return
    if not self.enabled or self._current_mode == MainState.SETTINGS:
      self._swipe.reset()
      return
    for event in gui_app.mouse_events:
      if event.slot != 0:
        continue
      if event.left_pressed:  # a swipe that starts on a sidebar is the sidebar's
        on_left = self._sidebar.is_visible and event.pos.x < self._sidebar_rect.x + self._sidebar_rect.width
        right = getattr(self, "_right_rect", None)
        on_right = right is not None and right.width > 0 and event.pos.x >= right.x
        self._swipe_start_ok = not (on_left or on_right)
      direction = self._swipe.feed(event.slot, event.pos.x, event.pos.y, event.left_pressed, event.left_released, event.t)
      if direction is not None and self._swipe_start_ok:
        nav_view_choice.swipe(direction)

  def _setup_callbacks(self):
    self._sidebar.set_callbacks(on_settings=self._on_settings_clicked,
                                on_flag=self._on_bookmark_clicked,
                                open_settings=lambda: self.open_settings(_panel("TOGGLES")))
    self._home_layout._setup_widget.set_open_settings_callback(lambda: self.open_settings(_panel("FIREHOSE")))

    for layout in (self._layouts[MainState.ONROAD], self._home_body_layout):
      layout.set_click_callback(self._on_onroad_clicked)

    device.add_interactive_timeout_callback(self._set_mode_for_state)
    ui_state.add_on_body_changed_callbacks(self._on_body_changed)

  def _update_layout_rects(self):
    self._sidebar_rect = rl.Rectangle(self._rect.x, self._rect.y, SIDEBAR_WIDTH, self._rect.height)

    x_offset = SIDEBAR_WIDTH if self._sidebar.is_visible else 0
    self._content_rect = rl.Rectangle(self._rect.x + x_offset, self._rect.y, self._rect.width - x_offset, self._rect.height)

  def _handle_onroad_transition(self):
    if ui_state.started != self._prev_onroad:
      self._prev_onroad = ui_state.started

      self._set_mode_for_state()

  def _set_mode_for_state(self):
    # Don't go onroad if body, home is onroad
    if ui_state.is_body:
      self._set_current_layout(MainState.HOME)
      self._sidebar.set_visible(not ui_state.ignition)
      return

    if ui_state.started:
      # Don't hide sidebar from interactive timeout
      if self._current_mode != MainState.ONROAD:
        self._sidebar.set_visible(False)
      self._set_current_layout(MainState.ONROAD)
    else:
      self._set_current_layout(MainState.HOME)
      self._sidebar.set_visible(True)

  def _set_current_layout(self, layout: MainState):
    if layout != self._current_mode:
      self._layouts[self._current_mode].hide_event()
      self._current_mode = layout
      self._layouts[self._current_mode].show_event()

  def open_settings(self, panel_type):
    self._settings_layout.set_current_panel(panel_type)
    self._set_current_layout(MainState.SETTINGS)
    self._sidebar.set_visible(False)

  def _on_settings_clicked(self):
    self.open_settings(_panel("DEVICE"))

  def _on_bookmark_clicked(self):
    for service in ('bookmarkButton', 'userBookmark'):
      msg = messaging.new_message(service, valid=True)
      self._pm.send(service, msg)

  def _on_onroad_clicked(self):
    self._sidebar.set_visible(not self._sidebar.is_visible)

  def _on_body_changed(self):
    self._layouts[MainState.HOME] = self._home_body_layout if ui_state.is_body else self._home_layout
    self._set_mode_for_state()

  def _right_sidebar_shown(self) -> bool:
    onroad = self._layouts[MainState.ONROAD]
    return show_right_sidebar(C3XL, bool(getattr(onroad, "new_ui", False)), self._sidebar.is_visible,
                              self._current_mode == MainState.ONROAD and not ui_state.is_body, ui_state.navigation_enabled)

  def _render_main_content(self):
    # Render sidebar
    if self._sidebar.is_visible:
      self._sidebar.render(self._sidebar_rect)

    content_rect = self._content_rect if self._sidebar.is_visible else self._rect
    if C3XL and self._sidebar.is_visible:  # always right of the left sidebar (the cached rect is only redone when the screen size changes)
      content_rect = rl.Rectangle(self._rect.x + SIDEBAR_WIDTH, self._rect.y, self._rect.width - SIDEBAR_WIDTH, self._rect.height)
    self._right_rect = rl.Rectangle(0, 0, 0, 0)
    if self._right_sidebar_shown():
      if self._nav_sidebar is None:
        from openpilot.selfdrive.ui.layouts.nav_sidebar import NavSidebar, right_sidebar_width
        self._nav_sidebar = NavSidebar()
        self._right_width = right_sidebar_width(self._rect.width)
      self._right_rect = rl.Rectangle(self._rect.x + self._rect.width - self._right_width, self._rect.y, self._right_width, self._rect.height)
      content_rect = rl.Rectangle(content_rect.x, content_rect.y, content_rect.width - self._right_width, content_rect.height)
      self._nav_sidebar.render(self._right_rect)
    nav = self._nav_map_view()
    if self._current_mode == MainState.HOME and nav is not None and nav_view_choice.forced and not ui_state.is_body:
      # snjvirtual C3XL: swiped to the navigation map while offroad: it takes the home screen's place (swipe right for home)
      nav.show()
      nav.render(content_rect)
      return
    self._layouts[self._current_mode].render(content_rect)
