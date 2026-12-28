from openpilot.cereal import log, custom
from openpilot.common.params import Params
from openpilot.common.parameterized import parameterized
from openpilot.common.test import OpenpilotTestCase

from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper, LaneChangeState, LaneChangeDirection
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import LaneTurnController, LANE_CHANGE_SPEED_MIN
from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeMode


TurnDirection = custom.ModelDataV2SP.TurnDirection


class TestLaneTurnDesire(OpenpilotTestCase):
  @parameterized.expand([
    (True, False, 5, False, False, TurnDirection.turnLeft),
    (False, True, 6, False, False, TurnDirection.turnRight),
    (True, False, 9, False, False, TurnDirection.none),
    (True, False, 7, True, False, TurnDirection.none),
    (False, True, 6, False, True, TurnDirection.none),
    (False, False, 5, False, False, TurnDirection.none),
    (True, True, 5, False, False, TurnDirection.none),
  ])
  def test_lane_turn_desire_conditions(self, left_blinker, right_blinker, v_ego, blindspot_left, blindspot_right, expected):
    dh = DesireHelper()
    controller = LaneTurnController(dh)
    controller.enabled = True
    controller.lane_turn_value = LANE_CHANGE_SPEED_MIN
    controller.turn_direction = TurnDirection.none
    controller.update_lane_turn(blindspot_left, blindspot_right, left_blinker, right_blinker, v_ego)
    assert controller.get_turn_direction() == expected

  def test_lane_turn_desire_disabled(self):
    dh = DesireHelper()
    controller = LaneTurnController(dh)
    controller.enabled = False
    controller.lane_turn_value = LANE_CHANGE_SPEED_MIN
    controller.turn_direction = TurnDirection.none
    controller.update_lane_turn(False, False, True, False, 7)
    assert controller.get_turn_direction() == TurnDirection.none

  def test_lane_turn_overrides_lane_change(self):
    dh = DesireHelper()
    controller = LaneTurnController(dh)
    controller.enabled = True
    controller.lane_turn_value = LANE_CHANGE_SPEED_MIN
    controller.turn_direction = TurnDirection.none
    # left turn desire
    controller.update_lane_turn(False, False, True, False, 5)
    assert controller.get_turn_direction() == TurnDirection.turnLeft
    # right turn desire
    controller.update_lane_turn(False, False, False, True, 6)
    assert controller.get_turn_direction() == TurnDirection.turnRight
    # no turn
    controller.update_lane_turn(False, False, False, False, 7)
    assert controller.get_turn_direction() == TurnDirection.none

  @parameterized.expand([
    (8.93, TurnDirection.turnLeft),  # just below threshold
    (8.96, TurnDirection.none),  # above threshold
    (8.95, TurnDirection.none),  # just above threshold
  ])
  def test_lane_turn_desire_speed_boundary(self, v_ego, expected):
    dh = DesireHelper()
    controller = LaneTurnController(dh)
    controller.enabled = True
    controller.lane_turn_value = LANE_CHANGE_SPEED_MIN
    controller.turn_direction = TurnDirection.none
    controller.update_lane_turn(False, True, True, False, v_ego)
    assert controller.get_turn_direction() == expected


class DummyCarState:
  def __init__(self, vEgo=0, leftBlinker=False, rightBlinker=False, leftBlindspot=False, rightBlindspot=False,
               steeringPressed=False, steeringTorque=0, brakePressed=False):
    self.vEgo = vEgo
    self.leftBlinker = leftBlinker
    self.rightBlinker = rightBlinker
    self.leftBlindspot = leftBlindspot
    self.rightBlindspot = rightBlindspot
    self.steeringPressed = steeringPressed
    self.steeringTorque = steeringTorque
    self.brakePressed = brakePressed


def set_lane_turn_params():
  params = Params()
  params.put("LaneTurnDesire", True)
  params.put("LaneTurnValue", 20.0)


