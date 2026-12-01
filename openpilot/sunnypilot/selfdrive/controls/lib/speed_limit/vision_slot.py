"""
snjvirtual/sp: the comma camera's speed limit (speedVisionSP, from cristianku/openpilot's speedvisiond) as the fallback
of the car's own speed limit, so the resolver's "car" source works with the camera when the car reports none.
No openpilot imports here, so it can be unit-tested anywhere.
"""

import os
from pathlib import Path

VISION_SERVICE = "speedVisionSP"
# Opt-in for Speed Limit Assist (Settings > Cruise > Speed Limit > "Use Camera Limits for Assist"). Without it the camera's
# limit is used for Information/Warning only: in Assist mode it is ignored. A file, because this prebuilt build can't add
# param keys.
ASSIST_OPT_IN_FILE = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "VisionSpeedLimitAssist"
SPEED_LIMIT_MODE_ASSIST = 3
KPH = 1 / 3.6

# Plausibility filter (the Swiss-trained model misreads Taiwan signs: 90 as 20/30/50/60, 110 as 100/120, the freeway LED
# signs' 90 as 80/60/20). A rejected reading gives 0 (no camera limit), never a lower one, so it can't slow the car.
# Limits a country actually signs (km/h); a reading outside its set is a misread.
COUNTRY_LIMITS_KPH = {"TW": frozenset({20, 30, 40, 50, 60, 70, 80, 90, 100, 110})}
# Above DROP_GUARD_FROM_KPH, a camera limit more than MAX_DROP_KPH under the current speed is ignored until the car has
# slowed (a real 90 -> 30 is driven down to by the driver; a misread 90 read as 20 at 90 km/h is not).
DROP_GUARD_FROM_KPH = 50.
MAX_DROP_KPH = 40.


def vision_assist_opt_in(path: Path = ASSIST_OPT_IN_FILE) -> bool:
  return path.is_file()


def set_vision_assist_opt_in(enabled: bool, path: Path = ASSIST_OPT_IN_FILE) -> None:
  if enabled:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
  else:
    path.unlink(missing_ok=True)


def vision_allowed(speed_limit_mode: int, opt_in: bool) -> bool:
  """The camera's limit may be used in Off/Information/Warning, and in Assist only with the opt-in."""
  return int(speed_limit_mode) != SPEED_LIMIT_MODE_ASSIST or opt_in


def plausible_vision_limit(limit: float, v_ego: float | None, country: str = "") -> bool:
  """limit, v_ego in m/s; country the ISO code of the reading ("" unknown)."""
  if limit <= 0.:
    return False
  kph = limit / KPH
  allowed = COUNTRY_LIMITS_KPH.get(country)
  if allowed is not None and int(round(kph)) not in allowed:
    return False
  if v_ego is not None:
    v_kph = v_ego / KPH
    if v_kph > DROP_GUARD_FROM_KPH and kph < v_kph - MAX_DROP_KPH:
      return False
  return True


def car_or_vision_speed_limit(sm: object, allow_vision: bool = True, v_ego: float | None = None) -> float:
  """snjvirtual/sp: the car's speed limit (m/s) when it reports one, else the limit the speed-limits networks read on the
  comma road camera (speedVisionSP, cristianku/openpilot), so every policy that uses the car source works with the camera.

  The vision value is used only while speedvisiond is publishing (seen, alive, valid): a stopped daemon leaves 0, not a
  stale limit. speedVisionSP.speedLimit is 0 whenever the networks are not sure. Readings that fail
  plausible_vision_limit (v_ego: the car's speed, m/s) give 0."""
  car = sm['carStateSP'].speedLimit
  if car > 0.:
    return car
  service = VISION_SERVICE
  if allow_vision and service in sm.data and sm.seen[service] and sm.alive[service] and sm.valid[service]:
    vision = sm[service]
    limit = float(vision.speedLimit)
    country = getattr(vision, "rawSignCountry", "") or ""
    return limit if plausible_vision_limit(limit, v_ego, country) else 0.
  return 0.
