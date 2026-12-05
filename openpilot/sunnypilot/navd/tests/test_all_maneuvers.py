"""navd tells the screen the maneuvers ahead (navInstruction.allManeuvers), built into a real message of the schema's own types."""
import pytest

pytest.importorskip("openpilot.cereal")
from openpilot.cereal import log
from openpilot.selfdrive.navigation import navd


def steps():
  """A Mapbox route as navd keeps it: each step's `maneuver` is what happens at its START and `distance` is how long the step is."""
  def step(distance, kind, modifier=None):
    maneuver = {"type": kind, **({"modifier": modifier} if modifier else {})}
    return {"distance": distance, "maneuver": maneuver}
  return [step(0, "depart"), step(420, "turn", "right"), step(200, "turn", "left"), step(1500, "off ramp", "right"), step(0, "arrive")]


def build(step_idx, distance_to_maneuver, limit=navd.MAX_MANEUVERS):
  instruction = log.Event.new_message().init("navInstruction")
  navd.set_all_maneuvers(instruction, steps(), step_idx, distance_to_maneuver, limit)
  return [(round(m.distance), m.type, m.modifier) for m in instruction.allManeuvers]


def test_the_first_is_the_one_the_banner_announces_the_rest_follow_with_their_distance_from_now():
  # on step 0 the banner announces the start of step 1 (the right turn), 300 m ahead
  assert build(0, 300.0) == [(300, "turn", "right"), (720, "turn", "left"), (920, "off ramp", "right")]


def test_at_most_the_limit_and_the_arrival_is_a_maneuver_too():
  assert build(1, 100.0, limit=2) == [(100, "turn", "left"), (300, "off ramp", "right")]
  assert build(2, 50.0) == [(50, "off ramp", "right"), (1550, "arrive", "")]


def test_on_the_last_step_there_is_nothing_ahead():
  assert build(4, 10.0) == []


def test_a_distance_just_behind_zero_is_zero_and_missing_fields_are_empty():
  instruction = log.Event.new_message().init("navInstruction")
  navd.set_all_maneuvers(instruction, [{"distance": 5}, {"distance": 70}, {}], 0, -4.0)
  assert [(m.distance, m.type, m.modifier) for m in instruction.allManeuvers] == [(0.0, "", ""), (70.0, "", "")]
