"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
from dataclasses import dataclass

from openpilot.cereal import custom

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.navd.route_slot import route_message

TurnDirection = custom.ModelDataV2SP.TurnDirection

LANE_CHANGE_SPEED_MIN = 20 * CV.MPH_TO_MS

# snjvirtual C3XL: the navigation route (navRouteSP) and the turn desire. Never a turn without the blinker; on the route:
# (1) a blinker that matches the route's next turn, this close to it, means "turn" up to LANE_CHANGE_SPEED_MIN even when Lane Turn
#     Value is set lower;
# (2) a blinker toward a side where the map has no road to turn into nearby (no junction with a road off that side) is not a turn
#     (it was a lane change at low speed, or a misfire): no turn desire;
# (3) the turn ends when the gyro says the car has turned through the route's angle (less TURN_DONE_MARGIN_DEG), even with the
#     blinker still on: the model stops being told to turn and straightens out; it doesn't restart until the blinker goes off;
# (4) a blinker that drops out mid-turn (the stalk self-cancelling) is bridged for at most ROUTE_TURN_HOLD_FRAMES while the turn
#     isn't done and its point isn't passed.
# (5) the turn desire for the route's own turn starts only close to the turn point, not as soon as the blinker is on at low speed: from
#     TURN_START (base m, seconds of driving) before it. On the Dec 11 drive the model began steering left 26-37 m (3-4 s) before a
#     junction (about 40 m before the route's turn point, in front of the stop line), cut the corner into the oncoming lane and the
#     driver had to take over. The route's turn point is on the exit side of the junction; the owner's own left turn starts to turn
#     about 19 m (3 s, 22 km/h) before it, level with the middle of the junction, and is 45 degrees round 1.5 m before it.
#     Beyond ROUTE_TURN_WATCH m the route's turn is too far to be the turn meant.
ROUTE_TURN_AHEAD = 60.0  # m before the turn point
TURN_START = {TurnDirection.turnLeft: (5.0, 2.5), TurnDirection.turnRight: (6.0, 1.5)}
ROUTE_TURN_WATCH = 500.0
ROUTE_TURN_PASSED = 15.0  # m after it
ROUTE_TURN_HOLD_FRAMES = 40  # 2 s at the model's 20 Hz
BRANCH_BEHIND, BRANCH_AHEAD = 20.0, 50.0  # m: a road to turn into must be this close
TURN_DONE_MARGIN_DEG = 15.0
TURN_DONE_MIN_DEG = 45.0
ROUTE_TURN_MODIFIERS = {"left": TurnDirection.turnLeft, "sharp left": TurnDirection.turnLeft,
                        "right": TurnDirection.turnRight, "sharp right": TurnDirection.turnRight}
NONE_DISTANCE = 10000.0


@dataclass(frozen=True)
class RouteTurn:
  direction: int  # TurnDirection of the route's nearest left/right turn (none: no turn near)
  distance: float  # m to its point (negative once passed)
  angle: float = 90.0  # deg it turns, right positive
  branch_left: float | None = None  # m to the nearest junction with a road off to the left; None: not known (no suppression)
  branch_right: float | None = None
  exit_direction: int = TurnDirection.none  # the route's next exit ramp or fork, for the keep desire
  exit_distance: float = NONE_DISTANCE
  next_direction: int = TurnDirection.none  # the turn / exit after those (a quick second one): Turn Signal Assist prepares for it
  next_distance: float = NONE_DISTANCE
  next_exit_direction: int = TurnDirection.none
  next_exit_distance: float = NONE_DISTANCE
  merge_direction: int = TurnDirection.none  # the merge onto another road (the end of an on-ramp): Turn Signal Assist signals it
  merge_distance: float = NONE_DISTANCE


def _side(modifier: str) -> int:
  return TurnDirection.turnLeft if "left" in modifier else (TurnDirection.turnRight if "right" in modifier else TurnDirection.none)


def route_turn(sm, v_ego: float, now: float | None = None) -> RouteTurn | None:
  """What the route says about turning here (navRouteSP, on the route and fresh), or None off the route."""
  import time
  now = time.monotonic() if now is None else now
  msg = route_message(sm, now)
  if msg is None:
    return None
  moved = max(0.0, v_ego) * max(0.0, now - sm.recv_time["navRouteSP"])

  def dist(value):
    return float(value) - moved if float(value) < NONE_DISTANCE else NONE_DISTANCE
  direction = ROUTE_TURN_MODIFIERS.get(msg.turnModifier, TurnDirection.none) if float(msg.turnDistance) < NONE_DISTANCE else TurnDirection.none
  return RouteTurn(direction, dist(msg.turnDistance), float(msg.turnAngle) or 90.0, dist(msg.branchLeftDistance),
                   dist(msg.branchRightDistance), _side(msg.exitModifier) if float(msg.exitDistance) < NONE_DISTANCE else TurnDirection.none,
                   dist(msg.exitDistance),
                   ROUTE_TURN_MODIFIERS.get(msg.nextTurnModifier, TurnDirection.none) if float(msg.nextTurnDistance) < NONE_DISTANCE else TurnDirection.none,
                   dist(msg.nextTurnDistance),
                   _side(msg.nextExitModifier) if float(msg.nextExitDistance) < NONE_DISTANCE else TurnDirection.none,
                   dist(msg.nextExitDistance),
                   _side(msg.mergeModifier) if float(msg.mergeDistance) < NONE_DISTANCE else TurnDirection.none,
                   dist(msg.mergeDistance))


