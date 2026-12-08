"""tools/c3xl_curve_report: which part of the steering was off in each curve, on synthetic log events."""
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
import c3xl_curve_report as cr


class Ev:
  def __init__(self, which, t, payload):
    self._which, self.logMonoTime = which, int(t * 1e9)
    setattr(self, which, payload)

  def which(self):
    return self._which


def torque(req, steer, out, saturated=False, active=True):
  ts = NS(desiredLateralAccel=req, actualLateralAccel=steer, output=out, saturated=saturated, active=active)
  return NS(lateralControlState=NS(which=lambda: "torqueState", torqueState=ts))


def drive(steer_gain=1.0, car_gain=1.0, req_peak=2.0, v=15.0, saturated=False, seconds=40.0, curve=(10.0, 25.0)):
  """v m/s; a left curve from curve[0] to curve[1] s asking req_peak m/s^2. The steering wheel gives steer_gain x the request; the
  car turns car_gain x what the wheel angle says (the gyro: z points down, so a left turn is negative)."""
  an = cr.CurveAnalysis()
  t = 0.0
  while t < seconds:
    req = req_peak if curve[0] <= t <= curve[1] else 0.2
    steer = req * steer_gain
    real = steer * car_gain
    an.add(Ev("carState", t, NS(vEgo=v, steeringPressed=False)))
    an.add(Ev("deviceMotion", t, NS(angularVelocityDevice=NS(z=-real / v, valid=True))))
    an.add(Ev("gpsLocationExternal", t, NS(hasFix=True, latitude=25.0 + t * 1e-5, longitude=121.5)))
    an.add(Ev("controlsState", t, torque(req, steer, -req / 2.6 if not saturated else -1.0, saturated)))
    t += 0.01
  an.add(Ev("liveParameters", t, NS(steerRatio=13.6, stiffnessFactor=1.0, angleOffsetDeg=0.1)))
  an.add(Ev("liveTorqueParameters", t, NS(latAccelFactorFiltered=2.6, frictionCoefficientFiltered=0.1, useParams=True, liveValid=True)))
  return an.report()


def test_a_curve_taken_as_asked_is_on_target():
  rep = drive()
  assert rep["curves"] == 1
  e = rep["events"][0]
  assert 14 <= e["seconds"] <= 16 and e["speed_kmh"] == 54 and e["requested_ms2"] == 2.0
  assert e["measured_vs_requested"] == 1.0 and e["verdict"].startswith("on target")
  assert rep["params"]["steerRatio"] == 13.6 and rep["params"]["liveTorqueUsed"]


def test_too_much_steering_torque_is_told_apart():
  rep = drive(steer_gain=1.25)
  e = rep["events"][0]
  assert e["measured_vs_requested"] == 1.25 and "steering controller puts in more" in e["verdict"]
  assert any("NNLC" in a for a in rep["advice"])


def test_a_car_turning_more_than_its_wheel_angle_says_is_the_vehicle_model():
  rep = drive(car_gain=1.2)
  e = rep["events"][0]
  assert e["steering_vs_requested"] == 1.0 and e["measured_vs_steering"] == 1.2 and "steer ratio" in e["verdict"]
  assert any("steer ratio" in a for a in rep["advice"])


def test_understeer_at_the_torque_limit():
  rep = drive(car_gain=0.7, saturated=True)
  assert "torque limit" in rep["events"][0]["verdict"]


def test_the_suggested_lat_accel_factor_follows_what_the_car_did():
  rep = drive(car_gain=1.2)  # 1.2x the turn for torque sized with 2.6: the car's real factor is ~3.1
  assert abs(rep["suggested_lat_accel_factor"] - 2.6 * 1.2) < 0.05


def test_gentle_bends_and_short_wiggles_are_not_curves():
  assert drive(req_peak=0.6)["curves"] == 0
  assert drive(curve=(10.0, 11.0))["curves"] == 0


def test_angle_steering_cars_are_not_compared():
  an = cr.CurveAnalysis()
  an.add(Ev("controlsState", 1.0, NS(lateralControlState=NS(which=lambda: "angleState", angleState=NS()))))
  assert "angle" in an.report()["note"]
