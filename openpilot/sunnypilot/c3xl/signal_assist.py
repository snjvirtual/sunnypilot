"""snjvirtual C3XL: Turn Signal Assist. With a navigation route openpilot turns on the car's turn signal for the route's next exit /
fork, the merge onto another road and the route's next junction turn, and turns it off once it is passed.

An exit has two phases. Far out (3.75 km on a motorway or where the limit is 90 km/h or more, 1.25-1.9 km on a slower expressway,
375-750 m in the city) the signal is a pulse of PULSE_S to move over, repeated with a gap (30 s and 400 m on fast roads, shorter as the exit
gets near; 10 s on roads under 60 km/h) and only while the model sees another lane on that side. In the last 150-450 m the signal
for the ramp itself is continuous.

It is only an indicator request (SPAS2, 0x16A; the panda passes it only while openpilot controls the car). Whether the car then changes lane is up to the Lane
Change settings: with Nudge it waits for you, with Auto it may start the lane change itself.

It never fights the driver: a turn signal that is already on (the stalk) is left alone for that maneuver, and a stalk turned the
other way ends it. A maneuver is signalled for at most MAX_SIGNAL_S. No openpilot imports beyond cereal and the route reader: unit-testable.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from openpilot.cereal import custom

if TYPE_CHECKING:  # the route reader needs the device's params library: only for the type
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn

TurnDirection = custom.ModelDataV2SP.TurnDirection

HIGHWAY_EXIT_M = 3750.0  # a motorway, or a road with a limit of 90 km/h or more: the signal (and the lane changes it starts) from this far
EXPRESSWAY_LIMIT = 60.0 / 3.6  # m/s: a road with a limit of at least this (60 km/h) but under 90 is a slower expressway
HIGHWAY_LIMIT = 90.0 / 3.6
EXPRESSWAY_EXIT = (25.0, 1250.0, 1875.0)  # seconds ahead, min m, max m
ROAD_EXIT = (17.5, 375.0, 750.0)  # a city road
EXIT_PASSED = 120.0  # m after the exit point: the signal ends (it was 40 m: the exit-keep desire needs the signal, and it stopped 2 s after the ramp start)
EXIT_MIN_SPEED = 5.0  # m/s: not when (almost) stopped
TURN_WINDOW = (21.0, 180.0, 450.0)  # seconds, min m, max m for a junction turn (about 300 m at 50 km/h)
TURN_PASSED = 10.0  # m after the turn point
MAX_SIGNAL_S = {"exit": 90.0, "turn": 180.0, "merge": 90.0}  # one maneuver is never signalled longer than this
# the signal for the ramp itself only starts this far ahead (seconds, min m, max m): a highway / limit of 90+, an expressway, a city road
FINAL_HIGHWAY = (15.0, 300.0, 450.0)
FINAL_EXPRESSWAY = (12.0, 225.0, 375.0)
FINAL_ROAD = (12.0, 150.0, 300.0)
MERGE_WINDOW = (12.0, 150.0, 450.0)  # seconds, min m, max m before the merge point (the end of an on-ramp, a lane that ends)
MERGE_PASSED = 60.0  # m after it: the signal ends
MERGE_MIN_SPEED = 3.0
# the lane phase: from the exit window down to the final window the signal is a pulse to move over, only while the model sees another
# lane on that side; never two pulses closer than the gap (seconds, metres driven), shorter as the exit gets near so the car is in
# the exit lane about 1 km before it, with some room for waiting on traffic in the next lane
PULSE_S = 7.0
LANE_GAP_FAST = (30.0, 400.0)
LANE_GAP_FAST_NEAR = (15.0, 200.0)  # under 1.5 km to go
LANE_GAP_FAST_LAST = (10.0, 100.0)  # under 1 km to go
LANE_GAP_SLOW = (10.0, 50.0)  # roads under 60 km/h: 10 s between pulses (50 m is under 10 s of driving above 18 km/h)
# The model's road-edge test flickers (Dec 11 drive: 190 flips in 167 s; five right lane changes began while it read "no lane"), so a
# single reading decides nothing: no pulse only when it said "no lane" for NO_ROOM_SHARE of the last ROOM_WINDOW_S, or when
# MAX_IDLE_PULSES pulses in a row were followed by no lane change at all (the car is already in the lane it can reach).
ROOM_WINDOW_S = 10.0
ROOM_MIN_COVERAGE_S = 5.0
NO_ROOM_SHARE = 0.9
MAX_IDLE_PULSES = 2
GRACE_S = 1.0  # after we stop, the car's signal flashes on for a moment: it is not the driver's
FORGET_S = 3.0  # a maneuver that is gone this long is a new one next time


def _clamp(value: float, low: float, high: float) -> float:
  return min(max(value, low), high)


def exit_window(motorway: bool, limit_mps: float, v: float) -> float:
  """How far ahead of an exit / fork the signal starts: 3.75 km on a motorway or where the limit is 90 km/h or more."""
  if motorway or limit_mps >= HIGHWAY_LIMIT:
    return HIGHWAY_EXIT_M
  seconds, low, high = EXPRESSWAY_EXIT if limit_mps >= EXPRESSWAY_LIMIT else ROAD_EXIT
  return _clamp(seconds * v, low, high)


def final_window(motorway: bool, limit_mps: float, v: float) -> float:
  """How far ahead of the exit the signal for the ramp itself starts (150-450 m): before it only the lane pulses."""
  if motorway or limit_mps >= HIGHWAY_LIMIT:
    seconds, low, high = FINAL_HIGHWAY
  elif limit_mps >= EXPRESSWAY_LIMIT:
    seconds, low, high = FINAL_EXPRESSWAY
  else:
    seconds, low, high = FINAL_ROAD
  return _clamp(seconds * v, low, high)


def _is_fast(motorway: bool, limit_mps: float, v: float) -> bool:
  return motorway or limit_mps >= EXPRESSWAY_LIMIT or v >= EXPRESSWAY_LIMIT


def lane_gap(motorway: bool, limit_mps: float, v: float, remaining: float) -> tuple[float, float]:
  """(seconds, metres) that have to pass after a lane pulse before the next one."""
  if _is_fast(motorway, limit_mps, v):
    return LANE_GAP_FAST_LAST if remaining < 1000.0 else LANE_GAP_FAST_NEAR if remaining < 1500.0 else LANE_GAP_FAST
  return LANE_GAP_SLOW


def lane_room(road_edge_stds, lane_line_probs, road_edges, left: bool) -> bool | None:
  """Whether the model sees another lane on that side: False when a road edge is close and the outer lane line is missing (the
  same test that blocks lane changes at the road edge), None when the model gives no answer."""
  i = 0 if left else 1
  try:
    edge_prob = min(max(1.0 - float(road_edge_stds[i]), 0.0), 1.0)
    line_prob = float(lane_line_probs[0 if left else 3])
    clearance = abs(float(road_edges[i].y[0])) - 1.08
  except (IndexError, TypeError, AttributeError, ValueError):
    return None
  return not (edge_prob > 0.35 and line_prob < 0.2 and clearance < 3.7)


def wanted(route: RouteTurn | None, motorway: bool, v_ego: float, limit_mps: float = 0.0) -> tuple[str, int] | None:
  """('exit', 'lane' or 'turn', TurnDirection) of the maneuver to signal now, or None. 'lane' is the move over to the exit lane,
  well before the ramp; 'exit' the ramp itself. limit_mps: the route's speed limit here (0 unknown)."""
  if route is None:
    return None
  v = max(v_ego, 0.0)
  options = []
  if route.exit_direction != TurnDirection.none and v >= EXIT_MIN_SPEED:
    if -EXIT_PASSED <= route.exit_distance <= exit_window(motorway, limit_mps, v):
      kind = "exit" if route.exit_distance <= final_window(motorway, limit_mps, v) else "lane"
      options.append((route.exit_distance, (kind, route.exit_direction)))
  merge_direction = getattr(route, "merge_direction", TurnDirection.none)
  merge_distance = getattr(route, "merge_distance", 10000.0)
  if merge_direction != TurnDirection.none and v >= MERGE_MIN_SPEED:
    seconds, low, high = MERGE_WINDOW
    if -MERGE_PASSED <= merge_distance <= _clamp(seconds * v, low, high):
      options.append((merge_distance, ("merge", merge_direction)))
  # the maneuver after the first of each kind (a quick second fork or turn): ahead of the first one's end it already counts, so the
  # signal switches the moment the first is passed
  next_exit_direction = getattr(route, "next_exit_direction", TurnDirection.none)
  next_exit_distance = getattr(route, "next_exit_distance", 10000.0)
  if next_exit_direction != TurnDirection.none and v >= EXIT_MIN_SPEED and 0 <= next_exit_distance <= final_window(motorway, limit_mps, v):
    options.append((next_exit_distance, ("exit", next_exit_direction)))
  if route.direction != TurnDirection.none:
    seconds, low, high = TURN_WINDOW
    if -TURN_PASSED <= route.distance <= _clamp(seconds * v, low, high):
      options.append((route.distance, ("turn", route.direction)))
  next_direction = getattr(route, "next_direction", TurnDirection.none)
  next_distance = getattr(route, "next_distance", 10000.0)
  if next_direction != TurnDirection.none and 0 <= next_distance <= _clamp(TURN_WINDOW[0] * v, TURN_WINDOW[1], TURN_WINDOW[2]):
    options.append((next_distance, ("turn", next_direction)))
  # a maneuver still ahead beats one that is passed (the next fork on a ramp: the signal switches sides in time)
  return min(options, key=lambda option: (option[0] < 0, abs(option[0])))[1] if options else None


