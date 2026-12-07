"""Exit and turn chimes: 3 km before a motorway exit, 400 m before a turn, once per maneuver, through the real beeper loop."""
import sys
import types

import pytest

from openpilot.sunnypilot.c3xl import beep
from openpilot.sunnypilot.c3xl.nav_prompts import NavPrompter, is_highway_maneuver

FWY = 110 / 3.6
TOWN = 40 / 3.6


def drive(p, distances, mtype="turn", modifier="left", text="Zhongzheng Rd", v=TOWN, limit=0.0):
  """Feed a drive toward a maneuver; the distances at which a chime came."""
  return [d for d in distances if p.update(True, d, mtype, modifier, text, v, limit)]


def test_a_street_turn_chimes_once_at_400_m():
  p = NavPrompter()
  fired = drive(p, [2000, 1200, 800, 450, 401, 399, 380, 300, 200, 100, 50, 10])
  assert fired == [399]


def test_a_motorway_exit_chimes_once_at_3_km():
  p = NavPrompter()
  fired = drive(p, [9000, 5000, 3200, 3001, 2999, 2500, 1000, 400, 100], "off ramp", "right", "Exit 35", FWY, 110 / 3.6)
  assert fired == [2999]


def test_the_kind_says_which_distance_applied():
  p = NavPrompter()
  assert p.update(True, 5000, "off ramp", "right", "Exit 12", FWY) is None
  assert p.update(True, 2990, "off ramp", "right", "Exit 12", FWY) == "highway"
  q = NavPrompter()
  assert q.update(True, 405, "turn", "left", "Main St", TOWN) is None
  assert q.update(True, 395, "turn", "left", "Main St", TOWN) == "street"


def test_motorway_speed_or_a_motorway_speed_limit_makes_a_turn_a_motorway_matter():
  assert is_highway_maneuver("turn", FWY, 0.0)
  assert is_highway_maneuver("turn", TOWN, 100 / 3.6)  # slow in a jam, but the road is signed for it
  assert is_highway_maneuver("off ramp", 3.0, 0.0)  # an exit is an exit, even in a crawl
  assert is_highway_maneuver("fork", 65 / 3.6, 0.0) and not is_highway_maneuver("fork", 40 / 3.6, 50 / 3.6)
  assert not is_highway_maneuver("turn", 70 / 3.6, 60 / 3.6)


def test_the_next_maneuver_chimes_again_and_a_repeat_of_the_same_kind_too():
  p = NavPrompter()
  assert drive(p, [500, 390, 200, 20]) == [390]
  assert drive(p, [900, 600, 380, 100, 10]) == [380]  # a different turn: chimes again
  assert drive(p, [120, 100, 50]) == [120]  # the same text and side again, 110 m after the last one: its own chime, at once


def test_a_turn_first_seen_inside_the_distance_chimes_at_once_and_only_once():
  p = NavPrompter()
  assert p.update(True, 300, "turn", "right", "A St") == "street"  # e.g. after a reroute
  assert p.update(True, 295, "turn", "right", "A St") is None
  assert p.update(True, 305, "turn", "right", "A St") is None  # GPS noise doesn't re-arm it


def test_noise_around_the_threshold_does_not_chime_twice():
  p = NavPrompter()
  assert drive(p, [420, 405, 399, 402, 396, 410, 398]) == [399]


def test_maneuvers_that_need_nothing_from_the_driver_are_silent():
  for mtype in ("depart", "arrive", "continue", "new name", "notification", "merge", ""):
    assert drive(NavPrompter(), [3000, 400, 100], mtype) == []


def test_no_route_resets_everything():
  p = NavPrompter()
  assert drive(p, [500, 390]) == [390]
  assert p.update(False, 0.0, "", "", "") is None
  assert drive(p, [500, 390]) == [390]  # a new route: the same turn is announced again


class StopLoop(Exception):
  pass