class TestDesireHelperIntegration(OpenpilotTestCase):
  @parameterized.expand([
    # Lane turn desire overrides lane change desire
    (DummyCarState(vEgo=5, leftBlinker=True, rightBlinker=False, leftBlindspot=False, rightBlindspot=False), True, 1.0,
     log.Desire.turnLeft),
    (DummyCarState(vEgo=7, leftBlinker=False, rightBlinker=True, leftBlindspot=False, rightBlindspot=False), True, 1.0,
     log.Desire.turnRight),
    # Lane change desire only (no turn desires)
    (DummyCarState(vEgo=9, leftBlinker=True, rightBlinker=False, leftBlindspot=False, rightBlindspot=False,
                   steeringPressed=True, steeringTorque=1), True, 1.0, log.Desire.laneChangeLeft),
    (DummyCarState(vEgo=9, leftBlinker=False, rightBlinker=True, leftBlindspot=False, rightBlindspot=False,
                   steeringPressed=True, steeringTorque=-1), True, 1.0, log.Desire.laneChangeRight),
    # No desire (inactive)
    (DummyCarState(vEgo=9, leftBlinker=False, rightBlinker=False), False, 1.0, log.Desire.none),
    (DummyCarState(vEgo=4, leftBlinker=False, rightBlinker=False), True, 1.0, log.Desire.none),  # No blinkers? no desire!
  ], names=["carstate", "lateral_active", "lane_change_prob", "expected_desire"])
  def test_desire_helper_integration(self, carstate, lateral_active, lane_change_prob, expected_desire, set_lane_turn_params):
    dh = DesireHelper()
    dh.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGE
    for _ in range(10):
      dh.update(carstate, lateral_active, lane_change_prob,
                left_edge_detected=False, right_edge_detected=False)
    assert dh.desire == expected_desire

  def test_nudge_overrides_edge_detection(self, set_lane_turn_params):
    """Manual steering nudge should override road edge detection and allow lane change."""
    dh = DesireHelper()
    dh.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGE
    carstate = DummyCarState(vEgo=15, leftBlinker=True, steeringPressed=True, steeringTorque=1)
    for _ in range(10):
      dh.update(carstate, True, 1.0, left_edge_detected=True, right_edge_detected=False)
    assert dh.lane_change_state == LaneChangeState.laneChangeStarting
    assert dh.lane_change_direction == LaneChangeDirection.left
    assert dh.desire == log.Desire.laneChangeLeft

  def test_nudge_does_not_override_bsm(self, set_lane_turn_params):
    """Manual steering nudge must NOT override BSM blindspot detection."""
    dh = DesireHelper()
    dh.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGE
    carstate = DummyCarState(vEgo=15, leftBlinker=True, leftBlindspot=True, steeringPressed=True, steeringTorque=1)
    for _ in range(10):
      dh.update(carstate, True, 1.0, left_edge_detected=False, right_edge_detected=False)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh.desire == log.Desire.none

  def test_edge_blocks_auto_lane_change(self, set_lane_turn_params):
    """Road edge detection should still block auto (nudgeless) lane changes."""
    dh = DesireHelper()
    dh.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGELESS
    dh.alc.param_read_counter = 1
    carstate = DummyCarState(vEgo=15, leftBlinker=True)
    for _ in range(10):
      dh.update(carstate, True, 1.0, left_edge_detected=True, right_edge_detected=False)
    assert dh.lane_change_state == LaneChangeState.preLaneChange
    assert dh.desire == log.Desire.none

  def test_auto_lane_change_allowed_without_edge(self, set_lane_turn_params):
    """Auto lane change should proceed when no edge and no BSM detected."""
    dh = DesireHelper()
    dh.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGELESS
    dh.alc.param_read_counter = 1
    carstate = DummyCarState(vEgo=15, leftBlinker=True)
    for _ in range(10):
      dh.update(carstate, True, 1.0, left_edge_detected=False, right_edge_detected=False)
    assert dh.lane_change_state == LaneChangeState.laneChangeStarting
    assert dh.desire == log.Desire.laneChangeLeft

  def test_right_edge_does_not_block_left_lane_change(self, set_lane_turn_params):
    """Edge on opposite side should not affect lane change direction."""
    dh = DesireHelper()
    dh.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGELESS
    dh.alc.param_read_counter = 1
    carstate = DummyCarState(vEgo=15, leftBlinker=True)
    for _ in range(10):
      dh.update(carstate, True, 1.0, left_edge_detected=False, right_edge_detected=True)
    assert dh.lane_change_state == LaneChangeState.laneChangeStarting
    assert dh.desire == log.Desire.laneChangeLeft


