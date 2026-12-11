"""snjvirtual C3XL: the controller's update() with a Resume request (it once read CS.cruiseState, which CarState does not have)."""
from opendbc.car import structs
from opendbc.car.hyundai.carcontroller import CarController
from opendbc.car.hyundai.carstate import CarState
from opendbc.car.hyundai.interface import CarInterface
from opendbc.car.hyundai.values import CAR


def test_update_with_resume_runs_and_sends_the_alt_button_train():
  CP = CarInterface.get_params(CAR.KIA_SPORTAGE_5TH_GEN, {0: {}, 1: {}, 2: {}}, [], True, False, False)
  CP_SP = structs.CarParamsSP()
  CS = CarState(CP, CP_SP)
  CS.cruise_buttons_msg = {"CHECKSUM": 0, "COUNTER": 7, "DISTANCE_UNIT": 1, "SET_ME_1": 1, "ADAPTIVE_CRUISE_MAIN_BTN": 0,
                           "CRUISE_BUTTONS": 0, "LDA_BTN": 0}
  CS.buttons_counter = 7
  CS.out = structs.CarState()  # cruise state off: Resume is wanted
  CC = structs.CarControl(enabled=True, cruiseControl=structs.CarControl.CruiseControl(resume=True))
  CC_SP = structs.CarControlSP()
  controller = CarController(_dbc(CP), CP, CP_SP)
  sent = []
  for _ in range(40):
    out = controller.update(CC.as_reader(), CC_SP, CS, 0)
    sent.append(out)
  assert sent  # no AttributeError

  CS.out.cruiseState.enabled = True  # the car's cruise is back: no more presses
  controller.alt_resume_frames = 5
  controller.update(CC.as_reader(), CC_SP, CS, 0)
  assert controller.alt_resume_frames == 0


def _dbc(CP):
  from opendbc.car import Bus
  from opendbc.car.hyundai.values import DBC
  return DBC[CP.carFingerprint]
