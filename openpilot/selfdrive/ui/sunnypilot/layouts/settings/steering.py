"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import os
from opendbc.car.structs import car
from enum import IntEnum

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.widgets import DialogResult
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog, alert_dialog
from openpilot.system.ui.sunnypilot.lib.utils import NoElideButtonAction
from openpilot.system.ui.sunnypilot.widgets.list_view import ListItemSP
from openpilot.sunnypilot.c3xl import settings as c3xl_settings
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.sunnypilot.widgets.list_view import toggle_item_sp, simple_button_item_sp, option_item_sp, multiple_button_item_sp, \
  LineSeparatorSP
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.system.ui.widgets import Widget
from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts.lane_change_settings import LaneChangeSettingsLayout
from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts.mads_settings import MadsSettingsLayout
from openpilot.selfdrive.ui.sunnypilot.layouts.settings.steering_sub_layouts.torque_settings import TorqueSettingsLayout

C3XL = os.environ.get("C3XL") == "1"


class PanelType(IntEnum):
  STEERING = 0
  MADS = 1
  LANE_CHANGE = 2
  TORQUE_CONTROL = 3


class SteeringLayout(Widget):
  def __init__(self):
    super().__init__()

    self._current_panel = PanelType.STEERING
    self._lane_change_settings_layout = LaneChangeSettingsLayout(lambda: self._set_current_panel(PanelType.STEERING))
    self._mads_settings_layout = MadsSettingsLayout(lambda: self._set_current_panel(PanelType.STEERING))
    self._torque_control_layout = TorqueSettingsLayout(lambda: self._set_current_panel(PanelType.STEERING))

    items = self._initialize_items()
    self._scroller = Scroller(items, line_separator=False, spacing=0)

  def _initialize_items(self):
    self._mads_base_desc = tr("Enable the beloved MADS feature. " +
                              "Disable toggle to revert back to stock sunnypilot engagement/disengagement.")
    self._mads_limited_desc = tr("This platform supports limited MADS settings.")
    self._mads_full_desc = tr("This platform supports all MADS settings.")
    self._mads_check_compat_desc = tr("Start the vehicle to check vehicle compatibility.")

    self._mads_toggle = toggle_item_sp(
      param="Mads",
      title=lambda: tr("Modular Assistive Driving System (MADS)"),
      description=self._mads_base_desc,
    )
    self._mads_settings_button = simple_button_item_sp(
      button_text=lambda: tr("Customize MADS"),
      button_width=800,
      callback=lambda: self._set_current_panel(PanelType.MADS)
    )
    self._lane_change_settings_button = simple_button_item_sp(
      button_text=lambda: tr("Customize Lane Change"),
      button_width=800,
      callback=lambda: self._set_current_panel(PanelType.LANE_CHANGE)
    )
    self._blinker_control_toggle = toggle_item_sp(
      param="BlinkerPauseLateralControl",
      description=lambda: tr("Pause lateral control with blinker when traveling below the desired speed selected."),
      title=lambda: tr("Pause Lateral Control with Blinker"),
    )
    self._blinker_control_options = option_item_sp(
      param="BlinkerMinLateralControlSpeed",
      title=lambda: tr("Minimum Speed to Pause Lateral Control"),
      min_value=0,
      max_value=255,
      value_change_step=5,
      description="",
      label_callback=lambda speed: f'{speed} {"km/h" if ui_state.is_metric else "mph"}',
    )
    self._blinker_reengage_delay = option_item_sp(
      param="BlinkerLateralReengageDelay",
      title=lambda: tr("Post-Blinker Delay"),
      min_value=0,
      max_value=10,
      value_change_step=1,
      description=lambda: tr("Delay before lateral control resumes after the turn signal ends."),
      label_callback=lambda delay: f'{delay} {"s"}'
    )
    self._torque_control_toggle = toggle_item_sp(
      param="EnforceTorqueControl",
      title=lambda: tr("Enforce Torque Lateral Control"),
      description=lambda: tr("Enable this to enforce sunnypilot to steer with Torque lateral control."),
    )
    self._torque_customization_button = simple_button_item_sp(
      button_text=lambda: tr("Customize Torque Params"),
      button_width=850,
      callback=lambda: self._set_current_panel(PanelType.TORQUE_CONTROL)
    )
    self._nnlc_toggle = toggle_item_sp(
      param="NeuralNetworkLateralControl",
      title=lambda: tr("Neural Network Lateral Control (NNLC)"),
      description=""
    )

    # snjvirtual C3XL: how fast the car takes curves and exit ramps (plain files in /data/params_extra, read by plannerd and navd)
    self._curve_items = []
    self._nnlc_blend = None
    if C3XL:
      self._nnlc_blend = toggle_item_sp(
        title=lambda: tr("Blend NNLC with Torque by Speed"),
        description=lambda: tr("NNLC steers well in sharp turns and spiral ramps but poorly at very low speed. With this on, the car " +
                               "steers with Torque control up to 20 km/h, with NNLC from 30 km/h, and smoothly mixes the two in between. " +
                               "Off: NNLC at every speed. Only used while NNLC is on."),
        initial_state=c3xl_settings.nnlc_speed_blend_enabled(),
        callback=c3xl_settings.set_nnlc_speed_blend_enabled,
      )
      cap_choices = c3xl_settings.CURVE_LAT_ACCEL_CHOICES
      self._curve_cap = multiple_button_item_sp(
        title=lambda: tr("Curve Speed"),
        description=lambda: tr("How much sideways acceleration (m/s²) the car may use in curves before it slows down. Higher is faster in " +
                               "curves and on spiral ramps. 2.0 was the old fixed limit; 2.8 is the default. The car still lowers it " +
                               "by itself after a curve it took badly (over- or understeer, steering at its limit, or you steering), " +
                               "and gives it back slowly."),
        buttons=[f"{value:.1f}" for value in cap_choices],
        selected_index=c3xl_settings.choice_index(cap_choices, c3xl_settings.curve_lat_accel_cap()),
        button_width=150,
        callback=lambda index: c3xl_settings.set_curve_lat_accel_cap(cap_choices[index]),
        inline=False,
      )
      slow_choices = c3xl_settings.CURVE_SLOW_IN_CHOICES
      self._curve_slow_in = multiple_button_item_sp(
        title=lambda: tr("Curve Slow-In"),
        description=lambda: tr("While slowing for a curve the car aims this many seconds of braking below the curve speed. 0 s: aim " +
                               "at the curve speed itself (the car slows least). 4 s was the old value; 2 s is the default. Lower is " +
                               "less slowing before and in curves."),
        buttons=[f"{value:.0f} s" for value in slow_choices],
        selected_index=c3xl_settings.choice_index(slow_choices, c3xl_settings.curve_slow_in_s()),
        button_width=150,
        callback=lambda index: c3xl_settings.set_curve_slow_in_s(slow_choices[index]),
        inline=False,
      )
      ramp_choices = c3xl_settings.CURVE_RAMP_FACTOR_CHOICES
      self._curve_ramp = multiple_button_item_sp(
        title=lambda: tr("Ramp Speed"),
        description=lambda: tr("With a navigation route, spiral exit and entry ramps use this share of the Curve Speed limit. " +
                               "100%: ramps like any curve. 80% was the old share; 90% is the default."),
        buttons=[f"{value * 100:.0f}%" for value in ramp_choices],
        selected_index=c3xl_settings.choice_index(ramp_choices, c3xl_settings.curve_ramp_factor()),
        button_width=170,
        callback=lambda index: c3xl_settings.set_curve_ramp_factor(ramp_choices[index]),
        inline=False,
      )
      offset_choices = c3xl_settings.MAP_CURVE_OFFSET_CHOICES
      self._curve_offset = multiple_button_item_sp(
        title=lambda: tr("Map Curve Offset"),
        description=lambda: tr("Added to the curve and ramp speeds that map data gives Smart Cruise Control - Map: mapd (OpenStreetMap " +
                               "roads) and the Mapbox navigation route. Higher: the car slows less for them. 0: the map speeds as they " +
                               "are. Never more than a quarter of the curve's own speed, so sharp turns get a small offset, " +
                               "highway curves the full one. In km/h."),
        buttons=[f"+{value:.0f}" for value in offset_choices],
        selected_index=c3xl_settings.choice_index(offset_choices, c3xl_settings.map_curve_offset_kph()),
        button_width=130,
        callback=lambda index: c3xl_settings.set_map_curve_offset_kph(offset_choices[index]),
        inline=False,
      )
      relaxed_choices = c3xl_settings.RELAXED_ACCEL_LEVEL_CHOICES
      self._relaxed_accel = multiple_button_item_sp(
        title=lambda: tr("Relaxed Acceleration"),
        description=lambda: tr("Relaxed personality adds no acceleration of its own, so on a route it can stay below the set speed after a " +
                               "curve or ramp. Off: as before. Standard: the acceleration Standard uses. Aggressive: the acceleration " +
                               "Aggressive uses. Applies to the next drive."),
        buttons=["Off", "Standard", "Aggressive"],
        selected_index=c3xl_settings.choice_index(relaxed_choices, c3xl_settings.relaxed_accel_level()),
        button_width=170,
        callback=lambda index: c3xl_settings.set_relaxed_accel_level(relaxed_choices[index]),
        inline=False,
      )
      self._brake_pause_long = toggle_item_sp(
        title=lambda: tr("Pause Long on Brake, Resume on Release"),
        description=lambda: tr("Braking pauses openpilot's speed control but keeps steering. Releasing the brake asks the car's cruise to " +
                               "resume, so the car keeps its set speed. Gas still ends it, and the steering-wheel buttons still " +
                               "turn it on and off. Only while long control is on."),
        initial_state=c3xl_settings.brake_pause_long_enabled(),
        callback=c3xl_settings.set_brake_pause_long_enabled,
      )
      self._turn_signal_control = toggle_item_sp(
        title=lambda: tr("Turn Signals from openpilot"),
        description=lambda: tr("Lets openpilot turn on the car's left or right signal for a lane change, through the same signal code " +
                               "the car uses. Test it first with the Turn Signal Test below. Off: the car's own signals only."),
        initial_state=c3xl_settings.turn_signal_control_enabled(),
        callback=c3xl_settings.set_turn_signal_control_enabled,
      )
      self._turn_signal_assist = toggle_item_sp(
        title=lambda: tr("Turn Signal Assist"),
        description=lambda: tr("With a navigation route, openpilot turns on the car's turn signal for the route's next junction turn, " +
                               "and for a highway exit or fork early enough to get into the exit lane, and turns it off after. " +
                               "Only while openpilot controls the car. A signal you already set yourself is left alone. This only " +
                               "signals: whether the car then changes lane follows your Lane Change settings (Auto may start it)."),
        initial_state=c3xl_settings.turn_signal_assist_enabled(),
        callback=c3xl_settings.set_turn_signal_assist_enabled,
      )
      self._turn_signal_test = multiple_button_item_sp(
        title=lambda: tr("Turn Signal Test"),
        description=lambda: tr("Only when stopped and not engaged: Left or Right turns that signal on for about 4 seconds, from openpilot. " +
                               "Watch the car's signal lights. Off ends a test early. Tell me what the car did."),
        buttons=["Left", "Right", "Off"],
        selected_index=2,
        button_width=150,
        callback=lambda index: c3xl_settings.set_turn_signal_test(["left", "right", "off"][index]),
        inline=False,
      )
      from openpilot.sunnypilot.c3xl import panda_gate
      fw_names = {"brake": tr("brake pause build"), "mrone": tr("original Mr-One build"), "unknown": tr("not read yet")}
      self._fw_install = ListItemSP(
        title=lambda: tr("Panda Firmware: Brake Pause"),
        description=lambda: tr("Panda firmware now: ") + fw_names[panda_gate.current_firmware()] + ". " +
                            tr("Installs Mr-One's panda firmware with the brake pause and the turn signal request. Only with the car off. " +
                               "The device restarts and updates the panda before driving starts (about a minute): keep it powered."),
        action_item=NoElideButtonAction(tr("INSTALL"), enabled=True),
        callback=lambda: self._ask_flash("brake"))
      self._fw_restore = ListItemSP(
        title=lambda: tr("Panda Firmware: Restore Original"),
        description=lambda: tr("Puts Mr-One's original panda firmware back (without the brake pause). Only with the car off. " +
                               "The device restarts."),
        action_item=NoElideButtonAction(tr("RESTORE"), enabled=True),
        callback=lambda: self._ask_flash("mrone"))
      self._curve_items = [LineSeparatorSP(40), self._curve_cap, self._curve_slow_in, self._curve_ramp, self._curve_offset,
                           self._relaxed_accel, self._brake_pause_long, self._turn_signal_control, self._turn_signal_assist, self._turn_signal_test,
                           LineSeparatorSP(40), self._fw_install, self._fw_restore]

    items = [
      self._mads_toggle,
      self._mads_settings_button,
      LineSeparatorSP(40),
      self._lane_change_settings_button,
      LineSeparatorSP(40),
      self._blinker_control_toggle,
      self._blinker_control_options,
      self._blinker_reengage_delay,
      LineSeparatorSP(40),
      self._torque_control_toggle,
      self._torque_customization_button,
      LineSeparatorSP(40),
      self._nnlc_toggle,
      *([self._nnlc_blend] if self._nnlc_blend is not None else []),
      *self._curve_items,
    ]
    return items

  def _ask_flash(self, which: str):
    """Install / restore a bundled panda firmware: only with the car off; the request is acted on by pandad after the restart."""
    if ui_state.started:
      gui_app.push_widget(alert_dialog(tr("Turn the car off first: the panda cannot be updated while driving.")))
      return
    from openpilot.sunnypilot.c3xl import panda_gate

    def go(result):
      if result == DialogResult.CONFIRM:
        panda_gate.request_flash(which)
        ui_state.params.put_bool("DoReboot", True, block=True)

    msg = tr("Install the brake-pause panda firmware? The device restarts and updates the panda. Keep it powered until it is back.") \
      if which == "brake" else tr("Restore the original panda firmware? The device restarts and updates the panda. Keep it powered until it is back.")
    gui_app.push_widget(ConfirmDialog(msg, tr("Restart and update"), callback=go))

  def _set_current_panel(self, panel: PanelType):
    self._current_panel = panel

  def _update_state(self):
    super()._update_state()

    torque_allowed = ui_state.CP is not None and ui_state.CP.steerControlType != car.CarParams.SteerControlType.angle
    if ui_state.CP is not None:
      mads_main_desc = self._mads_limited_desc if self._mads_settings_layout._mads_limited_settings() else self._mads_full_desc
      self._mads_toggle.set_description(f"<b>{mads_main_desc}</b><br><br>{self._mads_base_desc}")
    else:
      self._mads_toggle.set_description(f"<b>{self._mads_check_compat_desc}</b><br><br>{self._mads_base_desc}")

    self._mads_toggle.action_item.set_enabled(ui_state.is_offroad())
    self._mads_settings_button.action_item.set_enabled(ui_state.is_offroad() and self._mads_toggle.action_item.get_state())
    self._blinker_control_options.set_visible(self._blinker_control_toggle.action_item.get_state())
    self._blinker_reengage_delay.set_visible(self._blinker_control_toggle.action_item.get_state())

    enforce_torque_enabled = self._torque_control_toggle.action_item.get_state()
    nnlc_enabled = self._nnlc_toggle.action_item.get_state()
    if enforce_torque_enabled and nnlc_enabled:
      self._torque_control_toggle.action_item.set_state(False)
      self._nnlc_toggle.action_item.set_state(False)
      enforce_torque_enabled = False
      nnlc_enabled = False
    jerk_aware_enabled = ui_state.params.get_bool("LateralJerkTorqueController")
    self._nnlc_toggle.action_item.set_enabled(ui_state.is_offroad() and torque_allowed and not enforce_torque_enabled and not jerk_aware_enabled)
    self._torque_control_toggle.action_item.set_enabled(ui_state.is_offroad() and torque_allowed and not nnlc_enabled)
    self._torque_customization_button.action_item.set_enabled(self._torque_control_toggle.action_item.get_state())
    if self._nnlc_blend is not None:
      self._nnlc_blend.set_visible(nnlc_enabled)

  def _render(self, rect):
    if self._current_panel == PanelType.LANE_CHANGE:
      self._lane_change_settings_layout.render(rect)
    elif self._current_panel == PanelType.MADS:
      self._mads_settings_layout.render(rect)
    elif self._current_panel == PanelType.TORQUE_CONTROL:
      self._torque_control_layout.render(rect)
    else:
      self._scroller.render(rect)

  def show_event(self):
    self._set_current_panel(PanelType.STEERING)
    self._scroller.show_event()