# ---------------------------------------------------------------------------------------------------- snjvirtual C3XL: the route's turn

def make_controller():
  from openpilot.common.constants import CV
  from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
  dh = DesireHelper()
  controller = dh.lane_turn_controller
  controller.enabled = True
  controller.lane_turn_value = 10 * CV.MPH_TO_MS  # the driver's setting: turns only below 10 mph
  return controller


def test_the_route_turn_confirms_a_matching_blinker_up_to_20_mph():
  from openpilot.common.constants import CV
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn, TurnDirection
  c = make_controller()
  v = 15 * CV.MPH_TO_MS
  c.update_lane_turn(False, False, False, True, v)
  assert c.get_turn_direction() == TurnDirection.none  # 15 mph, no route: above the 10 mph setting
  c.update_lane_turn(False, False, False, True, v, RouteTurn(TurnDirection.turnRight, 40.0))
  assert c.get_turn_direction() == TurnDirection.none  # the route turns right in 40 m: too early to steer into it
  c.update_lane_turn(False, False, False, True, v, RouteTurn(TurnDirection.turnRight, 12.0))
  assert c.get_turn_direction() == TurnDirection.turnRight  # in 12 m: a turn
  c.update_lane_turn(False, False, True, False, v, RouteTurn(TurnDirection.turnRight, 12.0))
  assert c.get_turn_direction() == TurnDirection.none  # the other blinker: the route doesn't help
  c.update_lane_turn(False, False, False, True, v, RouteTurn(TurnDirection.turnRight, 300.0))
  assert c.get_turn_direction() == TurnDirection.none  # still far
  c.update_lane_turn(False, False, False, True, 25 * CV.MPH_TO_MS, RouteTurn(TurnDirection.turnRight, 12.0))
  assert c.get_turn_direction() == TurnDirection.none  # above 20 mph: a lane change, as always


def test_no_blinker_means_no_turn_even_with_the_route():
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn, TurnDirection
  c = make_controller()
  for _ in range(100):
    c.update_lane_turn(False, False, False, False, 3.0, RouteTurn(TurnDirection.turnLeft, 10.0))
    assert c.get_turn_direction() == TurnDirection.none


def test_a_blinker_dropping_out_mid_turn_is_bridged_briefly():
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import ROUTE_TURN_HOLD_FRAMES, RouteTurn, TurnDirection
  c = make_controller()
  c.update_lane_turn(False, False, True, False, 3.0, RouteTurn(TurnDirection.turnLeft, 5.0))
  assert c.get_turn_direction() == TurnDirection.turnLeft
  for _ in range(ROUTE_TURN_HOLD_FRAMES):
    c.update_lane_turn(False, False, False, False, 3.0, RouteTurn(TurnDirection.turnLeft, 0.0))
    assert c.get_turn_direction() == TurnDirection.turnLeft
  c.update_lane_turn(False, False, False, False, 3.0, RouteTurn(TurnDirection.turnLeft, 0.0))
  assert c.get_turn_direction() == TurnDirection.none  # at most 2 s
  c.update_lane_turn(False, False, True, False, 3.0, RouteTurn(TurnDirection.turnLeft, 5.0))
  c.update_lane_turn(False, False, False, False, 3.0, RouteTurn(TurnDirection.turnLeft, -20.0))
  assert c.get_turn_direction() == TurnDirection.none  # past the turn point: no bridge
  c.update_lane_turn(False, False, True, False, 3.0, None)
  c.update_lane_turn(False, False, False, False, 3.0, None)
  assert c.get_turn_direction() == TurnDirection.none  # no route: as before


