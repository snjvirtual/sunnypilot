"""
snjvirtual C3XL: how hard this car can take curves while openpilot steers it well, learned from its own curves.

The curve speeds (Smart Cruise Control's vision curves and the navigation route's curves and ramps) were one fixed sideways
acceleration for every car. Now the sideways acceleration the car may use is the CAP chosen in Settings > Steering (Curve Speed),
less what the car has shown it can't hold. Each curve openpilot steers through is judged when it ends:

  well taken   the car turned as asked (gyro: yaw rate x speed, within 15% of the requested curvature x speed^2), the steering
               wasn't at its torque limit and the driver didn't take over
  badly taken  anything else: over- or understeer, the torque at its limit, the driver steering

A badly taken curve lowers the allowed sideways acceleration at once to just below the level that curve reached; well taken curves
close to the current limit give it back slowly (A_LAT_STEP each), never above the cap. So a car that holds its line gets the whole
cap, and one that oversteers into spiral ramps slows for them until its steering is fixed (NNLC or the torque tune), then speeds up
again. What is kept is the DEFICIT (how far below the cap), so a new cap in the menu takes effect at once. Speed only: steering is
never touched. Kept in /data/params_extra/CurveLatAccel.json.
"""
import json
import os
import time
from pathlib import Path

from openpilot.sunnypilot.c3xl import settings as c3xl_settings

A_LAT_MIN = 1.6  # m/s^2: the floor of the learned limit
A_LAT_START = 2.0  # m/s^2: the fixed limit before the cap was a setting (the scale of the old file's values)
A_LAT_STEP = 0.05
BAD_MARGIN = 0.2  # a badly taken curve: the limit goes this far below what it reached
NEAR_LIMIT = 0.3  # a well taken curve counts only if it came this close to the limit
CURVE_MIN = 1.0  # m/s^2 requested, to count as a curve
CURVE_MIN_S = 2.0
CURVE_END_S = 1.0
MIN_SPEED = 5.0  # m/s
RATIO_OK = (0.85, 1.15)
SATURATED_SHARE, PRESSED_SHARE = 0.2, 0.1
CAP_REFRESH_S = 5.0  # how often the cap setting is read again
STORE = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "CurveLatAccel.json"


def _cap() -> float:
  return c3xl_settings.curve_lat_accel_cap()


def load_deficit(path: Path = STORE) -> float:
  """How far below the cap the car was judged to hold curves (m/s^2, never negative). 0 when there is no file yet or it is unreadable.
  An older file kept the limit itself (it started at 2.0): that is the same thing against a cap of 2.0."""
  try:
    saved = json.loads(Path(path).read_text())
    if "deficit" in saved:
      value = float(saved["deficit"])
    else:
      value = A_LAT_START - float(saved["a_lat"])
  except (OSError, ValueError, KeyError, TypeError):
    return 0.0
  if value != value:  # nan
    return 0.0
  return max(0.0, value)


def limit_from(cap: float, deficit: float) -> float:
  return min(cap, max(A_LAT_MIN, cap - deficit))


def load_a_lat(path: Path = STORE, cap: float | None = None) -> float:
  """The sideways acceleration the curve speeds may use now: the cap less the learned deficit (for navd's route curves)."""
  return limit_from(_cap() if cap is None else cap, load_deficit(path))


class CurveLearner:
  def __init__(self, path: Path = STORE, cap: float | None = None):
    """cap: a fixed cap (tests); None = the one chosen in Settings, read again every CAP_REFRESH_S."""
    self.path = path
    self._fixed_cap = cap
    self.cap = _cap() if cap is None else cap
    self._cap_read = None
    self.deficit = load_deficit(path)
    self.samples: list[tuple[float, float, bool, bool]] = []  # (requested, measured, saturated, pressed) in the current curve
    self.t_start = self.t_last = None
    self.curves = 0
    self.last_verdict = ""

  @property
  def a_lat(self) -> float:
    return limit_from(self.cap, self.deficit)

  def refresh_cap(self, t: float) -> None:
    if self._fixed_cap is None and (self._cap_read is None or t - self._cap_read >= CAP_REFRESH_S):
      self.cap, self._cap_read = _cap(), t

  def update(self, t: float, lat_active: bool, v_ego: float, requested: float, measured: float | None, saturated: bool,
             pressed: bool) -> None:
    """t: s (monotonic). requested: the desired curvature x speed^2 (left positive). measured: the gyro's yaw rate x speed (same
    sign convention), None without one."""
    self.refresh_cap(t)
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
    before = self.deficit
    if bad:
      self.deficit = self.cap - max(A_LAT_MIN, min(self.a_lat, peak - BAD_MARGIN))
      self.deficit = max(self.deficit, 0.0)
      self.last_verdict = f"badly taken at {peak:.1f} m/s^2 (turned {ratio:.2f}x, torque limit {saturated:.0%}, driver {pressed:.0%})"
    elif peak >= self.a_lat - NEAR_LIMIT:
      self.deficit = max(0.0, self.deficit - A_LAT_STEP)
      self.last_verdict = f"well taken at {peak:.1f} m/s^2"
    else:
      self.last_verdict = f"well taken at {peak:.1f} m/s^2 (below the limit: no change)"
    self.curves += 1
    if self.deficit != before:
      self._save()

  def _save(self) -> None:
    try:
      self.path.parent.mkdir(parents=True, exist_ok=True)
      tmp = self.path.with_suffix(".tmp")
      tmp.write_text(json.dumps({"deficit": round(self.deficit, 3), "a_lat": round(self.a_lat, 3), "cap": round(self.cap, 3),
                                    "last": self.last_verdict, "updated": int(time.time())}))  # noqa: TID251
      os.replace(tmp, self.path)
    except OSError:
      pass
