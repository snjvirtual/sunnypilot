"""snjvirtual C3XL: Turn Signal Assist: which maneuver of the route gets a turn signal, and that it never fights the driver."""
from dataclasses import dataclass

from openpilot.sunnypilot.c3xl import settings as c3xl_settings, signal_assist as sa
from openpilot.sunnypilot.c3xl.signal_assist import SignalAssist, wanted

L, R, N = sa.TurnDirection.turnLeft, sa.TurnDirection.turnRight, sa.TurnDirection.none
NONE_DISTANCE = 10000.0


@dataclass(frozen=True)
class RouteTurn:  # the fields of lane_turn_desire.RouteTurn that the assist reads
  direction: int
  distance: float
  exit_direction: int
  exit_distance: float


def route(turn=(N, NONE_DISTANCE), exit_=(N, NONE_DISTANCE)):
  return RouteTurn(direction=turn[0], distance=turn[1], exit_direction=exit_[0], exit_distance=exit_[1])


def test_a_motorway_exit_is_a_lane_move_up_to_3750_m_ahead_then_the_ramp_signal_in_the_last_300_to_450_m():
  v = 27.0  # ~100 km/h: 15 s = 405 m
  assert wanted(route(exit_=(R, 4200.0)), True, v) is None
  assert wanted(route(exit_=(R, 3700.0)), True, v) == ("lane", R)
  assert wanted(route(exit_=(R, 410.0)), True, v) == ("lane", R)
  assert wanted(route(exit_=(R, 400.0)), True, v) == ("exit", R)
  assert wanted(route(exit_=(R, 5.0)), True, v) == ("exit", R)
  assert wanted(route(exit_=(R, -30.0)), True, v) == ("exit", R)  # still on the ramp's point
  assert wanted(route(exit_=(R, -100.0)), True, v) == ("exit", R)  # the ramp is entered: the signal stays on (the exit-keep desire needs it)
  assert wanted(route(exit_=(R, -130.0)), True, v) is None         # passed
  assert wanted(route(exit_=(R, 290.0)), True, 11.0) == ("exit", R) and wanted(route(exit_=(R, 310.0)), True, 11.0) == ("lane", R)  # slow: 300 m
  assert wanted(route(exit_=(R, 440.0)), True, 40.0) == ("exit", R) and wanted(route(exit_=(R, 460.0)), True, 40.0) == ("lane", R)  # fast: 450 m


def test_a_road_with_a_limit_of_90_or_more_counts_as_a_highway_too():
  kph = 1 / 3.6
  assert wanted(route(exit_=(R, 3700.0)), False, 25.0, limit_mps=100 * kph) == ("lane", R)
  assert wanted(route(exit_=(R, 3700.0)), False, 25.0, limit_mps=89 * kph) is None  # a slower expressway: 1.25-1.9 km
  assert wanted(route(exit_=(R, 1200.0)), False, 25.0, limit_mps=80 * kph) == ("lane", R)  # 25 s at 90 km/h, min 1.25 km
  assert wanted(route(exit_=(R, 290.0)), False, 25.0, limit_mps=80 * kph) == ("exit", R)  # 12 s = 300 m, 225-375 m
  assert wanted(route(exit_=(R, 1900.0)), False, 25.0, limit_mps=80 * kph) is None
  assert wanted(route(exit_=(R, 1300.0)), False, 15.0, limit_mps=70 * kph) is None  # 25 s at 15 m/s = 375 m: the minimum is 1.25 km
  assert wanted(route(exit_=(R, 1200.0)), False, 15.0, limit_mps=70 * kph) == ("lane", R)


def test_a_city_road_exit_is_a_lane_move_375_to_750_m_ahead_then_the_ramp_signal_150_to_300_m_ahead():
  assert wanted(route(exit_=(R, 400.0)), False, 10.0, limit_mps=50 / 3.6) is None
  assert wanted(route(exit_=(R, 370.0)), False, 10.0, limit_mps=50 / 3.6) == ("lane", R)
  assert wanted(route(exit_=(R, 140.0)), False, 10.0, limit_mps=50 / 3.6) == ("exit", R)   # 12 s at 10 m/s = 120 m, at least 150
  assert wanted(route(exit_=(R, 230.0)), False, 20.0) == ("exit", R)                      # 12 s at 20 m/s = 240 m
  assert wanted(route(exit_=(R, 250.0)), False, 20.0) == ("lane", R)
  assert wanted(route(exit_=(R, 690.0)), False, 40.0) == ("lane", R)
  assert wanted(route(exit_=(R, 550.0)), False, 20.0) is None
  assert wanted(route(exit_=(R, 100.0)), True, 2.0) is None           # almost stopped: no exit signal


