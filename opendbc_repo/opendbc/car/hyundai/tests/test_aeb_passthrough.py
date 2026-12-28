"""snjvirtual C3XL: camera SCC long with the panda forwarding the camera's ADRV_0x160: openpilot sends no 0x160, and its SCC_CONTROL
carries the two fields the camera's own sets. Without the flag (older firmware) everything stays as before."""
from opendbc.car import structs
from opendbc.car.hyundai.carcontroller import CarController
from opendbc.car.hyundai.interface import CarInterface
from opendbc.car.hyundai.values import CAR, HyundaiFlags
from opendbc.sunnypilot.car.hyundai.values import HyundaiFlagsSP


def sent(flags_sp: int):
  from opendbc.car.hyundai.carstate import CarState
  from opendbc.car.hyundai.values import DBC
  CP = CarInterface.get_params(CAR.KIA_SPORTAGE_5TH_GEN, {0: {}, 1: {}, 2: {}}, [], True, False, False)  # alpha long on
  assert CP.flags & HyundaiFlags.CANFD_CAMERA_SCC and CP.openpilotLongitudinalControl
  CP_SP = structs.CarParamsSP()
  CP_SP.flags = int(flags_sp)
  CS = CarState(CP, CP_SP)
  CS.out = structs.CarState()
  controller = CarController(DBC[CP.carFingerprint], CP, CP_SP)
  CC, CC_SP = structs.CarControl(enabled=True), structs.CarControlSP()
  msgs = []
  for _ in range(10):
    _, out = controller.update(CC.as_reader(), CC_SP, CS, 0)
    msgs += [(m[0], m[1]) for m in out]
  return controller, msgs


def test_no_openpilot_aeb_status_with_the_forwarding_firmware():
  cc, msgs = sent(HyundaiFlagsSP.AEB_PASSTHROUGH)
  assert cc.aeb_passthrough
  assert not any(a == 0x160 for a, _ in msgs)
  assert any(a == 0x1A0 for a, _ in msgs)  # SCC_CONTROL still openpilot's


def test_older_firmware_keeps_openpilots_aeb_status():
  cc, msgs = sent(0)
  assert not cc.aeb_passthrough
  assert any(a == 0x160 for a, _ in msgs)


def test_scc_control_carries_the_cameras_fields_only_with_the_flag():
  from opendbc.can import CANParser
  from opendbc.car.hyundai.values import DBC
  from opendbc.car import Bus
  for flag, expect in ((HyundaiFlagsSP.AEB_PASSTHROUGH, (204.6, 0x100)), (0, (0.0, 0))):
    _, msgs = sent(flag)
    data = [d for a, d in msgs if a == 0x1A0][-1]
    cp = CANParser(DBC[CAR.KIA_SPORTAGE_5TH_GEN][Bus.pt], [("SCC_CONTROL", 0)], 0)
    cp.update([(0, [(0x1A0, data, 0)])])
    assert round(cp.vl["SCC_CONTROL"]["NEW_SIGNAL_15"], 1) == expect[0] and cp.vl["SCC_CONTROL"]["ZEROS_6"] == expect[1]
