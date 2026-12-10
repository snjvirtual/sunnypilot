"""snjvirtual C3XL: NNLC blended with torque control by speed."""
from types import SimpleNamespace as NS

from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.nnlc import speed_blend as sb


def kph(v):
  return v * CV.KPH_TO_MS


def test_torque_only_at_low_speed_nnlc_only_above_and_a_smooth_curve_between():
  assert sb.weight_for_speed(0.0) == 0.0
  assert sb.weight_for_speed(kph(15)) == 0.0
  assert sb.weight_for_speed(kph(20)) == 0.0
  assert abs(sb.weight_for_speed(kph(25)) - 0.5) < 1e-9
  assert sb.weight_for_speed(kph(30)) == 1.0
  assert sb.weight_for_speed(kph(120)) == 1.0
  speeds = [kph(20 + 0.1 * i) for i in range(101)]
  weights = [sb.weight_for_speed(v) for v in speeds]
  assert all(b >= a for a, b in zip(weights, weights[1:], strict=False))  # never backwards
  assert max(b - a for a, b in zip(weights, weights[1:], strict=False)) < 0.02  # no step: 10 km/h in 100 small steps
  assert sb.weight_for_speed(kph(20.2)) < 0.01 and sb.weight_for_speed(kph(29.8)) > 0.99  # flat at both ends
  assert sb.weight_for_speed(float("nan")) == 0.0  # no usable speed: torque


def test_the_weight_moves_at_most_max_rate_but_the_first_frame_is_not_slewed():
  blend = sb.NnlcSpeedBlend(0.01, enabled=lambda: True)
  assert blend.update(kph(10)) == 0.0  # first frame: straight to the target
  w = blend.update(kph(40))  # a jump in the speed signal
  assert abs(w - sb.MAX_RATE * 0.01) < 1e-9
  for _ in range(60):
    w = blend.update(kph(40))
  assert w == 1.0
  assert blend.update(kph(10)) < 1.0 and 1.0 - blend.update(kph(10)) <= 2 * sb.MAX_RATE * 0.01 + 1e-9  # and back down, just as gently


def test_switched_off_means_nnlc_at_every_speed():
  blend = sb.NnlcSpeedBlend(0.01, enabled=lambda: False)
  assert blend.update(0.0) == 1.0 and blend.update(kph(5)) == 1.0


def test_a_broken_setting_does_not_stop_the_steering():
  def broken():
    raise OSError("disk")
  blend = sb.NnlcSpeedBlend(0.01, enabled=broken)
  assert blend.update(kph(50)) == 1.0 and blend.update(kph(5)) <= 1.0


def test_the_mix_is_a_straight_blend():
  assert sb.NnlcSpeedBlend.mix(0.8, 0.2, 0.0) == 0.2
  assert sb.NnlcSpeedBlend.mix(0.8, 0.2, 1.0) == 0.8
  assert abs(sb.NnlcSpeedBlend.mix(0.8, 0.2, 0.25) - 0.35) < 1e-12


def _extension(nn_out, torque_out, enabled=True, active=True):
  """LatControlTorqueExt with the three calculation steps replaced: torque asks torque_out, NNLC replaces it with nn_out."""
  from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_ext import LatControlTorqueExt
  ext = LatControlTorqueExt.__new__(LatControlTorqueExt)
  ext.speed_blend = sb.NnlcSpeedBlend(0.01, enabled=lambda: enabled)
  ext.nnlc_active = False
  ext.update_calculations = lambda *a, **k: None
  ext.update_jerk_aware_torque_control = lambda *a, **k: None

  def nn_step(CS, params, pose):
    ext.nnlc_active = active
    if active:
      ext._output_torque = nn_out
      ext._pid_log.error = 9.0  # NNLC's own error (torque space)
  ext.update_neural_network_feedforward = nn_step
  return ext, torque_out


def _call(ext, torque_out, v):
  pid_log = NS(error=1.0)
  return ext.update(NS(vEgo=v), None, None, None, 0.0, pid_log, 0.0, 0.0, None, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, False, torque_out)


def test_the_torque_extension_gives_torque_below_20_nnlc_above_30_and_a_mix_between():
  ext, t = _extension(nn_out=0.8, torque_out=0.2)
  log, out = _call(ext, t, kph(10))
  assert out == 0.2 and log.error == 1.0  # torque's own error is logged while torque mostly steers
  ext, t = _extension(nn_out=0.8, torque_out=0.2)
  log, out = _call(ext, t, kph(50))
  assert out == 0.8 and log.error == 9.0
  ext, t = _extension(nn_out=0.8, torque_out=0.2)
  _call(ext, t, kph(25))  # first frame: weight straight to 0.5
  log, out = _call(ext, t, kph(25))
  assert abs(out - 0.5) < 1e-9


def test_the_extension_is_untouched_when_nnlc_is_not_running_or_the_blend_is_off():
  ext, t = _extension(nn_out=0.8, torque_out=0.2, active=False)
  assert _call(ext, t, kph(10))[1] == 0.2  # NNLC off: torque's output as before
  ext, t = _extension(nn_out=0.8, torque_out=0.2, enabled=False)
  assert _call(ext, t, kph(5))[1] == 0.8  # blend off: NNLC at every speed
