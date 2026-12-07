"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from dataclasses import dataclass

from openpilot.cereal import custom

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.sunnypilot.navd.route_slot import route_message

TurnDirection = custom.ModelDataV2SP.TurnDirection

LANE_CHANGE_SPEED_MIN = 20 * CV.MPH_TO_MS

# snjvirtual C3XL: the navigation route confirms a turn the driver signals. Never a turn without the blinker: the route only
# (1) lets a blinker that matches the route's next turn, this close to it, mean "turn" up to LANE_CHANGE_SPEED_MIN even when
# Lane Turn Value is set lower, and (2) keeps the turn desire through a blinker that drops out in the intersection (the stalk
# self-cancelling as the wheel turns back) while the route's turn point is not yet passed, for at most ROUTE_TURN_HOLD_FRAMES.
ROUTE_TURN_AHEAD = 60.0  # m before the turn point
ROUTE_TURN_PASSED = 15.0  # m after it
ROUTE_TURN_HOLD_FRAMES = 40  # 2 s at the model's 20 Hz
ROUTE_TURN_TYPES = ("turn", "end of road")
ROUTE_TURN_MODIFIERS = {"left": TurnDirection.turnLeft, "sharp left": TurnDirection.turnLeft,
                        "right": TurnDirection.turnRight, "sharp right": TurnDirection.turnRight}


@dataclass(frozen=True)
class RouteTurn:
  direction: int  # TurnDirection
  distance: float  # m to the turn point (negative once passed)


def route_turn(sm, v_ego: float, now: float | None = None) -> RouteTurn | None:
  """The route's next turn at an intersection (navRouteSP, on the route and fresh), or None."""
  import time
  now = time.monotonic() if now is None else now
  msg = route_message(sm, now)
  if msg is None or msg.maneuverType not in ROUTE_TURN_TYPES:
    return None
  direction = ROUTE_TURN_MODIFIERS.get(msg.maneuverModifier)
  if direction is None:
    return None
  age = max(0.0, now - sm.recv_time["navRouteSP"])
  return RouteTurn(direction, float(msg.maneuverDistance) - max(0.0, v_ego) * age)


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

  def read_params(self):
    self.enabled = self.params.get_bool("LaneTurnDesire")
    value = float(self.params.get("LaneTurnValue", return_default=True)) * CV.MPH_TO_MS
    self.lane_turn_value = min(float(LANE_CHANGE_SPEED_MIN), value)

  def update_params(self) -> None:
    if self.param_read_counter % 50 == 0:
      self.read_params()
    self.param_read_counter += 1

  def update_lane_turn(self, blindspot_left: bool, blindspot_right: bool, left_blinker: bool, right_blinker: bool, v_ego: float,
                       route: RouteTurn | None = None) -> None:
    near = route is not None and -ROUTE_TURN_PASSED <= route.distance <= ROUTE_TURN_AHEAD
    route_dir = route.direction if near else TurnDirection.none
    left_limit = max(self.lane_turn_value, LANE_CHANGE_SPEED_MIN) if route_dir == TurnDirection.turnLeft else self.lane_turn_value
    right_limit = max(self.lane_turn_value, LANE_CHANGE_SPEED_MIN) if route_dir == TurnDirection.turnRight else self.lane_turn_value
    previous = self.turn_direction
    if left_blinker and not right_blinker and v_ego < left_limit and not blindspot_left:
      self.turn_direction = TurnDirection.turnLeft
    elif right_blinker and not left_blinker and v_ego < right_limit and not blindspot_right:
      self.turn_direction = TurnDirection.turnRight
    elif (not left_blinker and not right_blinker and self.route_confirmed and previous == route_dir != TurnDirection.none
          and self.hold_frames < ROUTE_TURN_HOLD_FRAMES):
      self.hold_frames += 1  # the blinker dropped out mid-turn: the route says the turn isn't done
      return
    else:
      self.turn_direction = TurnDirection.none
    self.route_confirmed = self.turn_direction != TurnDirection.none and self.turn_direction == route_dir
    self.hold_frames = 0

  def get_turn_direction(self):
    if not self.enabled:
      return TurnDirection.none
    return self.turn_direction