def test_route_turn_reads_navroutesp():
  from types import SimpleNamespace as NS
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import NONE_DISTANCE, RouteTurn, TurnDirection, route_turn

  def bus(**msg):
    fields = {"active": True, "onRoute": True, "turnDistance": NONE_DISTANCE, "turnModifier": "", "turnAngle": 0.0,
              "branchLeftDistance": NONE_DISTANCE,
              "branchRightDistance": NONE_DISTANCE, "exitDistance": NONE_DISTANCE, "exitModifier": "",
              "nextTurnDistance": NONE_DISTANCE, "nextTurnModifier": "", "nextExitDistance": NONE_DISTANCE, "nextExitModifier": "",
              "mergeDistance": NONE_DISTANCE, "mergeModifier": ""}
    fields.update(msg)
    return NS(data={"navRouteSP": NS(**fields)}, recv_time={"navRouteSP": 100.0}, __getitem__=None)

  class Bus:
    def __init__(self, **msg):
      b = bus(**msg)
      self.data, self.recv_time = b.data, b.recv_time

    def __getitem__(self, key):
      return self.data[key]
  turn = route_turn(Bus(turnDistance=50.0, turnModifier="left", turnAngle=-90.0, branchLeftDistance=50.0), 10.0, now=100.5)
  assert turn == RouteTurn(TurnDirection.turnLeft, 45.0, -90.0, 45.0, NONE_DISTANCE, TurnDirection.none, NONE_DISTANCE)
  second = route_turn(Bus(turnDistance=50.0, turnModifier="right", nextTurnDistance=110.0, nextTurnModifier="left",
                          exitDistance=200.0, exitModifier="slight right", nextExitDistance=700.0, nextExitModifier="slight left"), 10.0, now=100.5)
  assert second.next_direction == TurnDirection.turnLeft and second.next_distance == 105.0
  assert second.next_exit_direction == TurnDirection.turnLeft and second.next_exit_distance == 695.0
  merging = route_turn(Bus(mergeDistance=300.0, mergeModifier="slight left"), 10.0, now=100.5)
  assert merging.merge_direction == TurnDirection.turnLeft and merging.merge_distance == 295.0
  assert route_turn(Bus(), 10.0, now=100.5).direction == TurnDirection.none  # on the route, no turn near: still says so
  exit_ = route_turn(Bus(exitDistance=300.0, exitModifier="slight right"), 25.0, now=100.0)
  assert exit_.exit_direction == TurnDirection.turnRight and exit_.exit_distance == 300.0
  assert route_turn(Bus(turnDistance=50.0, turnModifier="right"), 10.0, now=110.0) is None  # stale


def test_a_blinker_with_no_road_on_that_side_is_not_a_turn():
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import NONE_DISTANCE, RouteTurn, TurnDirection
  c = make_controller()
  no_road = RouteTurn(TurnDirection.none, NONE_DISTANCE, branch_left=NONE_DISTANCE, branch_right=NONE_DISTANCE)
  c.update_lane_turn(False, False, False, True, 3.0, no_road)
  assert c.get_turn_direction() == TurnDirection.none  # nothing to turn into: a low-speed lane change or a misfire
  side_road = RouteTurn(TurnDirection.none, NONE_DISTANCE, branch_left=NONE_DISTANCE, branch_right=25.0)
  c.update_lane_turn(False, False, False, True, 3.0, side_road)
  assert c.get_turn_direction() == TurnDirection.turnRight  # a side road 25 m ahead: a turn
  c.update_lane_turn(False, False, True, False, 3.0, side_road)
  assert c.get_turn_direction() == TurnDirection.none  # but nothing on the left
  c.update_lane_turn(False, False, True, False, 3.0, None)
  assert c.get_turn_direction() == TurnDirection.turnLeft  # off the route: as before


