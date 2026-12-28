#!/usr/bin/env python3
"""snjvirtual/sunnypilot: how the car took each curve on a drive (spiral ramps, bends), and why it was off.

  cd /data/openpilot && PYTHONPATH=/data/openpilot nice -n 15 /usr/local/venv/bin/python3 \\
      tools/c3xl_curve_report.py [ROUTE_ID|latest] [--max-segments N] [--json out.json]

For every stretch where openpilot was steering through a curve (requested sideways acceleration >= 1 m/s^2 for 2 s or more) it
compares three things:
  requested  what the driving model asked for (controlsState torqueState.desiredLateralAccel)
  steering   what the steering wheel angle gives through the vehicle model (torqueState.actualLateralAccel: what the steering
             controller believes the car is doing)
  measured   what the car really did: the gyro's yaw rate x speed (deviceMotion)
and says which part is off:
  measured > requested and steering > requested  the steering controller puts in too much: the torque tune (try NNLC, or the
                                                 suggested Lat Accel Factor below)
  measured > requested, steering ~ requested      the wheel angle is right but the car turns more than the vehicle model expects:
                                                 steer ratio / tyre stiffness (paramsd's learned values) or the tyres
  measured ~ requested but still off-centre       the driving model's own path cuts the curve: no steering setting fixes that
  measured < requested with the torque at its limit: the steering can't do more at that speed: only slowing down helps
Positions are rounded to ~100 m. Nothing leaves the device.
"""
import argparse
import json
import math
import sys
from pathlib import Path

CURVE_MIN = 1.0  # m/s^2 requested, to count as a curve
CURVE_MIN_S = 2.0
GAP_S = 0.5
ENTRY_S = 2.0  # the first seconds of a curve: "into the ramp"
OVER, UNDER = 1.12, 0.88  # measured / requested beyond these: over- or understeer
MODEL_OFF = 1.08  # steering / requested or measured / steering beyond this: that part is off
SATURATED_SHARE = 0.2
SAMPLE_EVERY = 5  # controlsState is 100 Hz: one sample in five (20 Hz) is plenty


def g(obj, name, default=None):
  try:
    return getattr(obj, name)
  except Exception:
    return default