class LaneTurnController:
  def __init__(self, desire_helper):
    self.DH = desire_helper
    self.turn_direction = TurnDirection.none
    self.params = Params()
    self.lane_turn_value = float(self.params.get("LaneTurnValue", return_default=True)) * CV.MPH_TO_MS
    self.param_read_counter = 0
    self.enabled = self.params.get_bool("LaneTurnDesire")
    self.route_confirmed = False  # snjvirtual C3XL: the current turn desire matches the route's turn
    self.hold_frames = 0
    self.turned_deg = 0.0  # heading change since the route-confirmed turn began (gyro), right positive
    self.done_direction = TurnDirection.none  # a finished turn: no turn desire that way until its blinker goes off

  def read_params(self):
    self.enabled = self.params.get_bool("LaneTurnDesire")
    value = float(self.params.get("LaneTurnValue", return_default=True)) * CV.MPH_TO_MS
    self.lane_turn_value = min(float(LANE_CHANGE_SPEED_MIN), value)

  def update_params(self) -> None:
    if self.param_read_counter % 50 == 0:
      self.read_params()
    self.param_read_counter += 1

  @staticmethod
  def _road_that_way(route: RouteTurn | None, direction: int, route_dir: int) -> bool:
    """The map has a road to turn into on that side nearby (or doesn't say: off the route)."""
    if route is None or direction == route_dir:
      return True
    branch = route.branch_left if direction == TurnDirection.turnLeft else route.branch_right
    return branch is None or -BRANCH_BEHIND <= branch <= BRANCH_AHEAD

  @staticmethod
  def _too_early(route: RouteTurn | None, direction: int, v_ego: float) -> bool:
    """The route's turn that way is ahead but not yet close enough to start steering into it."""
    if route is None or route.direction != direction or not route.distance <= ROUTE_TURN_WATCH:
      return False
    base, seconds = TURN_START[direction]
    return route.distance > min(ROUTE_TURN_AHEAD, base + seconds * max(v_ego, 0.0))

  def update_lane_turn(self, blindspot_left: bool, blindspot_right: bool, left_blinker: bool, right_blinker: bool, v_ego: float,
                       route: RouteTurn | None = None, bearing_rate: float | None = None,
                       assist_left: bool = False, assist_right: bool = False) -> None:
    near = route is not None and -ROUTE_TURN_PASSED <= route.distance <= ROUTE_TURN_AHEAD
    route_dir = route.direction if near else TurnDirection.none
    # snjvirtual C3XL: a signal that Turn Signal Assist asked for, for a junction or an exit that is still far, is not a turn yet
    left_blinker = left_blinker and not (assist_left and route_dir != TurnDirection.turnLeft)
    right_blinker = right_blinker and not (assist_right and route_dir != TurnDirection.turnRight)
    left_limit = max(self.lane_turn_value, LANE_CHANGE_SPEED_MIN) if route_dir == TurnDirection.turnLeft else self.lane_turn_value
    right_limit = max(self.lane_turn_value, LANE_CHANGE_SPEED_MIN) if route_dir == TurnDirection.turnRight else self.lane_turn_value
    if (self.done_direction == TurnDirection.turnLeft and not left_blinker) or \
       (self.done_direction == TurnDirection.turnRight and not right_blinker):
      self.done_direction = TurnDirection.none
    previous = self.turn_direction
    if left_blinker and not right_blinker and v_ego < left_limit and not blindspot_left and \
       self._road_that_way(route, TurnDirection.turnLeft, route_dir) and self.done_direction != TurnDirection.turnLeft and \
       not self._too_early(route, TurnDirection.turnLeft, v_ego):
      self.turn_direction = TurnDirection.turnLeft
    elif right_blinker and not left_blinker and v_ego < right_limit and not blindspot_right and \
         self._road_that_way(route, TurnDirection.turnRight, route_dir) and self.done_direction != TurnDirection.turnRight and \
         not self._too_early(route, TurnDirection.turnRight, v_ego):
      self.turn_direction = TurnDirection.turnRight
    elif (not left_blinker and not right_blinker and self.route_confirmed and previous == route_dir != TurnDirection.none
          and self.hold_frames < ROUTE_TURN_HOLD_FRAMES):
      self.hold_frames += 1  # the blinker dropped out mid-turn: the route says the turn isn't done
      self._track_turn(route, bearing_rate)
      return
    else:
      self.turn_direction = TurnDirection.none
    # still in the route's turn: up to 50 m past its point (a right angle is finished some way past the junction's centre)
    in_turn = route is not None and route.direction == self.turn_direction and -50.0 <= route.distance <= ROUTE_TURN_AHEAD
    self.route_confirmed = self.turn_direction != TurnDirection.none and (
      self.turn_direction == route_dir or (self.route_confirmed and in_turn))
    self.hold_frames = 0
    self._track_turn(route, bearing_rate)

  def _track_turn(self, route: RouteTurn | None, bearing_rate: float | None) -> None:
    """The heading change of a route-confirmed turn; once it reaches the route's angle the turn is done."""
    if not self.route_confirmed or route is None or bearing_rate is None:
      self.turned_deg = 0.0
      return
    self.turned_deg += math.degrees(bearing_rate) * DT_MDL
    target = max(TURN_DONE_MIN_DEG, abs(route.angle) - TURN_DONE_MARGIN_DEG)
    sign = 1.0 if self.turn_direction == TurnDirection.turnRight else -1.0
    if sign * self.turned_deg >= target:
      self.done_direction = self.turn_direction
      self.turn_direction = TurnDirection.none
      self.route_confirmed = False
      self.turned_deg = 0.0

  def get_turn_direction(self):
    if not self.enabled:
      return TurnDirection.none
    return self.turn_direction
