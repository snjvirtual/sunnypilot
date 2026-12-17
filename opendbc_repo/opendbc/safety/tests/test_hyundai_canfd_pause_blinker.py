#!/usr/bin/env python3
"""snjvirtual C3XL: the Hyundai CAN-FD long mode pauses control on a brake press and gives it back on release (only while the host
is still engaged). A turn signal request (SPAS2 BLINKER_CONTROL) passes only for the values 0 / 3 / 4, and only while openpilot
controls the car (off is always allowed)."""
import unittest

from opendbc.car.hyundai.values import HyundaiSafetyFlags
from opendbc.car.structs import CarParams
from opendbc.safety.tests.common import CANPackerSafety
from opendbc.safety.tests.libsafety import libsafety_py

SAFETY_MODEL = CarParams.SafetyModel.hyundaiCanfd
DBC = "hyundai_canfd_generated"
PT_BUS = 0
CRUISE_BUTTON_CANCEL = 4
BLINK_LEFT, BLINK_RIGHT, BLINK_OFF = 3, 4, 0
TX_BUSES = (0, 1, 2)


class TestHyundaiCanfdPauseBlinker(unittest.TestCase):

  def setUp(self):
    self.safety = libsafety_py.libsafety
    self.packer = CANPackerSafety(DBC)
    self.set_mode(HyundaiSafetyFlags.LONG)

  def set_mode(self, flags):
    self.safety.set_safety_hooks(SAFETY_MODEL, flags)
    self.safety.init_tests()

  def _rx(self, msg):
    return self.safety.safety_rx_hook(msg)

  def _tx(self, msg):
    return self.safety.safety_tx_hook(msg)

  def _brake(self, pressed):
    return self.packer.make_can_msg_safety("TCS", PT_BUS, {"DriverBraking": int(pressed)})

  def _speed(self, speed):
    return self.packer.make_can_msg_safety("WHEEL_SPEEDS", PT_BUS, {f"WHL_Spd{p}Val": speed * 0.03125 for p in ["FL", "FR", "RL", "RR"]})

  def _cancel(self):
    return self.packer.make_can_msg_safety("CRUISE_BUTTONS", PT_BUS, {"CRUISE_BUTTONS": CRUISE_BUTTON_CANCEL, "SET_ME_1": 1})

  def _blinker(self, value, bus):
    return self.packer.make_can_msg_safety("SPAS2", bus, {"BLINKER_CONTROL": value})

  def _engaged_and_moving(self):
    self.safety.set_controls_allowed(1)
    self.safety.set_heartbeat_engaged(1)
    self._rx(self._speed(100))

  def test_brake_pauses_and_release_resumes_while_engaged(self):
    self._engaged_and_moving()
    self._rx(self._brake(True))
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertTrue(self.safety.get_brake_pause_pending())
    self._rx(self._brake(False))
    self.assertTrue(self.safety.get_controls_allowed())
    self.assertFalse(self.safety.get_brake_pause_pending())

  def test_still_braking_keeps_control_paused(self):
    self._engaged_and_moving()
    self._rx(self._brake(True))
    for _ in range(20):
      self._rx(self._speed(100))
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertTrue(self.safety.get_brake_pause_pending())

  def test_brake_at_standstill_then_release_resumes(self):
    self._engaged_and_moving()
    self._rx(self._speed(0))
    self._rx(self._brake(True))
    self.assertFalse(self.safety.get_controls_allowed())
    self._rx(self._brake(False))
    self.assertTrue(self.safety.get_controls_allowed())

  def test_release_does_not_resume_when_host_disengaged(self):
    self._engaged_and_moving()
    self.safety.set_heartbeat_engaged(0)
    self._rx(self._brake(True))
    self._rx(self._brake(False))
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertFalse(self.safety.get_brake_pause_pending())

  def test_cancel_during_the_pause_ends_it(self):
    self._engaged_and_moving()
    self._rx(self._brake(True))
    self._rx(self._cancel())
    self._rx(self._brake(False))
    self.assertFalse(self.safety.get_controls_allowed())

  def test_no_pause_without_control(self):
    self.safety.set_controls_allowed(0)
    self.safety.set_heartbeat_engaged(1)
    self._rx(self._speed(100))
    self._rx(self._brake(True))
    self._rx(self._brake(False))
    self.assertFalse(self.safety.get_controls_allowed())
    self.assertFalse(self.safety.get_brake_pause_pending())

  def test_no_pause_in_lateral_only_mode(self):
    self.set_mode(0)
    self._engaged_and_moving()
    self._rx(self._brake(True))
    self._rx(self._brake(False))
    self.assertFalse(self.safety.get_controls_allowed())

  def _blinker_buses(self):
    return [b for b in TX_BUSES if self._tx(self._blinker(BLINK_LEFT, b))]

  def test_turn_signal_goes_out_on_the_car_bus_only(self):
    """The car bus (ECAN) is 0 for LFA steering (the Sportage) and 1 for LKA steering; the camera bus 2 is never allowed."""
    self.safety.set_controls_allowed(1)
    self.assertEqual(self._blinker_buses(), [0])
    self.set_mode(HyundaiSafetyFlags.LONG | HyundaiSafetyFlags.CAMERA_SCC | HyundaiSafetyFlags.CANFD_ALT_BUTTONS)
    self.safety.set_controls_allowed(1)
    self.assertEqual(self._blinker_buses(), [0])  # the Sportage's mode
    self.set_mode(HyundaiSafetyFlags.LONG | HyundaiSafetyFlags.CANFD_LKA_STEER_MSG)
    self.safety.set_controls_allowed(1)
    self.assertEqual(self._blinker_buses(), [1])

  def test_turn_signal_values_only_while_controlled(self):
    self._engaged_and_moving()
    allowed = self._blinker_buses()
    self.assertEqual(allowed, [0])
    for b in allowed:
      self.assertTrue(self._tx(self._blinker(BLINK_RIGHT, b)))
      self.assertTrue(self._tx(self._blinker(BLINK_OFF, b)))
      self.assertFalse(self._tx(self._blinker(1, b)))
      self.assertFalse(self._tx(self._blinker(2, b)))
      self.assertFalse(self._tx(self._blinker(5, b)))
    # not controlled and moving: refused
    self.safety.set_controls_allowed(0)
    self.safety.set_controls_allowed_lateral(0)
    for b in allowed:
      self.assertFalse(self._tx(self._blinker(BLINK_LEFT, b)))
    # steering only (MADS lateral control allowed, long off): allowed while moving
    self.safety.set_controls_allowed_lateral(1)
    for b in allowed:
      self.assertTrue(self._tx(self._blinker(BLINK_LEFT, b)))
      self.assertFalse(self._tx(self._blinker(2, b)))
    self.safety.set_controls_allowed_lateral(0)
    # not controlled and stopped: refused too (the Turn Signal Test that used this is removed), but "off" still goes out
    self._rx(self._speed(0))
    for b in allowed:
      self.assertFalse(self._tx(self._blinker(BLINK_LEFT, b)))
      self.assertFalse(self._tx(self._blinker(BLINK_RIGHT, b)))
      self.assertTrue(self._tx(self._blinker(BLINK_OFF, b)))


