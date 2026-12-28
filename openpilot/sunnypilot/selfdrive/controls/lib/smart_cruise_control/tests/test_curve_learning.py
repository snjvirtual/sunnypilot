"""snjvirtual C3XL: the curve speed limit learned from how the car takes its curves."""
import json

from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control import curve_learning as cl


CAP = 2.0  # the tests below are written against the old fixed limit; the cap is a setting now (see the cap tests at the end)


def new_learner(tmp_path, cap=CAP):
  return cl.CurveLearner(tmp_path / "c.json", cap=cap)


def curve(learner, t0, req=2.0, ratio=1.0, seconds=5.0, saturated=False, pressed=False, v=15.0):
  """One left curve asking `req` m/s^2 for `seconds`, the car turning `ratio` x that, then 2 s straight. Returns the end time."""
  t = t0
  while t < t0 + seconds:
    learner.update(t, True, v, req, req * ratio, saturated, pressed)
    t += 0.05
  while t < t0 + seconds + 2.0:
    learner.update(t, True, v, 0.1, 0.1, False, False)
    t += 0.05
  return t


def test_oversteer_lowers_the_limit_at_once(tmp_path):
  learner = new_learner(tmp_path)
  assert learner.a_lat == CAP
  curve(learner, 0.0, req=2.0, ratio=1.3)  # turned 30% tighter than asked at 2.0 m/s^2
  assert learner.a_lat == 2.0 - cl.BAD_MARGIN and "badly" in learner.last_verdict
  saved = json.loads((tmp_path / "c.json").read_text())
  assert saved["a_lat"] == 1.8 and abs(saved["deficit"] - 0.2) < 1e-9 and saved["cap"] == 2.0
  assert new_learner(tmp_path).a_lat == 1.8  # kept across restarts


def test_well_taken_curves_near_the_limit_raise_it_slowly_up_to_the_cap(tmp_path):
  learner = new_learner(tmp_path)
  t = 0.0
  t = curve(learner, t, req=2.0, ratio=1.3)  # one bad curve first: 1.8
  assert learner.a_lat == 1.8
  t = curve(learner, t, req=1.8)
  assert abs(learner.a_lat - (1.8 + cl.A_LAT_STEP)) < 1e-9
  for _ in range(40):
    t = curve(learner, t, req=learner.a_lat)
  assert learner.a_lat == CAP + 0.0 and learner.deficit == 0.0  # never above the cap


def test_gentle_curves_teach_nothing_and_short_ones_are_ignored(tmp_path):
  learner = new_learner(tmp_path)
  t = curve(learner, 0.0, req=1.2)  # well below the limit
  assert learner.a_lat == CAP and "no change" in learner.last_verdict
  curve(learner, t, req=2.0, ratio=1.5, seconds=1.0)  # 1 s: a wiggle, not a curve
  assert learner.a_lat == CAP
  assert not (tmp_path / "c.json").exists()


def test_the_torque_limit_or_the_driver_count_as_badly_taken(tmp_path):
  learner = new_learner(tmp_path)
  t = curve(learner, 0.0, req=2.2, saturated=True)
  assert learner.a_lat == 2.0  # min(2.0, 2.2 - 0.2)
  curve(learner, t, req=1.9, pressed=True)
  assert abs(learner.a_lat - 1.7) < 1e-9


def test_the_limit_never_drops_below_the_floor_and_a_bad_file_is_the_default(tmp_path):
  learner = new_learner(tmp_path)
  curve(learner, 0.0, req=1.2, ratio=2.0)
  assert learner.a_lat == cl.A_LAT_MIN
  (tmp_path / "bad.json").write_text("{")
  assert cl.load_a_lat(tmp_path / "bad.json", cap=CAP) == CAP
  (tmp_path / "high.json").write_text('{"a_lat": 9}')
  assert cl.load_a_lat(tmp_path / "high.json", cap=CAP) == CAP  # an old file above the old limit: no deficit, never above the cap
  (tmp_path / "nan.json").write_text('{"deficit": NaN}')
  assert cl.load_a_lat(tmp_path / "nan.json", cap=CAP) == CAP


def test_no_gyro_or_no_steering_teaches_nothing(tmp_path):
  learner = new_learner(tmp_path)
  for i in range(200):
    learner.update(i * 0.05, True, 15.0, 2.0, None, False, False)  # no gyro
    learner.update(i * 0.05, False, 15.0, 2.0, 3.0, False, False)  # openpilot not steering
  learner.update(20.0, True, 15.0, 0.0, 0.0, False, False)
  assert learner.a_lat == CAP and learner.curves == 0


