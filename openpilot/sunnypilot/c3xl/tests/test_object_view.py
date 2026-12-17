"""snjvirtual C3XL: the objects of Road Camera View "Off": our lane and the ones beside it, smoothed, held 3 s, one per object."""
from types import SimpleNamespace as NS

import pytest

from openpilot.sunnypilot.c3xl import object_view as ov
from openpilot.sunnypilot.c3xl.object_view import Detection, ObjectView


def run(view, frames, v_ego=20.0, path=((0, 50, 100), (0, 0, 0)), lead=None, t0=100.0, dt=0.05, toward=(0, 0)):
  out = None
  for i, dets in enumerate(frames):
    out = view.update(t0 + i * dt, dets, v_ego, list(path[0]), list(path[1]), lead, toward)
  return out


def test_only_our_lane_and_the_lanes_beside_it():
  dets = [Detection("a", 30, 0.2, 0), Detection("b", 40, 3.5, 0), Detection("c", 50, -3.7, 0), Detection("far", 60, 9.0, 0)]
  shown = run(ObjectView(), [dets])
  assert {o.key: o.lane for o in shown} == {"a": 0, "b": 1, "c": -1}


def test_lanes_follow_the_bend_of_the_path():
  path = ((0, 50, 100), (0, 5.0, 20.0))  # the road bends left: 5 m at 50 m
  shown = run(ObjectView(), [[Detection("a", 50, 5.2, 0), Detection("b", 50, 1.5, 0)]], path=path)
  assert {o.key: o.lane for o in shown} == {"a": 0, "b": -1}


def test_a_vanished_object_is_held_three_seconds_then_goes():
  view = ObjectView()
  run(view, [[Detection("a", 30, 0, 0)]] * 5)
  held = run(view, [[]] * 40, t0=100.25)  # 2 s later
  assert [o.key for o in held] == ["a"] and held[0].alpha == pytest.approx(1.0)
  fading = run(view, [[]] * 16, t0=102.25)  # 2.8 s
  assert fading and fading[0].alpha < 1.0
  assert run(view, [[]] * 10, t0=103.1) == []  # past 3 s


def test_a_held_object_coasts_with_its_speed():
  view = ObjectView()
  run(view, [[Detection("a", 30, 0, 2.0)]] * 40)  # 2 s: the speed filter has settled
  held = run(view, [[]] * 20, t0=102.0)  # 1 s without it
  assert held[0].d == pytest.approx(32.0, abs=0.6)


def test_something_else_in_its_place_ends_the_hold():
  view = ObjectView()
  run(view, [[Detection("a", 30, 0, 0)]] * 5)
  shown = run(view, [[Detection("b", 32, 0.3, 0)]], t0=100.5)
  assert [o.key for o in shown] == ["b"]


def test_a_renumbered_track_keeps_its_smoothed_place():
  view = ObjectView()
  run(view, [[Detection("r1", 30, 0, 0)]] * 40)
  shown = run(view, [[Detection("r7", 33, 0.5, 0)]], t0=102.0)  # same car, new id, a jumpy reading
  assert [o.key for o in shown] == ["r7"] and shown[0].d < 31.5  # glides from 30, doesn't jump to 33


def test_a_jump_is_smoothed_and_reached_without_overshoot():
  view = ObjectView()
  run(view, [[Detection("a", 30, 0, 0)]] * 20)
  first = run(view, [[Detection("a", 34, 0, 0)]], t0=101.0)[0].d
  assert 30 < first < 31.5
  ds = [run(view, [[Detection("a", 34, 0, 0)]], t0=101.05 + i * 0.05)[0].d for i in range(40)]
  assert ds[-1] == pytest.approx(34, abs=0.1) and max(ds) <= 34.01


def test_the_model_lead_and_the_radar_lead_are_one_car_and_radar_wins():
  shown = run(ObjectView(), [[Detection("model0", 30.8, 0.2, 0), Detection("r3", 30, 0, 0)]])
  assert [o.key for o in shown] == ["r3"]


