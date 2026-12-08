"""snjvirtual C3XL: the curve speed limit learned from how the car takes its curves."""
import json

from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control import curve_learning as cl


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
  learner = cl.CurveLearner(tmp_path / "c.json")
  assert learner.a_lat == cl.A_LAT_START
  curve(learner, 0.0, req=2.0, ratio=1.3)  # turned 30% tighter than asked at 2.0 m/s^2
  assert learner.a_lat == 2.0 - cl.BAD_MARGIN and "badly" in learner.last_verdict
  saved = json.loads((tmp_path / "c.json").read_text())
  assert saved["a_lat"] == 1.8
  assert cl.CurveLearner(tmp_path / "c.json").a_lat == 1.8  # kept across restarts


def test_well_taken_curves_near_the_limit_raise_it_slowly_up_to_the_cap(tmp_path):
  learner = cl.CurveLearner(tmp_path / "c.json")
  t = 0.0
  t = curve(learner, t, req=2.0)
  assert learner.a_lat == 2.0 + cl.A_LAT_STEP
  for _ in range(40):
    t = curve(learner, t, req=learner.a_lat)
  assert learner.a_lat == cl.A_LAT_MAX


def test_gentle_curves_teach_nothing_and_short_ones_are_ignored(tmp_path):
  learner = cl.CurveLearner(tmp_path / "c.json")
  t = curve(learner, 0.0, req=1.2)  # well below the limit
  assert learner.a_lat == cl.A_LAT_START and "no change" in learner.last_verdict
  curve(learner, t, req=2.0, ratio=1.5, seconds=1.0)  # 1 s: a wiggle, not a curve
  assert learner.a_lat == cl.A_LAT_START
  assert not (tmp_path / "c.json").exists()


def test_the_torque_limit_or_the_driver_count_as_badly_taken(tmp_path):
  learner = cl.CurveLearner(tmp_path / "c.json")
  t = curve(learner, 0.0, req=2.2, saturated=True)
  assert learner.a_lat == 2.0  # min(2.0, 2.2 - 0.2)
  curve(learner, t, req=1.9, pressed=True)
  assert abs(learner.a_lat - 1.7) < 1e-9


def test_the_limit_never_drops_below_the_floor_and_a_bad_file_is_the_default(tmp_path):
  learner = cl.CurveLearner(tmp_path / "c.json")
  curve(learner, 0.0, req=1.2, ratio=2.0)
  assert learner.a_lat == cl.A_LAT_MIN
  (tmp_path / "bad.json").write_text("{")
  assert cl.load_a_lat(tmp_path / "bad.json") == cl.A_LAT_START
  (tmp_path / "high.json").write_text('{"a_lat": 9}')
  assert cl.load_a_lat(tmp_path / "high.json") == cl.A_LAT_MAX


def test_no_gyro_or_no_steering_teaches_nothing(tmp_path):
  learner = cl.CurveLearner(tmp_path / "c.json")
  for i in range(200):
    learner.update(i * 0.05, True, 15.0, 2.0, None, False, False)  # no gyro
    learner.update(i * 0.05, False, 15.0, 2.0, 3.0, False, False)  # openpilot not steering
  learner.update(20.0, True, 15.0, 0.0, 0.0, False, False)
  assert learner.a_lat == cl.A_LAT_START and learner.curves == 0


def test_the_planner_feeds_the_learner_and_hands_the_limit_to_the_vision_curves(tmp_path):
  from types import SimpleNamespace as NS
  from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP

  planner = LongitudinalPlannerSP.__new__(LongitudinalPlannerSP)
  planner.curve_learner = cl.CurveLearner(tmp_path / "c.json")
  planner.scc = NS(vision=NS())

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
  assert planner.curve_learner.a_lat == 1.8 and planner.scc.vision.a_lat_max == 1.8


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