def test_the_planner_feeds_the_learner_and_hands_the_limit_to_the_vision_curves(tmp_path):
  from types import SimpleNamespace as NS
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP

  planner = LongitudinalPlannerSP.__new__(LongitudinalPlannerSP)
  planner.curve_learner = new_learner(tmp_path)
  planner.scc = NS(vision=NS())
  planner._slow_in, planner._slow_in_read = 3.0, 1e18  # the Curve Slow-In setting, not re-read

  class SM:
    def __init__(self):
      self.data = {"deviceMotion": None}
      self.alive = {"deviceMotion": True}
      self.logMonoTime = {"modelV2": 0}

    def set(self, t, req_curv, yaw_down, v=15.0):
      self.logMonoTime["modelV2"] = int(t * 1e9)
      self.data.update(carState=NS(vEgo=v, steeringPressed=False), carControl=NS(latActive=True),
                       controlsState=NS(desiredCurvature=req_curv, lateralControlState=NS(which=lambda: "torqueState",
                                                                                          torqueState=NS(saturated=False))),
                       deviceMotion=NS(angularVelocityDevice=NS(z=yaw_down, valid=True)))

    def __getitem__(self, key):
      return self.data[key]
  sm = SM()
  t = 0.0
  curv = 2.0 / 15.0 ** 2  # 2 m/s^2 to the left at 15 m/s
  while t < 7.0:
    in_curve = t < 5.0
    sm.set(t, curv if in_curve else 0.0, -(1.3 * curv * 15.0) if in_curve else 0.0)  # left: z (down) negative; 30% too tight
    planner._update_curve_learning(sm)
    t += 0.05
  assert planner.curve_learner.a_lat == 1.8 and planner.scc.vision.a_lat_max == 1.8 and planner.scc.vision.slow_in_s == 3.0


def test_the_vision_curve_speed_uses_the_learned_limit():
  import numpy as np
  from types import SimpleNamespace as NS
  from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.vision_controller import SmartCruiseControlVision

  vision = SmartCruiseControlVision.__new__(SmartCruiseControlVision)
  vision.long_enabled, vision.v_ego = True, 20.0
  sm = {"modelV2": NS(orientationRate=NS(z=list(np.full(33, 0.1))), velocity=NS(x=list(np.full(33, 20.0)))),
        "controlsState": NS(curvature=0.005)}
  vision._update_calculations(sm)
  default = vision.v_target
  vision.a_lat_max = 2.8
  vision._update_calculations(sm)
  assert vision.v_target > default and abs(vision.v_target / default - (2.8 / 2.0) ** 0.5) < 1e-6


# the cap is a setting (Settings > Steering > Curve Speed): the learner keeps how far below it the car was judged to hold curves

def test_a_new_cap_takes_effect_at_once_and_a_bad_curve_is_judged_against_it(tmp_path):
  learner = new_learner(tmp_path, cap=2.8)
  assert learner.a_lat == 2.8
  learner.cap = 3.6  # the menu changed
  assert learner.a_lat == 3.6
  curve(learner, 0.0, req=3.0, ratio=1.3)  # oversteer at 3.0 m/s^2
  assert abs(learner.a_lat - 2.8) < 1e-9 and abs(learner.deficit - 0.8) < 1e-9
  learner.cap = 2.8
  assert abs(learner.a_lat - 2.0) < 1e-9  # the same deficit against a lower cap...
  learner.cap = 2.0
  assert learner.a_lat == cl.A_LAT_MIN  # ...but never below the floor


def test_a_well_taken_curve_gives_the_deficit_back_slowly_to_zero(tmp_path):
  learner = new_learner(tmp_path, cap=2.8)
  t = curve(learner, 0.0, req=2.4, ratio=1.3)
  start = learner.deficit
  assert abs(start - 0.6) < 1e-9  # limit 2.2 against a cap of 2.8
  for _ in range(3):
    t = curve(learner, t, req=learner.a_lat)
  assert abs(learner.deficit - (start - 3 * cl.A_LAT_STEP)) < 1e-9
  for _ in range(40):
    t = curve(learner, t, req=learner.a_lat)
  assert learner.deficit == 0.0 and learner.a_lat == 2.8


def test_an_old_file_with_the_limit_in_it_is_read_as_a_deficit_against_2(tmp_path):
  (tmp_path / "old.json").write_text('{"a_lat": 1.7}')
  assert abs(cl.load_deficit(tmp_path / "old.json") - 0.3) < 1e-9
  assert abs(cl.load_a_lat(tmp_path / "old.json", cap=2.8) - 2.5) < 1e-9
  (tmp_path / "new.json").write_text('{"deficit": 0.4, "a_lat": 2.4, "cap": 2.8}')
  assert abs(cl.load_a_lat(tmp_path / "new.json", cap=3.2) - 2.8) < 1e-9


