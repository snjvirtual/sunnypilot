"""
snjvirtual/sp: what radar anticipation and traffic lights may ask of the longitudinal planner, and how several asks
combine. No openpilot imports, so it can be unit-tested anywhere.

Two kinds of limit, never a direct braking command:
  * an acceleration cap (a_max): the car stops speeding up. Caution uses 0.
  * a speed cap for a stop point d metres ahead: v = sqrt(2 * b * (d - margin)). Followed down to the stop point it
    needs a deceleration of exactly b, so with b <= COMFORT_DECEL the braking it asks for is bounded by construction.
    When the stop point is already too near for that (we would need more than COMFORT_DECEL), no speed cap is given:
    the stock planner and the driver handle it, the source can still cap acceleration.
"""
import math
from dataclasses import dataclass

COMFORT_DECEL = 1.0   # m/s^2, the most any stop-point speed cap may ask for
STOP_MARGIN = 6.0     # m, stop this far before the stop point (openpilot's STOP_DISTANCE)
NO_CAP = math.inf


@dataclass(frozen=True)
class Limit:
  source: str = ""
  v_cap: float = NO_CAP   # m/s
  a_max: float = NO_CAP   # m/s^2
  reason: str = ""

  @property
  def any(self) -> bool:
    return math.isfinite(self.v_cap) or math.isfinite(self.a_max)


NONE = Limit()


def required_decel(v_ego: float, distance: float, margin: float = STOP_MARGIN) -> float:
  """Constant deceleration that stops from v_ego at distance - margin (inf when already there)."""
  room = distance - margin
  if room <= 0:
    return math.inf
  return max(v_ego, 0.0) ** 2 / (2 * room)


def stop_speed_cap(v_ego: float, distance: float, decel: float = COMFORT_DECEL, margin: float = STOP_MARGIN) -> float:
  """Speed cap to stop at distance - margin with at most `decel`, NO_CAP when that is no longer possible."""
  decel = min(decel, COMFORT_DECEL)
  if decel <= 0 or not math.isfinite(distance) or required_decel(v_ego, distance, margin) > decel:
    return NO_CAP
  return math.sqrt(2 * decel * max(distance - margin, 0.0))


def combine(limits) -> Limit:
  """The lowest speed cap and the lowest acceleration cap; the source named is the one of the lowest speed cap, else of
  the lowest acceleration cap."""
  limits = [lim for lim in limits if lim.any]
  if not limits:
    return NONE
  v = min(limits, key=lambda lim: lim.v_cap)
  a = min(limits, key=lambda lim: lim.a_max)
  winner = v if math.isfinite(v.v_cap) else a
  return Limit(winner.source, v.v_cap, a.a_max, winner.reason)
