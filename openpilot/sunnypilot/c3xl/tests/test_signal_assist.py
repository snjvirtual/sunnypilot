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


def test_a_motorway_exit_is_signalled_up_to_3_km_ahead():
  v = 27.0  # ~100 km/h
  assert wanted(route(exit_=(R, 3500.0)), True, v) is None
  assert wanted(route(exit_=(R, 2900.0)), True, v) == ("exit", R)
  assert wanted(route(exit_=(R, 5.0)), True, v) == ("exit", R)
  assert wanted(route(exit_=(R, -30.0)), True, v) == ("exit", R)  # still on the ramp's point
  assert wanted(route(exit_=(R, -50.0)), True, v) is None         # passed


def test_a_road_with_a_limit_of_90_or_more_counts_as_a_highway_too():
  kph = 1 / 3.6
  assert wanted(route(exit_=(R, 2900.0)), False, 25.0, limit_mps=100 * kph) == ("exit", R)
  assert wanted(route(exit_=(R, 2900.0)), False, 25.0, limit_mps=89 * kph) is None  # a slower expressway: 1-1.5 km
  assert wanted(route(exit_=(R, 900.0)), False, 25.0, limit_mps=80 * kph) == ("exit", R)  # 20 s at 90 km/h, min 1 km
  assert wanted(route(exit_=(R, 1400.0)), False, 25.0, limit_mps=80 * kph) is None
  assert wanted(route(exit_=(R, 1100.0)), False, 15.0, limit_mps=70 * kph) is None  # 20 s at 15 m/s = 300 m: the minimum is 1 km
  assert wanted(route(exit_=(R, 950.0)), False, 15.0, limit_mps=70 * kph) == ("exit", R)


def test_a_city_road_exit_is_signalled_300_to_600_m_ahead_and_almost_stopped_never():
  assert wanted(route(exit_=(R, 350.0)), False, 10.0, limit_mps=50 / 3.6) is None
  assert wanted(route(exit_=(R, 280.0)), False, 10.0, limit_mps=50 / 3.6) == ("exit", R)
  assert wanted(route(exit_=(R, 290.0)), False, 20.0) == ("exit", R)  # unknown limit: a road; 14 s at 20 m/s = 280 m, at least 300
  assert wanted(route(exit_=(R, 550.0)), False, 40.0) == ("exit", R)  # 14 s at 40 m/s = 560 m (60 km/h+ would be an expressway if the limit were known)
  assert wanted(route(exit_=(R, 550.0)), False, 20.0) is None
  assert wanted(route(exit_=(R, 100.0)), True, 2.0) is None           # almost stopped: no exit signal


def test_a_junction_turn_is_signalled_about_200_m_ahead():
  assert wanted(route(turn=(L, 130.0)), False, 5.0) is None          # slow: 14 s * 5 m/s = 70 -> the 120 m minimum
  assert wanted(route(turn=(L, 100.0)), False, 5.0) == ("turn", L)
  assert wanted(route(turn=(L, 0.0)), False, 0.0) == ("turn", L)     # waiting at the junction
  assert wanted(route(turn=(L, 190.0)), False, 14.0) == ("turn", L)  # ~50 km/h: about 200 m
  assert wanted(route(turn=(L, 250.0)), False, 14.0) is None
  assert wanted(route(turn=(L, 290.0)), False, 25.0) == ("turn", L)  # faster: up to 300 m
  assert wanted(route(turn=(L, -9.0)), False, 5.0) == ("turn", L)
  assert wanted(route(turn=(L, -12.0)), False, 5.0) is None


def test_the_nearest_maneuver_wins_and_no_route_means_nothing():
  assert wanted(route(turn=(L, 50.0), exit_=(R, 200.0)), True, 20.0) == ("turn", L)
  assert wanted(route(turn=(L, 250.0), exit_=(R, 100.0)), True, 20.0) == ("exit", R)
  assert wanted(None, True, 20.0) is None
  assert SignalAssist().update(0.0, None, True, 20.0, False, False) == (False, False)


def test_it_signals_the_side_until_the_maneuver_is_passed():
  a = SignalAssist()
  assert a.update(0.0, route(exit_=(R, 300.0)), True, 27.0, False, False) == (False, True)
  assert a.update(1.0, route(exit_=(R, 270.0)), True, 27.0, False, True) == (False, True)  # the car's own signal now shows ours
  assert a.update(2.0, route(turn=(L, 40.0)), False, 5.0, False, True) == (True, False)    # a new maneuver of the other side
  assert a.update(3.0, route(), False, 5.0, True, False) == (False, False)                # passed: off


def test_a_signal_the_driver_set_is_left_alone_for_that_maneuver():
  a = SignalAssist()
  assert a.update(0.0, route(exit_=(R, 300.0)), True, 27.0, False, True) == (False, False)  # the stalk is already on
  assert a.update(5.0, route(exit_=(R, 200.0)), True, 27.0, False, False) == (False, False)  # even after the stalk is off
  a.update(6.0, route(), True, 27.0, False, False)
  assert a.update(10.0, route(exit_=(R, 300.0)), True, 27.0, False, False) == (False, True)   # a new maneuver (forgotten after 3 s)


def test_the_stalk_the_other_way_ends_it_and_so_does_a_long_signal():
  a = SignalAssist()
  assert a.update(0.0, route(exit_=(R, 300.0)), True, 27.0, False, False) == (False, True)
  assert a.update(1.0, route(exit_=(R, 280.0)), True, 27.0, True, False) == (False, False)  # driver signals left
  assert a.update(2.0, route(exit_=(R, 260.0)), True, 27.0, False, False) == (False, False)
  b = SignalAssist()
  assert b.update(0.0, route(turn=(L, 0.0)), False, 0.0, False, False) == (True, False)
  assert b.update(sa.MAX_SIGNAL_S["turn"] + 1.0, route(turn=(L, 0.0)), False, 0.0, False, False) == (False, False)  # waited too long


def test_the_signal_that_flashes_after_we_stop_is_not_taken_for_the_drivers():
  a = SignalAssist()
  a.update(0.0, route(exit_=(R, 300.0)), True, 27.0, False, False)
  assert a.update(1.0, route(), True, 27.0, False, True) == (False, False)  # passed: we stop, the car still shows the signal
  assert a.update(1.4, route(turn=(L, 40.0)), False, 5.0, False, True) == (True, False)  # a new junction right after: not inhibited


def test_the_setting_is_a_file_off_by_default(tmp_path, monkeypatch):
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  assert not c3xl_settings.turn_signal_assist_enabled()
  c3xl_settings.set_turn_signal_assist_enabled(True)
  assert c3xl_settings.turn_signal_assist_enabled()
  c3xl_settings.set_turn_signal_assist_enabled(False)
  assert not c3xl_settings.turn_signal_assist_enabled()
