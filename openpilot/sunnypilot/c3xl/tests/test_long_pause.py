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


def test_test_side_only_when_stopped_and_not_engaged():
  assert turn_signals("left", True, False) == (True, False)
  assert turn_signals("right", True, False) == (False, True)
  assert turn_signals("left", False, False) == (False, False)  # moving
  assert turn_signals("left", True, True) == (False, False)    # engaged
  assert turn_signals(None, True, False) == (False, False)


def test_no_signal_follows_the_models_lane_change_any_more():
  """The car reports our own signal as the driver's: a lane-change-following request kept the lane change, and so the signal, alive
  for ever after the stalk went off."""
  import inspect
  assert list(inspect.signature(turn_signals).parameters) == ["test_side", "standstill", "enabled"]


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


def test_the_resume_hold_waits_out_a_gas_press_after_the_release():
  r = BrakeResume()
  r.update(0.0, True, False, True, False, False)
  assert r.update(0.5, False, False, True, False, False)
  assert not r.update(1.0, False, True, True, False, False)  # gas: no press now
  assert not r.update(6.0, False, True, True, False, False)  # still gas, 6 s after the release: the hold is kept open
  assert r.update(6.5, False, False, True, False, False)     # gas released: the Resume is asked for now
  assert not r.update(10.0, False, False, True, False, False)  # then the normal 3 s hold ends


def test_the_resume_hold_is_capped_when_the_gas_stays_down():
  r = BrakeResume()
  r.update(0.0, True, False, True, False, False)
  r.update(0.5, False, False, True, False, False)
  for t in range(1, 60):
    r.update(float(t), False, True, True, False, False)  # gas for a minute
  assert not r.update(61.0, False, False, True, False, False)


def test_the_watch_ends_long_when_the_cruise_does_not_come_back():
  from openpilot.sunnypilot.c3xl.long_pause import ResumeWatch
  w = ResumeWatch()
  assert not w.update(0.0, True, True, False, False, False)   # braking
  assert not w.update(1.0, True, False, False, False, False)  # released, cruise off: waiting
  assert not w.update(4.9, True, False, False, False, False)
  assert w.update(5.1, True, False, False, False, False)      # 4 s with no cruise: end long control


def test_the_watch_is_quiet_when_the_cruise_comes_back_or_it_never_dropped():
  from openpilot.sunnypilot.c3xl.long_pause import ResumeWatch
  w = ResumeWatch()
  w.update(0.0, True, True, False, True, False)
  assert not w.update(1.0, True, False, False, True, False)  # a short brake: the cruise stayed on
  w.update(2.0, True, True, False, False, False)
  w.update(3.0, True, False, False, False, False)
  assert not w.update(3.5, True, False, False, True, False)  # the Resume worked
  assert not w.update(30.0, True, False, False, True, False)


def test_the_watch_ends_long_quickly_at_a_standstill():
  from openpilot.sunnypilot.c3xl.long_pause import ResumeWatch
  w = ResumeWatch()
  w.update(0.0, True, True, False, False, True)
  assert not w.update(1.0, True, False, False, False, True)
  assert w.update(2.6, True, False, False, False, True)  # 1.5 s after the release at a stop


def test_the_watch_does_not_count_the_gas_and_ignores_a_normal_engage():
  from openpilot.sunnypilot.c3xl.long_pause import ResumeWatch
  w = ResumeWatch()
  w.update(0.0, True, True, False, False, False)
  w.update(1.0, True, False, False, False, False)
  assert not w.update(10.0, True, False, True, False, False)  # gas: not counted
  assert not w.update(12.0, True, False, True, False, False)
  assert not w.update(13.0, True, False, False, False, False)  # the count starts at the gas release
  assert w.update(17.5, True, False, False, False, False)
  w2 = ResumeWatch()
  # engaging with the stock cruise still coming up (no brake pause happened) never trips the watch
  for t in range(20):
    assert not w2.update(float(t), True, False, False, False, True)


def test_a_turn_signal_test_request_from_an_earlier_boot_never_replays(extra, monkeypatch):
  """Dec 11 logs: the stamp 'left 51.119' of an earlier boot replayed the 4 s test at 51-55 s of uptime of every later boot."""
  monkeypatch.setattr(c3xl_settings.time, "monotonic", lambda: 51.5)
  (extra / "TurnSignalTest").write_text("left 51.119")  # the old format, no boot id
  assert c3xl_settings.turn_signal_test() is None
  (extra / "TurnSignalTest").write_text("left 51.119 some-other-boot")
  assert c3xl_settings.turn_signal_test() is None
  monkeypatch.setattr(c3xl_settings, "_boot_id", lambda: "this-boot")
  c3xl_settings.set_turn_signal_test("left")
  assert c3xl_settings.turn_signal_test() == "left"
  monkeypatch.setattr(c3xl_settings, "_boot_id", lambda: "next-boot")  # the same stamp, the next boot
  assert c3xl_settings.turn_signal_test() is None
