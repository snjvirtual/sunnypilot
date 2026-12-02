"""
snjvirtual/sp: how many camera networks the device can afford right now, from the driving model's own timing and the
device's temperature. Each camera daemon keeps its own LoadGovernor (it is cheap) and acts on the level:

  0  every camera network runs
  1  speed signs at half rate
  2  speed signs off
  3  traffic lights off too

With tlight_priority off, levels 2 and 3 swap what they turn off (traffic lights first). The level only rises past 0
while traffic lights are enabled: without them, the speed-sign daemon runs exactly as before this module existed.
No openpilot imports, so it can be unit-tested anywhere.
"""
from dataclasses import dataclass, field

BASELINE_ALPHA = 0.002        # slow average of the model's execution time while the level is 0
SLOW_FACTOR = 1.10            # execution time more than 10 % over the baseline counts as load
FRAME_DROP_PERC = 1.0         # %, modelV2.frameDropPerc above this counts as load
THERMAL_RED = 2               # log.DeviceState.ThermalStatus: green 0, yellow 1, red 2, danger 3
RAISE_SECONDS = 2.0           # load held this long raises the level by one
LOWER_SECONDS = 30.0          # no load this long lowers it by one
MAX_LEVEL = 3


@dataclass
class LoadGovernor:
  level: int = 0
  baseline: float = 0.0
  _load_since: float | None = None
  _calm_since: float | None = None
  reasons: list = field(default_factory=list)

  def update(self, now: float, model_exec_s: float, frame_drop_perc: float, thermal_status: int,
             tlight_enabled: bool) -> int:
    if not tlight_enabled:
      self.level, self._load_since, self._calm_since = 0, None, None
      self.reasons = []
      return 0

    if model_exec_s > 0 and self.level == 0:
      self.baseline = model_exec_s if self.baseline <= 0 else self.baseline + BASELINE_ALPHA * (model_exec_s - self.baseline)

    reasons = []
    if self.baseline > 0 and model_exec_s > SLOW_FACTOR * self.baseline:
      reasons.append("model slow")
    if frame_drop_perc > FRAME_DROP_PERC:
      reasons.append("frame drops")
    if thermal_status >= THERMAL_RED:
      reasons.append("thermal")
    self.reasons = reasons

    if reasons:
      self._calm_since = None
      if self._load_since is None:
        self._load_since = now
      elif now - self._load_since >= RAISE_SECONDS and self.level < MAX_LEVEL:
        self.level += 1
        self._load_since = now
    else:
      self._load_since = None
      if self._calm_since is None:
        self._calm_since = now
      elif now - self._calm_since >= LOWER_SECONDS and self.level > 0:
        self.level -= 1
        self._calm_since = now
    return self.level


def speed_signs_period_factor(level: int, tlight_priority: bool) -> int | None:
  """How the speed-sign daemon runs at this level: 1 every reading, 2 every other reading, None not at all."""
  if level <= 0:
    return 1
  if level == 1:
    return 2
  if tlight_priority or level >= 3:
    return None
  return 2


def traffic_lights_run(level: int, tlight_priority: bool) -> bool:
  if level >= 3:
    return False
  return not (level == 2 and not tlight_priority)