def test_a_junction_turn_is_signalled_about_300_m_ahead():
  assert wanted(route(turn=(L, 190.0)), False, 5.0) is None          # slow: 21 s * 5 m/s = 105 -> the 180 m minimum
  assert wanted(route(turn=(L, 170.0)), False, 5.0) == ("turn", L)
  assert wanted(route(turn=(L, 0.0)), False, 0.0) == ("turn", L)     # waiting at the junction
  assert wanted(route(turn=(L, 290.0)), False, 14.0) == ("turn", L)  # ~50 km/h: about 300 m
  assert wanted(route(turn=(L, 330.0)), False, 14.0) is None
  assert wanted(route(turn=(L, 440.0)), False, 25.0) == ("turn", L)  # faster: up to 450 m
  assert wanted(route(turn=(L, 460.0)), False, 25.0) is None
  assert wanted(route(turn=(L, -9.0)), False, 5.0) == ("turn", L)
  assert wanted(route(turn=(L, -12.0)), False, 5.0) is None


def test_the_nearest_maneuver_wins_and_no_route_means_nothing():
  assert wanted(route(turn=(L, 50.0), exit_=(R, 200.0)), True, 20.0) == ("turn", L)
  assert wanted(route(turn=(L, 250.0), exit_=(R, 100.0)), True, 20.0) == ("exit", R)
  assert wanted(None, True, 20.0) is None
  assert SignalAssist().update(0.0, None, True, 20.0, False, False) == (False, False)


def test_it_signals_the_ramp_until_it_is_passed():
  a = SignalAssist()
  assert a.update(0.0, route(exit_=(R, 200.0)), True, 27.0, False, False) == (False, True)
  assert a.update(1.0, route(exit_=(R, 170.0)), True, 27.0, False, True) == (False, True)  # the car's own signal now shows ours
  assert a.update(2.0, route(turn=(L, 40.0)), False, 5.0, False, True) == (True, False)    # a new maneuver of the other side
  assert a.update(3.0, route(), False, 5.0, True, False) == (False, False)                # passed: off


def test_a_signal_the_driver_set_is_left_alone_for_that_maneuver():
  a = SignalAssist()
  assert a.update(0.0, route(exit_=(R, 200.0)), True, 27.0, False, True) == (False, False)  # the stalk is already on
  assert a.update(5.0, route(exit_=(R, 100.0)), True, 27.0, False, False) == (False, False)  # even after the stalk is off
  a.update(6.0, route(), True, 27.0, False, False)
  assert a.update(10.0, route(exit_=(R, 200.0)), True, 27.0, False, False) == (False, True)   # a new maneuver (forgotten after 3 s)


def test_the_stalk_the_other_way_ends_it_and_so_does_a_long_signal():
  a = SignalAssist()
  assert a.update(0.0, route(exit_=(R, 200.0)), True, 27.0, False, False) == (False, True)
  assert a.update(1.0, route(exit_=(R, 180.0)), True, 27.0, True, False) == (False, False)  # driver signals left
  assert a.update(2.0, route(exit_=(R, 160.0)), True, 27.0, False, False) == (False, False)
  b = SignalAssist()
  assert b.update(0.0, route(turn=(L, 0.0)), False, 0.0, False, False) == (True, False)
  assert b.update(sa.MAX_SIGNAL_S["turn"] + 1.0, route(turn=(L, 0.0)), False, 0.0, False, False) == (False, False)  # waited too long


def test_the_signal_that_flashes_after_we_stop_is_not_taken_for_the_drivers():
  a = SignalAssist()
  a.update(0.0, route(exit_=(R, 200.0)), True, 27.0, False, False)
  assert a.update(1.0, route(), True, 27.0, False, True) == (False, False)  # passed: we stop, the car still shows the signal
  assert a.update(1.4, route(turn=(L, 40.0)), False, 5.0, False, True) == (True, False)  # a new junction right after: not inhibited


def drive_lane(a, t0, t1, exit_start, v=27.0, room=True, left_blinker=False, right_blinker=False, step=0.5, lane_changing=False):
  """Calls update every `step` s from t0 to t1 while the exit gets nearer; returns [(t, (left, right))] of the requests."""
  out, t = [], t0
  while t <= t1:
    ahead = exit_start - v * (t - t0)
    out.append((t, a.update(t, route(exit_=(R, ahead)), True, v, left_blinker, right_blinker, 0.0, room(t) if callable(room) else room,
                                        room(t) if callable(room) else room, lane_changing(t) if callable(lane_changing) else lane_changing)))
    t += step
  return out


def pulses(out):
  """[(start, end)] of the stretches with a request on."""
  found, start = [], None
  for t, (left, right) in out:
    if (left or right) and start is None:
      start = t
    if not (left or right) and start is not None:
      found.append((start, t))
      start = None
  if start is not None:
    found.append((start, out[-1][0]))
  return found


