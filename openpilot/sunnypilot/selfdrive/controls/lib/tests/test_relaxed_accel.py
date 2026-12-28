"""snjvirtual C3XL: Settings > Steering > Relaxed Acceleration. Off keeps Mr-One's Relaxed (no boost); Standard and Aggressive
lend Relaxed their boost. Other personalities are unchanged."""
import pytest

from openpilot.cereal import log
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost, get_accel_boost
from openpilot.sunnypilot.c3xl import settings as c3xl_settings

RELAXED = log.LongitudinalPersonality.relaxed
STANDARD = log.LongitudinalPersonality.standard
AGGRESSIVE = log.LongitudinalPersonality.aggressive


@pytest.fixture
def extra(tmp_path, monkeypatch):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  return tmp_path


def test_off_is_mr_ones_relaxed():
  assert get_accel_boost(RELAXED, 0) == (0.0, 0.0)


def test_levels_borrow_standard_and_aggressive_boosts():
  assert get_accel_boost(RELAXED, 1) == get_accel_boost(STANDARD)
  assert get_accel_boost(RELAXED, 2) == get_accel_boost(AGGRESSIVE)


def test_other_personalities_ignore_the_level():
  assert get_accel_boost(STANDARD, 2) == get_accel_boost(STANDARD, 0)
  assert get_accel_boost(AGGRESSIVE, 0) == get_accel_boost(AGGRESSIVE, 2)


def test_the_setting_is_a_file_with_three_levels(extra):
  assert c3xl_settings.relaxed_accel_level() == 0.0  # missing: off
  c3xl_settings.set_relaxed_accel_level(1.0)
  assert (extra / "RelaxedAccelLevel").read_text() == "1.0"
  assert c3xl_settings.relaxed_accel_level() == 1.0
  c3xl_settings.set_relaxed_accel_level(5.0)  # not a level: ignored
  assert c3xl_settings.relaxed_accel_level() == 1.0
  (extra / "RelaxedAccelLevel").write_text("junk")
  assert c3xl_settings.relaxed_accel_level() == 0.0


def _sm():
  pos = type("P", (), {"x": [0.0, 300.0], "t": [0.0, 10.0]})()
  return {"selfdriveState": type("S", (), {"personality": RELAXED})(),
          "modelV2": type("M", (), {"position": pos})(),
          "carState": type("C", (), {"vEgo": 28.0})()}


def test_the_boost_reads_the_level_from_the_file(extra):
  c3xl_settings.set_relaxed_accel_level(0.0)
  off = AccelBoost()
  off_out = [off.update(_sm(), 0.1, 0.0) for _ in range(200)][-1]
  c3xl_settings.set_relaxed_accel_level(2.0)
  on = AccelBoost()
  on_out = [on.update(_sm(), 0.1, 0.0) for _ in range(200)][-1]
  assert off.relaxed_level == 0 and on.relaxed_level == 2
  assert on_out > off_out + 0.1  # Aggressive's bias and gas share, with a clear road ahead