class SignalAssist:
  def __init__(self):
    self._current: tuple[str, int] | None = None
    self._started = 0.0
    self._sending = False
    self._stopped_at = -1e9
    self._inhibited: tuple[str, int] | None = None
    self._gone_since: float | None = None
    # the lane pulses
    self._odo = 0.0
    self._last_now: float | None = None
    self._lane_key: tuple[str, int] | None = None
    self._pulse_until = -1e9
    self._pulse_start = -1e9
    self._pulse_end = -1e9
    self._pulse_end_odo = -1e9
    self._room_hist: list[tuple[float, bool]] = []
    self._idle_pulses = 0

  def _stop(self, now: float) -> None:
    if self._sending:
      self._stopped_at = now
    self._sending = False

  def _lane(self, now: float, key: tuple[str, int], route: RouteTurn, motorway: bool, v_ego: float, left_blinker: bool,
            right_blinker: bool, limit_mps: float, room: bool | None) -> tuple[bool, bool]:
    """The move over to the exit lane: a pulse, not a continuous signal, and only while another lane is there."""
    left = key[1] == TurnDirection.turnLeft
    if key != self._lane_key:  # a new exit: no earlier pulse counts
      self._lane_key = key
      self._pulse_until = self._pulse_end = self._pulse_end_odo = -1e9
      self._room_hist = []
      self._idle_pulses = 0
    if room is not None:
      self._room_hist.append((now, room))
    self._room_hist = [(t, r) for t, r in self._room_hist if now - t <= ROOM_WINDOW_S]
    if now < self._pulse_until:
      if now - self._pulse_start >= GRACE_S and (right_blinker if left else left_blinker):  # the other stalk: the driver decides
        self._pulse_until, self._pulse_end, self._pulse_end_odo = -1e9, now, self._odo
        self._sending = False
        return False, False
      self._sending = True
      return left, not left
    if self._sending:  # the pulse is over
      self._sending = False
      self._stopped_at = now
      self._pulse_end, self._pulse_end_odo = now, self._odo
    if (left_blinker or right_blinker) and not now - self._stopped_at < GRACE_S:  # the driver's own signal: it counts as a pulse
      self._pulse_end, self._pulse_end_odo = now, self._odo
      return False, False
    if not self._room_hist or now - self._room_hist[0][0] < ROOM_MIN_COVERAGE_S:  # no answer (yet): no guessing
      return False, False
    if sum(1 for _, r in self._room_hist if not r) >= NO_ROOM_SHARE * len(self._room_hist):  # the model is sure: no lane that side
      return False, False
    if self._idle_pulses >= MAX_IDLE_PULSES:  # pulses with no lane change after them: nothing to move into
      return False, False
    gap_s, gap_m = lane_gap(motorway, limit_mps, max(v_ego, 0.0), max(route.exit_distance, 0.0))
    if now - self._pulse_end < gap_s or self._odo - self._pulse_end_odo < gap_m:
      return False, False
    self._pulse_until, self._pulse_start = now + PULSE_S, now
    self._idle_pulses += 1  # reset by any lane change
    self._pulse_end, self._pulse_end_odo = now, self._odo  # replaced by the end of the pulse when it is over
    self._sending = True
    return left, not left

  def update(self, now: float, route: RouteTurn | None, motorway: bool, v_ego: float, left_blinker: bool, right_blinker: bool,
             limit_mps: float = 0.0, room_left: bool | None = None, room_right: bool | None = None,
             lane_changing: bool = False) -> tuple[bool, bool]:
    """(left, right) turn signal requests. room_left / room_right: whether the model sees another lane on that side (lane_room)."""
    if self._last_now is not None:
      self._odo += max(v_ego, 0.0) * min(max(now - self._last_now, 0.0), 1.0)
    self._last_now = now
    if lane_changing:
      self._idle_pulses = 0
    want = wanted(route, motorway, v_ego, limit_mps)
    if want is not None and want[0] == "lane" and route is not None:
      self._current = None
      self._gone_since = None
      room = room_left if want[1] == TurnDirection.turnLeft else room_right
      return self._lane(now, want, route, motorway, v_ego, left_blinker, right_blinker, limit_mps, room)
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