def test_the_lane_move_is_a_pulse_at_least_30_s_and_400_m_apart_on_a_fast_road():
  a = SignalAssist()
  out = drive_lane(a, 0.0, 90.0, 3000.0, lane_changing=lambda t: (t % 5) < 0.5)  # 27 m/s
  p = pulses(out)
  assert len(p) >= 4
  assert all(abs((e - s) - sa.PULSE_S) <= 0.6 for s, e in p[:-1])  # each pulse about 7 s (the last one is cut by the end of the run)
  assert p[1][0] - p[0][1] >= 30.0 - 0.6  # 30 s between the end of one and the start of the next, while the exit is far
  assert all(p[i + 1][0] - p[i][1] >= sa.LANE_GAP_FAST_LAST[0] - 0.6 for i in range(len(p) - 1))  # and never under 10 s once it is near
  # slower, 12 m/s: 400 m needs 33 s
  b = SignalAssist()
  p = pulses(drive_lane(b, 0.0, 200.0, 3000.0, v=12.0, lane_changing=lambda t: (t % 5) < 0.5))
  assert len(p) >= 3
  assert p[1][0] - p[0][1] >= 400.0 / 12.0 - 1.0
  assert all(p[i + 1][0] - p[i][1] >= sa.LANE_GAP_FAST_LAST[0] - 1.0 for i in range(len(p) - 1))


def test_no_lane_move_in_the_right_most_lane_and_none_without_an_answer_from_the_model():
  a = SignalAssist()
  assert pulses(drive_lane(a, 0.0, 60.0, 3000.0, room=False)) == []
  b = SignalAssist()
  assert pulses(drive_lane(b, 0.0, 60.0, 3000.0, room=None)) == []  # the model gives no answer: no guessing
  c = SignalAssist()
  out = drive_lane(c, 0.0, 10.0, 3000.0)
  assert pulses(out)[0][0] >= sa.ROOM_MIN_COVERAGE_S  # some seconds of readings first


def test_a_flickering_road_edge_test_does_not_stop_the_pulses():
  """Dec 11 drive: the right-side reading flipped 190 times in 167 s, and five right lane changes began while it read 'no lane'."""
  a = SignalAssist()
  flicker = lambda t: int(t * 2) % 3 != 0  # 'no lane' a third of the time  # noqa: E731
  assert len(pulses(drive_lane(a, 0.0, 100.0, 3000.0, room=flicker, lane_changing=lambda t: (t % 5) < 0.5))) >= 3
  b = SignalAssist()
  mostly_no = lambda t: 40.0 <= t < 40.5  # 'lane' 10% of the time: the model is sure  # noqa: E731
  assert pulses(drive_lane(b, 0.0, 35.0, 3000.0, room=mostly_no)) == []


def test_two_pulses_with_no_lane_change_after_them_stop_the_pulses_until_a_lane_changes():
  a = SignalAssist()
  p = pulses(drive_lane(a, 0.0, 90.0, 3000.0))  # the model says 'lane' but the car never changes lane
  assert len(p) == sa.MAX_IDLE_PULSES
  b = SignalAssist()
  p = pulses(drive_lane(b, 0.0, 110.0, 3000.0, lane_changing=lambda t: (t % 40) in (3.0, 3.5)))  # a lane change after each pulse
  assert len(p) >= 3


def test_the_gap_shrinks_as_the_exit_gets_near():
  assert sa.lane_gap(True, 0.0, 27.0, 2500.0) == sa.LANE_GAP_FAST
  assert sa.lane_gap(True, 0.0, 27.0, 1400.0) == sa.LANE_GAP_FAST_NEAR
  assert sa.lane_gap(True, 0.0, 27.0, 900.0) == sa.LANE_GAP_FAST_LAST
  assert sa.lane_gap(False, 40 / 3.6, 10.0, 300.0) == sa.LANE_GAP_SLOW
  assert sa.lane_gap(False, 40 / 3.6, 10.0, 150.0) == sa.LANE_GAP_SLOW == (10.0, 50.0)  # city roads: 10 s


def test_a_pulse_gives_way_to_the_driver_and_the_driver_signal_counts_as_one():
  a = SignalAssist()
  out = drive_lane(a, 0.0, 6.0, 3000.0)
  assert pulses(out)
  b = SignalAssist()
  out = drive_lane(b, 0.0, 6.0, 3000.0, right_blinker=True)  # the driver already signals: we add nothing, and the gap starts
  assert pulses(out) == []
  c = SignalAssist()
  drive_lane(c, 0.0, 3.0, 3000.0)  # a pulse is on (to the right)
  assert c.update(3.5, route(exit_=(R, 2900.0)), True, 27.0, True, False, 0.0, True, True) == (False, False)  # the stalk the other way


