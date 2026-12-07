"""
snjvirtual C3XL: how hard this car can take curves while openpilot steers it well, learned from its own curves.

The curve speeds (Smart Cruise Control's vision curves and the navigation route's curves and ramps) were one fixed sideways
acceleration for every car. Here each curve openpilot steers through is judged when it ends:

  well taken   the car turned as asked (gyro: yaw rate x speed, within 15% of the requested curvature x speed^2), the steering
               wasn't at its torque limit and the driver didn't take over
  badly taken  anything else: over- or understeer, the torque at its limit, the driver steering

A badly taken curve lowers the allowed sideways acceleration at once to just below the level that curve reached; well taken curves
close to the current limit raise it slowly (A_LAT_STEP each). So a car that holds its line gets faster curve speeds (up to
A_LAT_MAX, upstream's own curve limit), and one that oversteers into spiral ramps slows for them until its steering is fixed (NNLC
or the torque tune), then speeds up again. Speed only: steering is never touched. Kept in /data/params_extra/CurveLatAccel.json.
"""
import json
import os
import time
from pathlib import Path

A_LAT_MIN, A_LAT_MAX, A_LAT_START = 1.6, 2.8, 2.0  # m/s^2
A_LAT_STEP = 0.05
BAD_MARGIN = 0.2  # a badly taken curve: the limit goes this far below what it reached
NEAR_LIMIT = 0.3  # a well taken curve counts only if it came this close to the limit
CURVE_MIN = 1.0  # m/s^2 requested, to count as a curve
CURVE_MIN_S = 2.0
CURVE_END_S = 1.0
MIN_SPEED = 5.0  # m/s
RATIO_OK = (0.85, 1.15)
SATURATED_SHARE, PRESSED_SHARE = 0.2, 0.1
RAMP_FACTOR = 0.8  # exit/entry ramps: a little gentler than the learned limit
STORE = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "CurveLatAccel.json"


def load_a_lat(path: Path = STORE) -> float:
  """The learned limit, A_LAT_START when there is none yet (or the file is unreadable)."""
  try:
    value = float(json.loads(Path(path).read_text())["a_lat"])
  except (OSError, ValueError, KeyError, TypeError):
    return A_LAT_START
  return min(max(value, A_LAT_MIN), A_LAT_MAX)


class CurveLearner:
  def __init__(self, path: Path = STORE):
    self.path = path
    self.a_lat = load_a_lat(path)
    self.samples: list[tuple[float, float, bool, bool]] = []  # (requested, measured, saturated, pressed) in the current curve
    self.t_start = self.t_last = None
    self.curves = 0
    self.last_verdict = ""

  def update(self, t: float, lat_active: bool, v_ego: float, requested: float, measured: float | None, saturated: bool,
             pressed: bool) -> None:
    """t: s (monotonic). requested: the desired curvature x speed^2 (left positive). measured: the gyro's yaw rate x speed (same
    sign convention), None without one."""
    in_curve = lat_active and v_ego >= MIN_SPEED and abs(requested) >= CURVE_MIN and measured is not None
    if in_curve:
      if self.t_start is None:
        self.t_start = t
      self.samples.append((requested, measured, saturated, pressed))
      self.t_last = t
    elif self.t_last is not None and t - self.t_last > CURVE_END_S:
      self._finish()

  def _finish(self) -> None:
    samples, duration = self.samples, (self.t_last - self.t_start) if self.t_start is not None else 0.0
    self.samples, self.t_start, self.t_last = [], None, None
    if duration < CURVE_MIN_S or len(samples) < 10:
      return
    req = sorted(abs(s[0]) for s in samples)
    peak = req[int(len(req) * 0.75)]
    ratios = sorted(s[1] / s[0] for s in samples if abs(s[0]) >= CURVE_MIN)
    ratio = ratios[len(ratios) // 2] if ratios else 0.0
    saturated = sum(s[2] for s in samples) / len(samples)
    pressed = sum(s[3] for s in samples) / len(samples)
    bad = not (RATIO_OK[0] <= ratio <= RATIO_OK[1]) or saturated > SATURATED_SHARE or pressed > PRESSED_SHARE
    before = self.a_lat
    if bad:
      self.a_lat = max(A_LAT_MIN, min(self.a_lat, peak - BAD_MARGIN))
      self.last_verdict = f"badly taken at {peak:.1f} m/s^2 (turned {ratio:.2f}x, torque limit {saturated:.0%}, driver {pressed:.0%})"
    elif peak >= self.a_lat - NEAR_LIMIT:
      self.a_lat = min(A_LAT_MAX, self.a_lat + A_LAT_STEP)
      self.last_verdict = f"well taken at {peak:.1f} m/s^2"
    else:
      self.last_verdict = f"well taken at {peak:.1f} m/s^2 (below the limit: no change)"
    self.curves += 1
    if self.a_lat != before:
      self._save()

  def _save(self) -> None:
    try:
      self.path.parent.mkdir(parents=True, exist_ok=True)
      tmp = self.path.with_suffix(".tmp")
      tmp.write_text(json.dumps({"a_lat": round(self.a_lat, 3), "last": self.last_verdict, "updated": int(time.time())}))  # noqa: TID251
      os.replace(tmp, self.path)
    except OSError:
      pass
