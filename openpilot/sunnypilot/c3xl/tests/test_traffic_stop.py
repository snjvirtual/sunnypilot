from openpilot.cereal import log
from openpilot.sunnypilot.c3xl.traffic_stop import (StopGlow, TrafficStopDetector, glow_alpha, planned_stop_distance,
                                                      radar_lead_distances)

DT = 0.05
T = [0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0]  # s, like modelV2's 10 s plan


def plan_stopping_at(d: float, v0: float):
  """A plan that decelerates evenly from v0 to a stop d metres ahead, then stays put."""
  a = v0 * v0 / (2 * d)
  t_stop = v0 / a
  vx = [max(v0 - a * t, 0.0) for t in T]
  px = [min(v0 * t - 0.5 * a * t * t, d) if t < t_stop else d for t in T]
  return vx, px


def plan_cruising(v0: float):
  return [v0] * len(T), [v0 * t for t in T]


def run(det, seconds, v_ego, plan, leads=(), active=True):
  state = det.state
  for _ in range(int(seconds / DT)):
    state = det.update(DT, v_ego, plan[0], plan[1], leads, active)
  return state


def test_planned_stop_distance():
  vx, px = plan_stopping_at(40.0, 12.0)
  d = planned_stop_distance(vx, px)
  assert d is not None and 30.0 < d <= 40.0
  assert planned_stop_distance(*plan_cruising(20.0)) is None
  assert planned_stop_distance([0.2, 0.0], [0.0, 0.0]) == 0.0
  assert planned_stop_distance([], []) is None
  assert planned_stop_distance([1.0, 2.0], [0.0]) is None


def test_amber_while_approaching_then_red_while_waiting_then_clear():
  det = TrafficStopDetector()
  assert run(det, 2.0, 15.0, plan_cruising(15.0)) == StopGlow.NONE
  assert run(det, 1.5, 12.0, plan_stopping_at(60.0, 12.0)) == StopGlow.AMBER
  assert run(det, 1.0, 0.0, ([0.0] * len(T), [0.0] * len(T))) == StopGlow.RED  # halted at the line
  assert run(det, 2.0, 0.0, plan_cruising(3.0)) == StopGlow.NONE  # green: the plan moves off


def test_no_glow_when_stopping_behind_a_lead():
  det = TrafficStopDetector()
  plan = plan_stopping_at(30.0, 10.0)
  assert run(det, 3.0, 10.0, plan, leads=(35.0,)) == StopGlow.NONE
  assert run(det, 2.0, 0.0, ([0.0] * len(T), [0.0] * len(T)), leads=(6.0,)) == StopGlow.NONE


def test_a_lead_far_past_the_stop_does_not_hide_it():
  det = TrafficStopDetector()
  assert run(det, 1.5, 12.0, plan_stopping_at(40.0, 12.0), leads=(120.0,)) == StopGlow.AMBER


def test_parked_or_standing_without_an_approach_never_glows_red():
  det = TrafficStopDetector()
  still = ([0.0] * len(T), [0.0] * len(T))
  assert run(det, 5.0, 0.0, still) == StopGlow.NONE  # started already stopped (parked, queue)
  assert run(det, 1.5, 12.0, plan_stopping_at(60.0, 12.0), active=False) == StopGlow.NONE  # in park / offroad


def test_a_single_flicker_of_a_stop_in_the_plan_is_ignored():
  det = TrafficStopDetector()
  run(det, 2.0, 15.0, plan_cruising(15.0))
  vx, px = plan_stopping_at(60.0, 15.0)
  assert det.update(DT, 15.0, vx, px) == StopGlow.NONE
  assert run(det, 1.0, 15.0, plan_cruising(15.0)) == StopGlow.NONE


def test_moving_off_without_a_new_plan_frame_ends_red():
  det = TrafficStopDetector()
  run(det, 1.5, 12.0, plan_stopping_at(60.0, 12.0))
  run(det, 1.0, 0.0, ([0.0] * len(T), [0.0] * len(T)))
  assert det.state == StopGlow.RED
  for _ in range(10):
    det.update(DT, 5.0)  # no new model frame
  assert det.state != StopGlow.RED


def test_glow_pulses_within_range():
  for state in (StopGlow.AMBER, StopGlow.RED):
    values = [glow_alpha(state, t / 10) for t in range(40)]
    assert 0.5 <= min(values) < max(values) <= 1.0
  assert glow_alpha(StopGlow.NONE, 1.0) == 0.0


def test_a_traffic_light_on_the_route_makes_the_stop_count_sooner_and_further_out():
  plan = plan_stopping_at(170.0, 36.0)  # a stop 170 m out at 130 km/h (inside the 10 s plan): beyond the usual range
  det = TrafficStopDetector()
  assert run(det, 3.0, 36.0, plan) == StopGlow.NONE
  det = TrafficStopDetector()
  state = StopGlow.NONE
  for _ in range(int(3.0 / DT)):
    state = det.update(DT, 36.0, plan[0], plan[1], (), True, signal_ahead=175.0)
  assert state == StopGlow.AMBER  # the route has a traffic light there: expected
  det = TrafficStopDetector()
  frames = 0
  near = plan_stopping_at(60.0, 12.0)
  while det.update(DT, 12.0, near[0], near[1], (), True, signal_ahead=62.0) != StopGlow.AMBER:
    frames += 1
  det2 = TrafficStopDetector()
  frames2 = 0
  while det2.update(DT, 12.0, near[0], near[1], (), True) != StopGlow.AMBER:
    frames2 += 1
  assert frames < frames2  # sooner with the light expected


def test_radar_leads_read_from_a_real_radarstate():
  """On a real cereal message (not a stand-in): LeadData's field is `present`; the UI crash-looped reading `status`."""
  msg = log.RadarState.new_message()
  msg.leadOne.present, msg.leadOne.dRel = True, 31.5
  msg.leadTwo.present, msg.leadTwo.dRel = False, 60.0
  reader = log.RadarState.from_bytes(msg.to_bytes())
  with reader as rs:
    assert radar_lead_distances(rs) == [31.5]
  assert radar_lead_distances(log.RadarState.new_message()) == []