def test_lane_room_follows_the_road_edge_test():
  class Edge:
    def __init__(self, y):
      self.y = [y]
  stds = [0.1, 0.1]  # edges seen well
  assert sa.lane_room(stds, [0.9, 0.9, 0.9, 0.9], [Edge(-5.0), Edge(5.0)], False) is True       # lines everywhere: lanes beyond
  assert sa.lane_room(stds, [0.9, 0.9, 0.9, 0.05], [Edge(-5.0), Edge(3.0)], False) is False     # road edge 1.9 m beside, no outer line
  assert sa.lane_room(stds, [0.9, 0.9, 0.9, 0.05], [Edge(-5.0), Edge(6.5)], False) is True      # edge far: another lane fits
  assert sa.lane_room(stds, [0.05, 0.9, 0.9, 0.9], [Edge(-3.0), Edge(5.0)], True) is False
  assert sa.lane_room([], [], [], True) is None


def test_the_setting_is_a_file_off_by_default(tmp_path, monkeypatch):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  assert not c3xl_settings.turn_signal_assist_enabled()
  c3xl_settings.set_turn_signal_assist_enabled(True)
  assert c3xl_settings.turn_signal_assist_enabled()
  c3xl_settings.set_turn_signal_assist_enabled(False)
  assert not c3xl_settings.turn_signal_assist_enabled()


def test_a_quick_second_fork_switches_the_signal_at_once():
  v = 20.0
  # still 60 m past the ramp's first fork (right), the next fork (left) 90 m ahead: the one ahead wins
  assert wanted(route(exit_=(L, 90.0)), True, v) == ("exit", L)
  a = SignalAssist()
  assert a.update(0.0, route(exit_=(R, -20.0)), True, v, False, False) == (False, True)
  assert a.update(1.0, route(exit_=(R, -40.0)), True, v, False, True) == (False, True)
  assert a.update(2.0, route(exit_=(L, 90.0)), True, v, False, True) == (True, False)  # the car's own signal still shows the old side
  assert a.update(3.0, route(exit_=(L, 70.0)), True, v, True, False) == (True, False)
  # a maneuver ahead beats one that is passed, whichever kind
  assert wanted(route(turn=(L, 30.0), exit_=(R, -10.0)), False, v) == ("turn", L)


def test_the_maneuver_after_the_first_counts_as_soon_as_the_first_is_passed():
  @dataclass(frozen=True)
  class Route2(RouteTurn):
    next_direction: int = N
    next_distance: float = NONE_DISTANCE
    next_exit_direction: int = N
    next_exit_distance: float = NONE_DISTANCE
  v = 14.0
  # a right turn at its point, a left turn 60 m on: the left is signalled from the moment the right is passed, not from the midpoint
  assert wanted(Route2(R, 1.0, N, NONE_DISTANCE, L, 61.0), False, v) == ("turn", R)    # the first is still ahead
  assert wanted(Route2(R, -1.0, N, NONE_DISTANCE, L, 59.0), False, v) == ("turn", L)   # passed: the second
  assert wanted(Route2(R, -1.0, N, NONE_DISTANCE), False, v) == ("turn", R)            # no second: the first until it is 10 m behind
  # a second fork far ahead is not signalled yet
  assert wanted(Route2(N, NONE_DISTANCE, R, 10.0, N, NONE_DISTANCE, L, 1000.0), True, 27.0) == ("exit", R)
  assert wanted(Route2(N, NONE_DISTANCE, R, -5.0, N, NONE_DISTANCE, L, 90.0), True, 27.0) == ("exit", L)
  a = SignalAssist()
  assert a.update(0.0, Route2(N, NONE_DISTANCE, R, 10.0, N, NONE_DISTANCE, L, 90.0), True, 27.0, False, False) == (False, True)
  assert a.update(1.0, Route2(N, NONE_DISTANCE, R, -17.0, N, NONE_DISTANCE, L, 73.0), True, 27.0, False, True) == (True, False)


def test_a_merge_is_signalled_from_150_to_450_m_ahead_until_60_m_past():
  @dataclass(frozen=True)
  class Route3(RouteTurn):
    merge_direction: int = N
    merge_distance: float = NONE_DISTANCE
  v = 25.0  # 12 s = 300 m
  assert wanted(Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, L, 400.0), False, v) is None
  assert wanted(Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, L, 290.0), False, v) == ("merge", L)
  assert wanted(Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, L, -50.0), False, v) == ("merge", L)
  assert wanted(Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, L, -70.0), False, v) is None
  assert wanted(Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, R, 460.0), False, 40.0) is None and \
         wanted(Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, R, 440.0), False, 40.0) == ("merge", R)  # up to 450 m
  assert wanted(Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, L, 100.0), False, 1.0) is None  # standing still: no merge
  a = SignalAssist()
  assert a.update(0.0, Route3(N, NONE_DISTANCE, N, NONE_DISTANCE, L, 200.0), False, v, False, False) == (True, False)
