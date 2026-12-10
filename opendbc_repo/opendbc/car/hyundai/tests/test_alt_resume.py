"""snjvirtual C3XL: the Resume press for cars with alt buttons (CRUISE_BUTTONS_ALT, 0x1AA)."""
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car.hyundai import hyundaicanfd
from opendbc.car.hyundai.values import Buttons, HyundaiFlags

CAN = SimpleNamespace(ECAN=1, CAM=2)
LAST = {"CHECKSUM": 0, "COUNTER": 7, "DISTANCE_UNIT": 1, "SET_ME_1": 1, "ADAPTIVE_CRUISE_MAIN_BTN": 0, "CRUISE_BUTTONS": 0, "LDA_BTN": 0}


def msg(flags, counter=8):
  packer = CANPacker("hyundai_canfd_generated")
  return hyundaicanfd.create_alt_buttons(packer, SimpleNamespace(flags=flags), CAN, LAST, counter, Buttons.RES_ACCEL)


def test_resume_is_0x1aa_on_the_camera_bus_for_cars_without_lka_steering():
  addr, dat, bus = msg(HyundaiFlags.CANFD_ALT_BUTTONS.value)
  assert addr == 0x1AA and bus == CAN.CAM and len(dat) == 16
  assert (dat[4] >> 4) & 0x7 == Buttons.RES_ACCEL  # CRUISE_BUTTONS, bits 36-38
  assert dat[2] == 8  # COUNTER, bits 16-23


def test_the_car_with_lka_steering_uses_the_ecan_bus():
  assert msg((HyundaiFlags.CANFD_ALT_BUTTONS | HyundaiFlags.CANFD_LKA_STEER_MSG).value)[2] == CAN.ECAN


def test_the_counter_wraps_at_256():
  assert msg(HyundaiFlags.CANFD_ALT_BUTTONS.value, counter=256)[1][2] == 0


def test_the_other_fields_of_the_last_message_are_kept():
  dat = msg(HyundaiFlags.CANFD_ALT_BUTTONS.value)[1]
  assert (dat[3] >> 4) & 0x3 == 1  # SET_ME_1, bits 28-29 as in the last message