def test_the_turn_ends_when_the_gyro_says_the_car_has_turned():
  import math
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn, TurnDirection
  c = make_controller()
  rate = math.radians(30.0)  # 30 deg/s to the right
  frames = 0
  distance = 10.0
  while c.get_turn_direction() == TurnDirection.turnRight or frames == 0:
    c.update_lane_turn(False, False, False, True, 4.0, RouteTurn(TurnDirection.turnRight, distance, 90.0), bearing_rate=rate)
    distance -= 4.0 * 0.05
    frames += 1
    assert frames < 200
  assert 2.4 <= frames * 0.05 <= 2.7  # 75 of the route's 90 degrees, at 30 deg/s
  for _ in range(20):  # the blinker still on: no new turn
    c.update_lane_turn(False, False, False, True, 4.0, RouteTurn(TurnDirection.turnRight, distance, 90.0), bearing_rate=0.0)
    assert c.get_turn_direction() == TurnDirection.none
  c.update_lane_turn(False, False, False, False, 4.0, None)
  c.update_lane_turn(False, False, False, True, 4.0, RouteTurn(TurnDirection.turnRight, 10.0, 90.0), bearing_rate=0.0)
  assert c.get_turn_direction() == TurnDirection.turnRight  # a new blinker: a new turn


def test_the_route_exit_asks_the_model_to_keep_to_that_side():
  from types import SimpleNamespace as NS
  from openpilot.cereal import log
  from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import NONE_DISTANCE, RouteTurn, TurnDirection
  dh = DesireHelper()

  def cs(right=False, left=False, v=25.0):
    return NS(vEgo=v, leftBlinker=left, rightBlinker=right, leftBlindspot=False, rightBlindspot=False, steeringPressed=False,
              steeringTorque=0.0, brakePressed=False)
  exit_right = RouteTurn(TurnDirection.none, NONE_DISTANCE, exit_direction=TurnDirection.turnRight, exit_distance=250.0)
  dh.update(cs(right=True), True, 0.0, route_turn=exit_right)
  assert dh.desire == log.Desire.keepRight
  dh.update(cs(), True, 0.0, route_turn=exit_right)
  assert dh.desire == log.Desire.none  # no blinker: the driver hasn't asked
  dh.update(cs(left=True), True, 0.0, route_turn=exit_right)
  assert dh.desire != log.Desire.keepRight  # the other way
  far = RouteTurn(TurnDirection.none, NONE_DISTANCE, exit_direction=TurnDirection.turnRight, exit_distance=900.0)
  dh.update(cs(right=True), True, 0.0, route_turn=far)
  assert dh.desire == log.Desire.none
  dh.update(cs(right=True), True, 0.0, route_turn=None)
  assert dh.desire == log.Desire.none  # no route: as before


def test_an_assist_requested_blinker_waits_for_the_route_turn_window():
  from openpilot.common.constants import CV
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn, TurnDirection
  c = make_controller()
  v = 15 * CV.MPH_TO_MS
  # the assist's own signal 200 m before the turn is not a turn request
  c.update_lane_turn(False, False, False, True, v, RouteTurn(TurnDirection.turnRight, 200.0), False, True)
  assert c.get_turn_direction() == TurnDirection.none
  # close to the turn the signal counts as before
  c.update_lane_turn(False, False, False, True, v, RouteTurn(TurnDirection.turnRight, 12.0), False, True)
  assert c.get_turn_direction() == TurnDirection.turnRight


