"""snjvirtual/sp: the camera's limit fills the resolver's car source only when the car reports none and speedvisiond is live."""
from types import SimpleNamespace

from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.vision_slot import car_or_vision_speed_limit


class FakeSM:
  def __init__(self, car=0., vision=None, seen=True, alive=True, valid=True):
    self.data = {'carStateSP': SimpleNamespace(speedLimit=car)}
    self.seen, self.alive, self.valid = {}, {}, {}
    if vision is not None:
      self.data['speedVisionSP'] = SimpleNamespace(speedLimit=vision)
      self.seen['speedVisionSP'], self.alive['speedVisionSP'], self.valid['speedVisionSP'] = seen, alive, valid

  def __getitem__(self, key):
    return self.data[key]


def test_car_wins_when_reported():
  assert car_or_vision_speed_limit(FakeSM(car=27.8, vision=13.9)) == 27.8


def test_vision_fills_when_car_reports_none():
  assert car_or_vision_speed_limit(FakeSM(car=0., vision=13.9)) == 13.9


def test_no_vision_service_gives_zero():
  assert car_or_vision_speed_limit(FakeSM(car=0.)) == 0.


def test_stale_or_invalid_vision_is_ignored():
  for kw in ({'seen': False}, {'alive': False}, {'valid': False}):
    assert car_or_vision_speed_limit(FakeSM(car=0., vision=13.9, **kw)) == 0.


def test_vision_unsure_is_zero_and_never_negative():
  assert car_or_vision_speed_limit(FakeSM(car=0., vision=0.)) == 0.
  assert car_or_vision_speed_limit(FakeSM(car=0., vision=-1.)) == 0.


def test_assist_needs_opt_in(tmp_path):
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import vision_slot as vs
  path = tmp_path / "VisionSpeedLimitAssist"
  assert not vs.vision_assist_opt_in(path)
  assert vs.vision_allowed(1, False) and vs.vision_allowed(2, False)  # info / warning
  assert not vs.vision_allowed(3, False) and vs.vision_allowed(3, True)  # assist only with the opt-in
  vs.set_vision_assist_opt_in(True, path)
  assert vs.vision_assist_opt_in(path)
  vs.set_vision_assist_opt_in(False, path)
  assert not vs.vision_assist_opt_in(path)
  assert car_or_vision_speed_limit(FakeSM(car=0., vision=13.9), allow_vision=False) == 0.
  assert car_or_vision_speed_limit(FakeSM(car=27.8, vision=13.9), allow_vision=False) == 27.8
