"""snjvirtual/sp: the camera's limit fills the resolver's car source only when the car reports none and speedvisiond is live."""
from types import SimpleNamespace

from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.vision_slot import car_or_vision_speed_limit, plausible_vision_limit

K = 1 / 3.6


class FakeSM:
  def __init__(self, car=0., vision=None, seen=True, alive=True, valid=True, country=''):
    self.data = {'carStateSP': SimpleNamespace(speedLimit=car)}
    self.seen, self.alive, self.valid = {}, {}, {}
    if vision is not None:
      self.data['speedVisionSP'] = SimpleNamespace(speedLimit=vision, rawSignCountry=country)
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


def test_taiwan_rejects_values_it_never_signs():
  assert not plausible_vision_limit(120 * K, None, "TW")
  assert not plausible_vision_limit(15 * K, None, "TW")
  assert plausible_vision_limit(110 * K, None, "TW")
  assert plausible_vision_limit(120 * K, None, "CH")


def test_big_drop_at_speed_is_ignored_until_the_car_slows():
  assert not plausible_vision_limit(20 * K, 90 * K, "TW")  # a 90 read as 20 on the freeway
  assert not plausible_vision_limit(30 * K, 90 * K, "TW")
  assert plausible_vision_limit(50 * K, 90 * K, "TW")
  assert plausible_vision_limit(30 * K, 45 * K, "TW")  # below the guard speed
  assert plausible_vision_limit(30 * K, 60 * K, "TW")  # driven down to it


def test_slot_applies_the_filter():
  assert car_or_vision_speed_limit(FakeSM(vision=120 * K, country="TW")) == 0.
  assert car_or_vision_speed_limit(FakeSM(vision=20 * K, country="TW"), True, 90 * K) == 0.
  assert abs(car_or_vision_speed_limit(FakeSM(vision=60 * K, country="TW"), True, 90 * K) - 60 * K) < 1e-6
  assert car_or_vision_speed_limit(FakeSM(car=20 * K, vision=20 * K, country="TW"), True, 90 * K) == 20 * K  # car's own kept
