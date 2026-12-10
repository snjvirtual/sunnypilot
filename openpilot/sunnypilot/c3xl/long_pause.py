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
RESUME_MAX_S = 30.0  # the hold waits out gas presses (the driver is speeding up), but not longer than this after the release
GIVE_UP_STANDSTILL_S = 1.5  # stopped, the car's cruise still off after the release: end long control (the car would creep)


class BrakeResume:
  def __init__(self):
    self._brake_before = False
    self._until = -1.0
    self._cap = -1.0

  def reset(self):
    self._brake_before = False
    self._until = -1.0
    self._cap = -1.0

  def update(self, now: float, brake: bool, gas: bool, enabled: bool, cruise_enabled: bool, should_stop: bool) -> bool:
    if self._brake_before and not brake:  # the brake was just released
      self._until = now + RESUME_HOLD_S
      self._cap = now + RESUME_MAX_S
    elif gas and now < self._cap:  # the driver speeds up after the release: the hold counts from the gas release
      self._until = min(self._cap, max(self._until, now + RESUME_HOLD_S))
    self._brake_before = brake
    return bool(enabled and not brake and not gas and not should_stop and not cruise_enabled and now < self._until)


class ResumeWatch:
  """selfdrived: after a brake pause is released with the car's cruise still off, openpilot would say 'engaged' while nothing holds the
  speed (and a stopped car could creep). If the Resume does not bring the cruise back in time, long control ends with the disengage
  chime (the same as a brake press did before the pause). The wait does not count while the gas is pressed."""

  def __init__(self):
    self._brake_before = False
    self._pending = False
    self._free_since: float | None = None

  def update(self, now: float, enabled: bool, brake: bool, gas: bool, cruise_enabled: bool, standstill: bool) -> bool:
    if self._brake_before and not brake and enabled and not cruise_enabled:
      self._pending, self._free_since = True, None  # released with the car's cruise off
    self._brake_before = brake
    if brake or not enabled or cruise_enabled:
      self._pending, self._free_since = False, None
      return False
    if not self._pending:
      return False
    if gas:
      self._free_since = None
      return False
    if self._free_since is None:
      self._free_since = now
    return now - self._free_since >= (GIVE_UP_STANDSTILL_S if standstill else RESUME_HOLD_S + 1.0)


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