def run_beep_loop(monkeypatch, steps):
  """beep.main() for real with a scripted message bus; `steps` are (navInstruction fields, vEgo, valid). Returns the beeps that played."""
  import importlib
  played = []

  class FakeBeeper(beep.Beeper):
    def enable_gpio(self):
      pass

    def tune(self, steps):
      played.append(steps)
  monkeypatch.setattr(beep, "Beeper", FakeBeeper)
  monkeypatch.setattr(beep.threading, "Thread", lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args)))

  class SM:
    def __init__(self, services):
      self.i = -1
      self.updated = dict.fromkeys(services, False)
      self.alive = dict.fromkeys(services, True)
      self.valid = dict.fromkeys(services, True)
      self.data = {"carState": types.SimpleNamespace(vEgo=0.0)}

    def update(self, timeout=0):
      self.i += 1
      if self.i >= len(steps):
        raise StopLoop
      fields, v_ego, valid = steps[self.i]
      self.updated["navInstruction"] = True
      self.valid["navInstruction"] = valid
      self.data["navInstruction"] = types.SimpleNamespace(**fields)
      self.data["carState"].vEgo = v_ego

    def __getitem__(self, key):
      return self.data[key]

  class Ratekeeper:
    def __init__(self, *a, **k):
      pass

    def keep_time(self):
      pass
  fake_messaging = types.ModuleType("openpilot.cereal.messaging")
  fake_messaging.SubMaster = SM
  monkeypatch.setitem(sys.modules, "openpilot.cereal.messaging", fake_messaging)
  import openpilot.cereal
  monkeypatch.setattr(openpilot.cereal, "messaging", fake_messaging, raising=False)
  monkeypatch.setattr(importlib.import_module("openpilot.common.realtime"), "Ratekeeper", Ratekeeper)
  with pytest.raises(StopLoop):
    beep.main()
  return played


def nav(distance, mtype="turn", modifier="left", text="Main St", limit=0.0):
  return {"maneuverDistance": distance, "maneuverType": mtype, "maneuverModifier": modifier, "maneuverPrimaryText": text, "speedLimit": limit}


def test_navigation_events_are_silent_by_default(monkeypatch, tmp_path):
  monkeypatch.setattr(beep, "NAV_BEEP_FILE", tmp_path / "NavBeepEnabled")
  steps = [(nav(d), 11.0, True) for d in (900, 500, 390, 380, 200)]
  assert run_beep_loop(monkeypatch, steps) == []
  steps = [(nav(d, "off ramp", "right", "Exit 35"), 30.0, True) for d in (5000, 3100, 2990, 2000, 500)]
  assert run_beep_loop(monkeypatch, steps) == []


def test_the_real_beeper_loop_plays_the_chime_once_per_maneuver(monkeypatch, tmp_path):
  monkeypatch.setattr(beep, "NAV_BEEP_FILE", tmp_path / "NavBeepEnabled")
  (tmp_path / "NavBeepEnabled").touch()  # opted back in
  steps = [(nav(d), 11.0, True) for d in (900, 500, 390, 380, 200)]
  played = run_beep_loop(monkeypatch, steps)
  assert played == [beep.NAV_PROMPT_TUNE]
  steps = [(nav(d, "off ramp", "right", "Exit 35"), 30.0, True) for d in (5000, 3100, 2990, 2000, 500)]
  assert run_beep_loop(monkeypatch, steps) == [beep.NAV_PROMPT_TUNE]
  assert run_beep_loop(monkeypatch, [(nav(300), 11.0, False)] * 3) == []  # no route: nothing


def test_the_chime_is_silent_when_the_alert_beeper_is_off(monkeypatch, tmp_path):
  writes = []
  monkeypatch.setattr(beep, "DISABLED_FILE", tmp_path / "BeepDisabled")
  (tmp_path / "BeepDisabled").touch()
  b = beep.Beeper(write=lambda path, value: writes.append((path, value)), sleep=lambda s: None)
  b.tune(beep.NAV_PROMPT_TUNE)
  assert not any(v == "1" for _, v in writes)
  (tmp_path / "BeepDisabled").unlink()
  b.tune(beep.NAV_PROMPT_TUNE)
  assert sum(v == "1" for _, v in writes) == 2  # two beeps


def test_the_tune_differs_from_the_other_patterns():
  assert beep.NAV_PROMPT_TUNE != beep.SPEED_CAMERA_TUNE and len(beep.NAV_PROMPT_TUNE) == 2