def test_the_turn_desire_starts_only_close_to_the_turn_point_and_a_left_turn_later_than_a_right_one():
  """Dec 11 drive: the model began steering left 26-37 m (3-4 s) before a junction, cut the corner into the oncoming lane."""
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn, TurnDirection
  v = 8.8  # about 32 km/h
  for distance, left, right in ((48.0, False, False), (30.0, False, False), (25.0, True, False), (18.0, True, True), (12.0, True, True)):
    c = make_controller()
    c.update_lane_turn(False, False, True, False, v, RouteTurn(TurnDirection.turnLeft, distance))
    assert (c.get_turn_direction() == TurnDirection.turnLeft) == left, (distance, "left")
    c = make_controller()
    c.update_lane_turn(False, False, False, True, v, RouteTurn(TurnDirection.turnRight, distance))
    assert (c.get_turn_direction() == TurnDirection.turnRight) == right, (distance, "right")
  c = make_controller()  # standing, the start is at the junction point
  c.update_lane_turn(False, False, True, False, 0.0, RouteTurn(TurnDirection.turnLeft, 28.0))
  assert c.get_turn_direction() == TurnDirection.none
  c.update_lane_turn(False, False, True, False, 0.0, RouteTurn(TurnDirection.turnLeft, 4.0))
  assert c.get_turn_direction() == TurnDirection.turnLeft


def test_a_blinker_for_another_road_than_the_route_turn_is_not_held_back():
  from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import RouteTurn, TurnDirection
  c = make_controller()
  c.update_lane_turn(False, False, True, False, 3.0, RouteTurn(TurnDirection.turnRight, 40.0))  # the route turns right, the blinker is left
  assert c.get_turn_direction() == TurnDirection.turnLeft


# ---------------------------------------------------------------------------------------------------- comma ports (v1.0 line)

def test_a_wheel_held_through_engage_is_not_a_lane_change_nudge():
  """comma 8201ea4179: only a steering press that starts after engaging counts as a nudge."""
  dh = DesireHelper()
  dh.alc.lane_change_set_timer = AutoLaneChangeMode.NUDGE
  dh.alc.param_read_counter = 1
  held = DummyCarState(vEgo=20, rightBlinker=True, steeringPressed=True, steeringTorque=-3.0)
  dh.update(held, False, 0.0)  # not engaged: the wheel is held
  for _ in range(10):
    dh.update(held, True, 0.0)  # engaged with the wheel still held: no nudge
  assert dh.lane_change_state != LaneChangeState.laneChangeStarting
  dh.update(DummyCarState(vEgo=20, rightBlinker=True), True, 0.0)  # released
  dh.update(held, True, 0.0)  # pressed again after engaging: a nudge
  assert dh.lane_change_state == LaneChangeState.laneChangeStarting


def test_the_cruise_accel_follows_the_set_speed_without_a_one_second_lag():
  """comma c06483b969: no smoothing of the cruise accel; it is only limited by the jerk and clipped. The planner module needs the
  compiled MPC library, so the function is read from its source."""
  import ast
  from pathlib import Path
  import numpy as np
  src = (Path(__file__).parents[5] / "selfdrive/controls/lib/longitudinal_planner.py").read_text()
  tree = ast.parse(src)
  wanted = {"A_CRUISE_MIN", "ACCEL_MAX", "J_CRUISE_BP", "J_CRUISE_VALS"}
  ns = {"np": np, "ACCEL_MAX": 2.0, "A_CRUISE_MIN": -1.2}
  for node in tree.body:
    if isinstance(node, ast.Assign) and any(getattr(t, "id", None) in {"J_CRUISE_BP", "J_CRUISE_VALS"} for t in node.targets):
      exec(compile(ast.Module([node], []), "planner", "exec"), ns)
    if isinstance(node, ast.FunctionDef) and node.name == "get_cruise_accel":
      exec(compile(ast.Module([node], []), "planner", "exec"), ns)
  assert wanted & set(ns) >= {"J_CRUISE_BP", "J_CRUISE_VALS"}
  get_cruise_accel = ns["get_cruise_accel"]
  a = get_cruise_accel(20.0, 15.0, 0.0, 0.0, 0.05)
  assert 0.0 < a < 0.2  # one step: the jerk limit decides, not a 1 s filter
  a = 0.0
  for _ in range(60):  # 3 s: a firm step response
    a = get_cruise_accel(20.0, 15.0, a, a, 0.05)
  assert a > 1.0