def test_motion_classes():
  assert ov.motion_of(0.0, 20.0) == ov.MOVING
  assert ov.motion_of(-20.0, 20.0) == ov.STOPPED
  assert ov.motion_of(-30.0, 20.0) == ov.ONCOMING


def test_detections_from_radar_model_and_lead():
  pts = [NS(trackId=4, dRel=30.0, yRel=0.1, vRel=-1.0), NS(trackId=9, dRel=45.0, yRel=3.6, vRel=0.0)]
  leads = [NS(prob=0.9, x=[31.0], y=[0.0], v=[18.0])]
  dets, lead_key = ov.detections_from(pts, leads, NS(present=True, dRel=30.2, yRel=0.0, vRel=-1.0), v_ego=20.0)
  assert lead_key == "r4"
  model = next(d for d in dets if d.key == "model0")
  assert model.v_rel == pytest.approx(-2.0)  # the model gives the lead's own speed
  dets, lead_key = ov.detections_from([], [], NS(present=True, dRel=25.0, yRel=0.0, vRel=0.0))
  assert lead_key == "lead" and dets[0].key == "lead"


def test_turning_or_moving_toward_a_side_shows_its_oncoming_lanes():
  oncoming = Detection("o", 40, 9.0, -35.0)  # two and a half lanes left: the oncoming side
  assert run(ObjectView(), [[oncoming]]) == []  # driving straight: not shown
  shown = run(ObjectView(), [[oncoming]], toward=(2, 0))
  assert [(o.key, o.lane, o.motion) for o in shown] == [("o", 2, ov.ONCOMING)]
  assert run(ObjectView(), [[oncoming]], toward=(0, 2)) == []  # moving right doesn't show the left


def test_what_counts_as_moving_toward_a_side():
  T = ov.TOWARD_EXTRA_LANES
  assert ov.toward_sides(False, False, "none", [1, 0, 0, 0, 0]) == (0, 0)
  assert ov.toward_sides(True, False, "none", []) == (T, 0)  # turn signal
  assert ov.toward_sides(False, False, "right", []) == (0, T)  # lane change under way
  assert ov.toward_sides(False, False, "none", [0.2, 0.7, 0, 0, 0]) == (T, 0)  # the model wants to turn left (before it moves)
  assert ov.toward_sides(False, False, "none", [0.5, 0, 0, 0, 0.5]) == (0, T)  # lane change desire right
  assert ov.toward_sides(False, False, "none", [], (0, 40, 80), (0, -4.0, -12.0)) == (0, T)  # the path bends right


def test_stopped_objects_show_only_in_our_lane_or_as_the_lead():
  left = Detection("p", 30, 3.6, -20.0)  # left lane, standing still while we drive 20 m/s
  right = Detection("r", 35, -3.6, -20.0)  # right lane, parked
  lead = Detection("l", 25, 0.0, -20.0)  # the car ahead, stopped at a light
  queue = Detection("q", 40, 0.2, -20.0)  # another stopped car in our lane, beyond the lead
  shown = run(ObjectView(), [[left, right, lead, queue, Detection("o", 50, -3.6, -40.0)]], lead="l")
  assert {o.key for o in shown} == {"l", "q", "o"}  # our lane's stopped cars and the oncoming car, nothing stopped beside us
  assert next(o for o in shown if o.key == "l").motion == ov.STOPPED


def test_stopped_cars_beside_us_show_while_we_are_below_walking_speed():
  beside = Detection("b", 8, 3.6, 0.0)  # the car waiting in the left lane
  assert [o.key for o in run(ObjectView(), [[beside]], v_ego=0.5)] == ["b"]  # we wait too: shown
  view = ObjectView()
  run(view, [[beside]], v_ego=0.5)
  assert run(view, [[Detection("b", 8, 3.6, -10.0)]], v_ego=10.0, t0=101.0) == []  # we drive off, it stays: hidden again
