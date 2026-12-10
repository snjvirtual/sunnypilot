"""snjvirtual C3XL: what the controls loop does with a brake press during long control, and with turn signal requests.

- Brake pause: a brake press pauses long control (selfdrived overrides instead of disengaging). When the brake is released, the
  car's cruise must be resumed with a Resume press: BrakeResume asks for it for a few seconds after the release, while the car's
  cruise is off, the gas is not pressed and the planner does not want to stop. The panda gives control back on the release only
  while the host still reports engaged (heartbeat), so the press is only accepted then.
- Turn signals: openpilot's own signal request (from a lane change) is sent only when Settings > Steering allows it; the Turn
  Signal Test (standstill, not engaged) sends one side for a few seconds.
No openpilot imports beyond settings: unit-testable on its own.
"""
from openpilot.sunnypilot.c3xl import settings as c3xl_settings

RESUME_HOLD_S = 3.0  # after the brake is released, ask for a Resume press for this long (while the car's cruise is off)


class BrakeResume:
  def __init__(self):
    self._brake_before = False
    self._until = -1.0

  def reset(self):
    self._brake_before = False
    self._until = -1.0

  def update(self, now: float, brake: bool, gas: bool, enabled: bool, cruise_enabled: bool, should_stop: bool) -> bool:
    if self._brake_before and not brake:  # the brake was just released
      self._until = now + RESUME_HOLD_S
    self._brake_before = brake
    return bool(enabled and not brake and not gas and not should_stop and not cruise_enabled and now < self._until)


def mismatch_count(counter: int, enabled: bool, panda_not_allowed: bool, brake_paused: bool) -> int:
  """selfdrived's count of frames where openpilot is enabled but a panda does not allow control. A brake pause of long is such a state
  on purpose (the panda takes control away at the press and gives it back at the release), so it is not counted and clears the count;
  the count restarts at the release, so a panda that does not give control back still ends in the mismatch event after 2 s."""
  if not enabled or brake_paused:
    return 0
  return counter + 1 if panda_not_allowed else counter


def turn_signals(model_left: bool, model_right: bool, test_side: str | None, standstill: bool, enabled: bool) -> tuple[bool, bool]:
  """(left, right) requests for the car's turn signal. The test only when stopped and not engaged; the openpilot lane change request
  only when Settings allows it."""
  if test_side is not None and standstill and not enabled:
    return test_side == "left", test_side == "right"
  if c3xl_settings.turn_signal_control_enabled():
    return bool(model_left), bool(model_right)
  return False, False