class TestHyundaiCanfdAltButtonsResume(unittest.TestCase):
  """The Sportage 5th gen is CAN-FD with camera SCC and alt buttons (0x1AA): the Resume after a brake pause is that message on bus 2,
  accepted only while control is allowed."""

  FLAGS = HyundaiSafetyFlags.LONG | HyundaiSafetyFlags.CAMERA_SCC | HyundaiSafetyFlags.CANFD_ALT_BUTTONS

  def setUp(self):
    self.safety = libsafety_py.libsafety
    self.packer = CANPackerSafety(DBC)
    self.safety.set_safety_hooks(SAFETY_MODEL, self.FLAGS)
    self.safety.init_tests()

  def _alt_button(self, button, bus=2):
    return self.packer.make_can_msg_safety("CRUISE_BUTTONS_ALT", bus, {"CRUISE_BUTTONS": button, "COUNTER": 5})

  def test_resume_passes_only_while_control_is_allowed(self):
    self.safety.set_controls_allowed(1)
    self.assertTrue(self.safety.safety_tx_hook(self._alt_button(1)))
    self.safety.set_controls_allowed(0)
    self.assertFalse(self.safety.safety_tx_hook(self._alt_button(1)))

  def test_set_needs_control_and_other_buses_are_refused(self):
    self.safety.set_controls_allowed(0)
    self.assertFalse(self.safety.safety_tx_hook(self._alt_button(2)))
    self.safety.set_controls_allowed(1)
    self.assertFalse(self.safety.safety_tx_hook(self._alt_button(1, bus=0)))
    self.assertFalse(self.safety.safety_tx_hook(self._alt_button(1, bus=1)))


if __name__ == "__main__":
  unittest.main()



def test_camera_scc_long_forwards_the_cameras_aeb_status_and_never_sends_its_own():
  """snjvirtual C3XL: the Sportage (camera SCC, alt buttons, openpilot long): the camera's ADRV_0x160 reaches the car, openpilot's
  own 0x160 (it showed the AEB-off light) is refused; SCC_CONTROL stays openpilot's."""
  safety = libsafety_py.libsafety
  packer = CANPackerSafety(DBC)
  safety.set_safety_hooks(SAFETY_MODEL, HyundaiSafetyFlags.LONG | HyundaiSafetyFlags.CAMERA_SCC | HyundaiSafetyFlags.CANFD_ALT_BUTTONS)
  safety.init_tests()
  assert safety.safety_fwd_hook(2, 0x160) == 0  # camera bus -> car: forwarded
  assert not safety.safety_tx_hook(packer.make_can_msg_safety("ADRV_0x160", 0, {}))  # openpilot may not send it
  assert safety.safety_fwd_hook(2, 0x1A0) == -1  # SCC_CONTROL is still openpilot's
  # radar SCC cars (openpilot disables the radar) still get openpilot's 0x160
  safety.set_safety_hooks(SAFETY_MODEL, HyundaiSafetyFlags.LONG)
  safety.init_tests()
  assert safety.safety_fwd_hook(2, 0x160) == -1