def test_the_cap_is_read_from_the_setting_every_few_seconds(tmp_path, monkeypatch):
  from openpilot.sunnypilot.c3xl import settings as st
  monkeypatch.setattr(st, "EXTRA", tmp_path)
  learner = cl.CurveLearner(tmp_path / "c.json")  # no fixed cap
  assert learner.cap == st.CURVE_LAT_ACCEL_DEFAULT
  st.set_curve_lat_accel_cap(3.2)
  learner.update(1.0, False, 0.0, 0.0, None, False, False)  # (first update reads it)
  assert learner.cap == 3.2 and learner.a_lat == 3.2
  st.set_curve_lat_accel_cap(2.4)
  learner.update(2.0, False, 0.0, 0.0, None, False, False)  # 1 s later: not read again
  assert learner.cap == 3.2
  learner.update(8.0, False, 0.0, 0.0, None, False, False)
  assert learner.cap == 2.4


def test_the_curve_settings_files(tmp_path, monkeypatch):
  from openpilot.sunnypilot.c3xl import settings as st
  monkeypatch.setattr(st, "EXTRA", tmp_path)
  assert (st.curve_lat_accel_cap(), st.curve_slow_in_s(), st.curve_ramp_factor()) == (2.8, 2.0, 0.9)
  st.set_curve_lat_accel_cap(3.2)
  st.set_curve_slow_in_s(0.0)
  st.set_curve_ramp_factor(1.0)
  assert (st.curve_lat_accel_cap(), st.curve_slow_in_s(), st.curve_ramp_factor()) == (3.2, 0.0, 1.0)
  st.set_curve_lat_accel_cap(9.0)  # outside the choices: refused
  assert st.curve_lat_accel_cap() == 3.2
  (tmp_path / "CurveLatAccelCap").write_text("99")
  assert st.curve_lat_accel_cap() == 3.6  # a hand-edited file is kept inside the range
  (tmp_path / "CurveLatAccelCap").write_text("fast")
  assert st.curve_lat_accel_cap() == 2.8
  assert st.choice_index(st.CURVE_LAT_ACCEL_CHOICES, 2.8) == 2 and st.choice_index(st.CURVE_SLOW_IN_CHOICES, 4.0) == 4


def test_the_vision_thresholds_and_the_slow_in_time_follow_the_settings():
  import numpy as np
  from types import SimpleNamespace as NS
  from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control import vision_controller as vc

  def controller(a_lat, slow_in):
    v = vc.SmartCruiseControlVision.__new__(vc.SmartCruiseControlVision)
    v.long_enabled, v.v_ego, v.a_ego = True, 18.0, 0.0
    v.enabled, v.long_override, v.state = True, False, vc.VisionState.enabled
    v.a_lat_max, v.slow_in_s = a_lat, slow_in
    return v

  def run(v, pred, current=0.0):
    sm = {"modelV2": NS(orientationRate=NS(z=list(np.full(33, pred / 18.0))), velocity=NS(x=list(np.full(33, 18.0)))),
          "controlsState": NS(curvature=current / 18.0 ** 2)}
    v._update_calculations(sm)
    v.is_enabled, v.is_active = v._update_state_machine()
    v.a_target = v._update_solution()
    return v.get_v_target_from_control()

  # old behaviour (2.0, 4 s) unchanged: predicted 3.0 m/s^2 at 18 m/s enters and aims 4 m/s below the speed for 2.0 m/s^2
  old = controller(2.0, 4.0)
  out_old = run(old, 3.0)
  assert old.state == vc.VisionState.entering
  assert abs(out_old - (18.0 * (2.0 / 3.0) ** 0.5 - 1.0 * 4.0)) < 1e-6
  # default settings (2.8, 2 s): faster in the same curve, and aiming less far below the curve speed
  new = controller(2.8, 2.0)
  out_new = run(new, 3.0)
  assert new.state == vc.VisionState.entering
  assert abs(new.v_target - 18.0 * (2.8 / 3.0) ** 0.5) < 1e-6
  assert out_new > out_old + 5.0
  # the thresholds scale with the limit: 1.5 m/s^2 predicted enters at 2.0 (1.3), not at 2.8 (1.82)
  low, high = controller(2.0, 2.0), controller(2.8, 2.0)
  run(low, 1.5)
  run(high, 1.5)
  assert low.state == vc.VisionState.entering and high.state == vc.VisionState.enabled
  # a limit far from 2.0 is scaled within 0.8..2.0
  assert controller(1.0, 2.0)._scale == 0.8 and controller(9.0, 2.0)._scale == 2.0
