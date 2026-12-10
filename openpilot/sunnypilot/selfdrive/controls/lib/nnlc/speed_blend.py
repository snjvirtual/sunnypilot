"""
snjvirtual C3XL: NNLC (the neural network steering feedforward) is good at large steering angles (spiral ramps) but poor at very
low speed, where torque control is better. This blends the two by speed instead of choosing one:

  up to V_TORQUE_ONLY (20 km/h)        torque control only
  between the two                      a smooth S-curve from one to the other
  from V_NNLC_FULL (30 km/h)           NNLC only

Both controllers keep running the whole time (NNLC's output is computed every frame as before, and the torque controller's own
output is what comes in), so the hand-over has no jump: the output is  w x NNLC + (1 - w) x torque.  The weight also moves
at most MAX_RATE per second, so a jump in the speed signal can't make a jump in the steering. Settings > Steering > Blend NNLC
with Torque by Speed (a file, NnlcSpeedBlendOff, turns it off: NNLC at every speed, as upstream).
"""
import time

from openpilot.common.constants import CV
from openpilot.sunnypilot.c3xl import settings as c3xl_settings

V_TORQUE_ONLY = 20 * CV.KPH_TO_MS  # m/s
V_NNLC_FULL = 30 * CV.KPH_TO_MS  # m/s
MAX_RATE = 2.0  # weight per second (0 -> 1 in half a second at the fastest)
SETTING_REFRESH_S = 2.0


def weight_for_speed(v_ego: float) -> float:
  """The share of NNLC at a speed: 0 up to V_TORQUE_ONLY, 1 from V_NNLC_FULL, a smoothstep between."""
  x = (v_ego - V_TORQUE_ONLY) / (V_NNLC_FULL - V_TORQUE_ONLY)
  if x != x:  # nan: no usable speed, torque is the safe one
    return 0.0
  x = min(max(x, 0.0), 1.0)
  return x * x * (3.0 - 2.0 * x)


class NnlcSpeedBlend:
  def __init__(self, dt: float, enabled=c3xl_settings.nnlc_speed_blend_enabled):
    self.dt = dt
    self._enabled_fn = enabled
    self._enabled = True
    self._read_at = None
    self.weight = 1.0
    self._started = False

  def enabled(self) -> bool:
    now = time.monotonic()
    if self._read_at is None or now - self._read_at >= SETTING_REFRESH_S:
      try:
        self._enabled = bool(self._enabled_fn())
      except Exception:
        self._enabled = True
      self._read_at = now
    return self._enabled

  def update(self, v_ego: float) -> float:
    """The NNLC share for this frame (1.0 when the blend is off)."""
    target = weight_for_speed(v_ego) if self.enabled() else 1.0
    if not self._started:
      self.weight, self._started = target, True  # the first frame: no slew from a made-up start
    else:
      step = MAX_RATE * self.dt
      self.weight += min(max(target - self.weight, -step), step)
    return self.weight

  @staticmethod
  def mix(nn_torque: float, torque: float, weight: float) -> float:
    return weight * nn_torque + (1.0 - weight) * torque
