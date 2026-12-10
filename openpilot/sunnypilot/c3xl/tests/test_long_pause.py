"""snjvirtual C3XL: the Resume press after a brake pause of long control, the turn signal request, and their settings files."""
import pytest

from openpilot.sunnypilot.c3xl import long_pause, settings as c3xl_settings
from openpilot.sunnypilot.c3xl.long_pause import BrakeResume, turn_signals


@pytest.fixture
def extra(tmp_path, monkeypatch):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  return tmp_path


def test_resume_is_asked_for_after_a_brake_release_while_the_cruise_is_off():
  r = BrakeResume()
  assert not r.update(0.0, False, False, True, False, False)  # nothing braked
  assert not r.update(1.0, True, False, True, False, False)   # braking: no resume yet
  assert r.update(2.0, False, False, True, False, False)       # released: ask for the Resume press
  assert r.update(2.0 + long_pause.RESUME_HOLD_S - 0.1, False, False, True, False, False)
  assert not r.update(2.0 + long_pause.RESUME_HOLD_S + 0.1, False, False, True, False, False)  # the hold is over


def test_no_resume_when_the_cruise_is_back_on_gas_or_stop_or_disengaged():
  for kwargs in ({"cruise_enabled": True}, {"gas": True}, {"should_stop": True}, {"enabled": False}):
    r = BrakeResume()
    args = {"now": 0.0, "brake": True, "gas": False, "enabled": True, "cruise_enabled": False, "should_stop": False}
    r.update(**args)
    args.update(now=1.0, brake=False)
    args.update(kwargs)
    assert not r.update(**args), kwargs


def test_a_release_at_standstill_resumes_when_planner_does_not_stop():
  r = BrakeResume()
  r.update(0.0, True, False, True, False, False)  # braked at a stop
  assert r.update(0.5, False, False, True, False, False)


def test_reset_forgets_a_pending_resume():
  r = BrakeResume()
  r.update(0.0, True, False, True, False, False)
  r.reset()
  assert not r.update(0.5, False, False, True, False, False)


def test_test_side_only_when_stopped_and_not_engaged(extra, monkeypatch):
  monkeypatch.setattr(long_pause.c3xl_settings, "turn_signal_control_enabled", lambda: False)
  assert turn_signals(False, False, "left", True, False) == (True, False)
  assert turn_signals(False, False, "right", True, False) == (False, True)
  assert turn_signals(False, False, "left", False, False) == (False, False)  # moving
  assert turn_signals(False, False, "left", True, True) == (False, False)    # engaged


def test_lane_change_signal_only_when_settings_allow_it(extra):
  assert turn_signals(True, False, None, False, True) == (False, False)
  c3xl_settings.set_turn_signal_control_enabled(True)
  assert turn_signals(True, False, None, False, True) == (True, False)
  assert turn_signals(False, True, None, False, True) == (False, True)


def test_turn_signal_test_request_is_fresh_for_a_few_seconds(extra, monkeypatch):
  now = [1000.0]
  monkeypatch.setattr(c3xl_settings.time, "monotonic", lambda: now[0])
  assert c3xl_settings.turn_signal_test() is None
  c3xl_settings.set_turn_signal_test("left")
  assert c3xl_settings.turn_signal_test() == "left"
  now[0] += c3xl_settings.TURN_SIGNAL_TEST_S + 0.1
  assert c3xl_settings.turn_signal_test() is None
  c3xl_settings.set_turn_signal_test("off")
  assert c3xl_settings.turn_signal_test() is None
  c3xl_settings.set_turn_signal_test("up")  # not a side: ignored
  assert not (extra / "TurnSignalTest").exists() or c3xl_settings.turn_signal_test() is None


def test_brake_pause_is_on_unless_switched_off_and_the_lane_signal_is_off_unless_on(extra):
  assert c3xl_settings.brake_pause_long_enabled()
  c3xl_settings.set_brake_pause_long_enabled(False)
  assert not c3xl_settings.brake_pause_long_enabled()
  c3xl_settings.set_brake_pause_long_enabled(True)
  assert c3xl_settings.brake_pause_long_enabled()
  assert not c3xl_settings.turn_signal_control_enabled()
  c3xl_settings.set_turn_signal_control_enabled(True)
  assert c3xl_settings.turn_signal_control_enabled()
  c3xl_settings.set_turn_signal_control_enabled(False)
  assert not c3xl_settings.turn_signal_control_enabled()


def test_a_brake_pause_is_not_a_controls_mismatch():
  from openpilot.sunnypilot.c3xl.long_pause import mismatch_count
  n = 0
  for _ in range(500):  # 5 s of braking: the panda has control off on purpose
    n = mismatch_count(n, True, True, True)
  assert n == 0
  for _ in range(10):  # the release: the panda gives control back within a few frames
    n = mismatch_count(n, True, True, False)
  assert n == 10


def test_a_panda_that_does_not_give_control_back_still_ends_in_the_mismatch():
  from openpilot.sunnypilot.c3xl.long_pause import mismatch_count
  n = 0
  for _ in range(200):
    n = mismatch_count(n, True, True, False)
  assert n >= 200  # selfdrived raises controlsMismatch at 200


def test_the_mismatch_count_is_as_before_otherwise():
  from openpilot.sunnypilot.c3xl.long_pause import mismatch_count
  assert mismatch_count(5, False, True, False) == 0  # disengaged: cleared
  assert mismatch_count(5, True, False, False) == 5  # agreeing again: kept (as upstream)
  assert mismatch_count(5, True, True, False) == 6
