"""snjvirtual C3XL: Turn Signal Assist. With a navigation route, openpilot turns on the car's turn signal for the route's next exit /
fork (3 km ahead on a motorway or a road with a limit of 90 km/h or more, 1-1.5 km on slower expressways, 300-600 m in the city, so there is time to get into the exit lane) and the route's next junction turn, and turns it off once it is passed.

It is only an indicator request (the same SPAS2 message as the Turn Signal Test). Whether the car then changes lane is up to the Lane
Change settings: with Nudge it waits for you, with Auto it may start the lane change itself. The route-aware turn and exit-keep logic
also react to a blinker toward the route's turn or exit, which is the intended help.

It never fights the driver: a turn signal that is already on (the stalk) is left alone for that maneuver, and a stalk turned the
other way ends it. A maneuver is signalled for at most MAX_SIGNAL_S. No openpilot imports beyond cereal and the route reader: unit-testable.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from openpilot.cereal import custom

if TYPE_CHECKING:  # the route reader needs the device's params library: only for the type
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn

TurnDirection = custom.ModelDataV2SP.TurnDirection

HIGHWAY_EXIT_M = 3000.0  # a motorway, or a road with a limit of 90 km/h or more: the signal (and the lane changes it starts) from this far
EXPRESSWAY_LIMIT = 60.0 / 3.6  # m/s: a road with a limit of at least this (60 km/h) but under 90 is a slower expressway
HIGHWAY_LIMIT = 90.0 / 3.6
EXPRESSWAY_EXIT = (20.0, 1000.0, 1500.0)  # seconds ahead, min m, max m
ROAD_EXIT = (14.0, 300.0, 600.0)  # a city road
EXIT_PASSED = 40.0  # m after the exit point: the signal ends
EXIT_MIN_SPEED = 5.0  # m/s: not when (almost) stopped
TURN_WINDOW = (14.0, 120.0, 300.0)  # seconds, min m, max m for a junction turn (about 200 m at 50 km/h)
TURN_PASSED = 10.0  # m after the turn point
MAX_SIGNAL_S = {"exit": 240.0, "turn": 90.0}  # one maneuver is never signalled longer than this (3 km at 50 km/h is a bit over 3 min)
GRACE_S = 1.0  # after we stop, the car's signal flashes on for a moment: it is not the driver's
FORGET_S = 3.0  # a maneuver that is gone this long is a new one next time


def _clamp(value: float, low: float, high: float) -> float:
  return min(max(value, low), high)


def exit_window(motorway: bool, limit_mps: float, v: float) -> float:
  """How far ahead of an exit / fork the signal starts: 3 km on a motorway or where the limit is 90 km/h or more."""
  if motorway or limit_mps >= HIGHWAY_LIMIT:
    return HIGHWAY_EXIT_M
  seconds, low, high = EXPRESSWAY_EXIT if limit_mps >= EXPRESSWAY_LIMIT else ROAD_EXIT
  return _clamp(seconds * v, low, high)


def wanted(route: RouteTurn | None, motorway: bool, v_ego: float, limit_mps: float = 0.0) -> tuple[str, int] | None:
  """('exit' or 'turn', TurnDirection) of the maneuver to signal now, or None. limit_mps: the route's speed limit here (0 unknown)."""
  if route is None:
    return None
  v = max(v_ego, 0.0)
  options = []
  if route.exit_direction != TurnDirection.none and v >= EXIT_MIN_SPEED:
    if -EXIT_PASSED <= route.exit_distance <= exit_window(motorway, limit_mps, v):
      options.append((max(route.exit_distance, 0.0), ("exit", route.exit_direction)))
  if route.direction != TurnDirection.none:
    seconds, low, high = TURN_WINDOW
    if -TURN_PASSED <= route.distance <= _clamp(seconds * v, low, high):
      options.append((max(route.distance, 0.0), ("turn", route.direction)))
  return min(options)[1] if options else None


class SignalAssist:
  def __init__(self):
    self._current: tuple[str, int] | None = None
    self._started = 0.0
    self._sending = False
    self._stopped_at = -1e9
    self._inhibited: tuple[str, int] | None = None
    self._gone_since: float | None = None

  def _stop(self, now: float) -> None:
    if self._sending:
      self._stopped_at = now
    self._sending = False

  def update(self, now: float, route: RouteTurn | None, motorway: bool, v_ego: float, left_blinker: bool, right_blinker: bool,
             limit_mps: float = 0.0) -> tuple[bool, bool]:
    """(left, right) turn signal requests."""
    want = wanted(route, motorway, v_ego, limit_mps)
    if want is None:
      self._stop(now)
      self._current = None
      if self._gone_since is None:
        self._gone_since = now
      elif now - self._gone_since >= FORGET_S:
        self._inhibited = None
      return False, False
    if self._gone_since is not None and now - self._gone_since >= FORGET_S:
      self._inhibited = None  # the earlier maneuver is long gone: this one is new
    self._gone_since = None
    if want == self._inhibited:
      self._stop(now)
      return False, False
    left = want[1] == TurnDirection.turnLeft
    if want != self._current:
      if self._sending:
        self._stopped_at = now  # from one maneuver straight to the next: the car still shows our signal, not the driver's
      self._current, self._started = want, now
    grace = now - self._stopped_at < GRACE_S
    if self._sending:
      if not grace and (right_blinker if left else left_blinker):  # the stalk the other way: the driver decides
        self._inhibited = want
        self._stop(now)
        return False, False
    elif (left_blinker or right_blinker) and not grace:  # a signal that is not ours: leave it alone
      self._inhibited = want
      return False, False
    if now - self._started > MAX_SIGNAL_S[want[0]]:
      self._inhibited = want
      self._stop(now)
      return False, False
    self._sending = True
    return left, not left