def _median(values):
  values = sorted(v for v in values if v is not None and math.isfinite(v))
  if not values:
    return None
  n = len(values)
  return values[n // 2] if n % 2 else 0.5 * (values[n // 2 - 1] + values[n // 2])


def _r(x, nd=2):
  return None if x is None else round(float(x), nd)


class CurveAnalysis:
  """Feed it log events in time order; report() gives the curves and what to change."""

  def __init__(self):
    self.rows = []  # (t, v, requested, steering, gyro_z, output, saturated, pressed, active, lat, lon)
    self.v = 0.0
    self.pressed = False
    self.gyro_z = None
    self.pos = None
    self.n_controls = 0
    self.params = {}  # liveParameters / liveTorqueParameters, last seen
    self.lat_control = None

  def add(self, evt) -> None:
    w = evt.which()
    t = evt.logMonoTime * 1e-9
    m = getattr(evt, w)
    if w == "carState":
      self.v, self.pressed = float(m.vEgo), bool(m.steeringPressed)
    elif w == "deviceMotion":
      av = g(m, "angularVelocityDevice")
      self.gyro_z = float(av.z) if av is not None and g(av, "valid", True) else None
    elif w in ("gpsLocationSP", "gpsLocationExternal", "gpsLocation"):
      if g(m, "hasFix", False):
        self.pos = (round(float(m.latitude), 3), round(float(m.longitude), 3))
    elif w == "liveParameters":
      self.params.update(steerRatio=_r(g(m, "steerRatio")), stiffnessFactor=_r(g(m, "stiffnessFactor"), 3),
                         angleOffsetDeg=_r(g(m, "angleOffsetDeg")))
    elif w == "liveTorqueParameters":
      self.params.update(latAccelFactor=_r(g(m, "latAccelFactorFiltered"), 3), friction=_r(g(m, "frictionCoefficientFiltered"), 3),
                         liveTorqueUsed=bool(g(m, "useParams", False)) and bool(g(m, "liveValid", False)))
    elif w == "controlsState":
      lcs = m.lateralControlState
      kind = lcs.which()
      self.lat_control = kind
      if kind != "torqueState":
        return
      self.n_controls += 1
      if self.n_controls % SAMPLE_EVERY:
        return
      ts = lcs.torqueState
      self.rows.append((t, self.v, float(ts.desiredLateralAccel), float(ts.actualLateralAccel), self.gyro_z, float(ts.output),
                        bool(ts.saturated), self.pressed, bool(ts.active), self.pos))

  # ------------------------------------------------------------------ analysis

  def gyro_sign(self) -> float:
    """deviceMotion's z axis points down; which sign of z*v matches the requested acceleration's (left positive) convention."""
    s = sum(r[2] * r[4] * r[1] for r in self.rows if r[8] and r[4] is not None and abs(r[2]) > 0.5)
    return -1.0 if s <= 0 else 1.0

  def curves(self) -> list[list[tuple]]:
    out, current, last_t = [], [], None
    for r in self.rows:
      in_curve = r[8] and abs(r[2]) >= CURVE_MIN and r[1] > 3.0
      if in_curve:
        if current and last_t is not None and r[0] - last_t > GAP_S:
          out.append(current)
          current = []
        current.append(r)
        last_t = r[0]
      elif current and last_t is not None and r[0] - last_t > GAP_S:
        out.append(current)
        current, last_t = [], None
    if current:
      out.append(current)
    return [c for c in out if c[-1][0] - c[0][0] >= CURVE_MIN_S]

  @staticmethod
  def _ratios(rows, sign):
    """(steering / requested, measured / requested, measured / steering): medians of the per-sample ratios, each projected on the
    requested direction."""
    steer, meas, ms = [], [], []
    for r in rows:
      req = r[2]
      if abs(req) < 0.5:
        continue
      steer.append(r[3] / req)
      if r[4] is not None:
        imu = sign * r[4] * r[1]
        meas.append(imu / req)
        if abs(r[3]) > 0.3:
          ms.append(imu / r[3])
    return _median(steer), _median(meas), _median(ms)

  @staticmethod
  def verdict(steer_ratio, meas_ratio, meas_steer, saturated_share) -> str:
    if meas_ratio is None:
      return "no gyro data"
    if meas_ratio > OVER:
      if steer_ratio is not None and steer_ratio > MODEL_OFF:
        return "oversteer: the steering controller puts in more than asked (torque tune: NNLC or Lat Accel Factor)"
      if meas_steer is not None and meas_steer > MODEL_OFF:
        return "oversteer: wheel angle as asked, the car turns more than the vehicle model expects (steer ratio / tyres)"
      return "oversteer"
    if meas_ratio < UNDER:
      if saturated_share >= SATURATED_SHARE:
        return "understeer at the torque limit: only a lower speed helps"
      return "understeer: the steering controller puts in too little (torque tune)"
    return "on target: if the car was still off-centre, it is the driving model's path"

  def suggested_lat_accel_factor(self, curves, sign) -> float | None:
    """The Lat Accel Factor that would have matched what the car really did in these curves: measured sideways acceleration per
    unit of steering torque (steady parts, torque above 15%). Only a suggestion for Settings' torque override."""
    vals = []
    for c in curves:
      for r in c:
        if r[4] is None or abs(r[5]) < 0.15 or r[6] or r[7]:
          continue
        imu = sign * r[4] * r[1]
        if imu * r[2] > 0:
          vals.append(abs(imu) / abs(r[5]))
    return _median(vals) if len(vals) >= 20 else None

  def report(self) -> dict:
    if self.lat_control not in (None, "torqueState"):
      return {"note": f"this car steers with {self.lat_control}, not torque control: the torque comparison doesn't apply"}
    sign = self.gyro_sign()
    curves = self.curves()
    events = []
    for c in curves:
      steer_ratio, meas_ratio, meas_steer = self._ratios(c, sign)
      entry = [r for r in c if r[0] - c[0][0] <= ENTRY_S]
      _, entry_meas, _ = self._ratios(entry, sign)
      saturated = sum(r[6] for r in c) / len(c)
      events.append({
        "at_s": _r(c[0][0] - self.rows[0][0], 0), "seconds": _r(c[-1][0] - c[0][0], 1), "where": c[len(c) // 2][9],
        "speed_kmh": _r(sum(r[1] for r in c) / len(c) * 3.6, 0), "requested_ms2": _r(_median([abs(r[2]) for r in c])),
        "steering_vs_requested": _r(steer_ratio), "measured_vs_requested": _r(meas_ratio), "measured_vs_steering": _r(meas_steer),
        "entry_measured_vs_requested": _r(entry_meas), "torque_max": _r(max(abs(r[5]) for r in c)),
        "torque_at_limit_share": _r(saturated), "driver_steered_share": _r(sum(r[7] for r in c) / len(c)),
        "verdict": self.verdict(steer_ratio, meas_ratio, meas_steer, saturated),
      })
    over = [e for e in events if e["measured_vs_requested"] is not None and e["measured_vs_requested"] > OVER]
    advice = []
    if over:
      share = _median([e['measured_vs_requested'] for e in over])
      advice.append(f"{len(over)} of {len(events)} curves turned tighter than asked (median {share:.2f}x).")
      if any("torque tune" in e["verdict"] for e in over):
        advice.append(" ".join(["Steering torque is too strong in curves: turn on Neural Network Lateral Control (NNLC) in",
                                "Settings > Steering if the car has a trained model, or raise the Lat Accel Factor",
                                "(Settings > Steering > Torque) toward the suggestion below."]))
      if any("steer ratio" in e["verdict"] for e in over):
        advice.append(" ".join(["The car turns more than its vehicle model expects at the same wheel angle: check the learned",
                                "steer ratio below against the car's own, and the tyre pressures."]))
    if not events:
      advice.append("No curve with openpilot steering found on this drive.")
    return {"curves": len(events), "params": self.params, "suggested_lat_accel_factor": _r(self.suggested_lat_accel_factor(curves, sign), 2),
            "advice": advice, "events": events}


def main() -> int:
  sys.path.insert(0, str(Path(__file__).resolve().parent))
  from c3xl_drive_report import ROOT, latest_route, segments_of

  ap = argparse.ArgumentParser()
  ap.add_argument("route", nargs="?", default="latest")
  ap.add_argument("--max-segments", type=int, default=0)
  ap.add_argument("--json", default="")
  a = ap.parse_args()
  from openpilot.tools.lib.logreader import LogReader
  route = latest_route(ROOT) if a.route == "latest" else a.route
  if not route:
    print("no drive found")
    return 1
  segs = segments_of(route, ROOT)
  if a.max_segments:
    segs = segs[: a.max_segments]
  print(f"route {route}: {len(segs)} segments")
  an = CurveAnalysis()
  for s in segs:
    path = s / "rlog.zst" if (s / "rlog.zst").exists() else s / "rlog"
    try:
      for evt in LogReader(str(path)):
        an.add(evt)
    except Exception as e:
      print(f"  {s.name}: unreadable ({type(e).__name__}: {str(e)[:80]})")
  text = json.dumps(an.report(), indent=1, default=str)
  print(text)
  if a.json:
    Path(a.json).write_text(text)
  return 0


if __name__ == "__main__":
  sys.exit(main())
