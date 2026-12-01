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


def car_or_vision_speed_limit(sm: object, allow_vision: bool = True) -> float:
  """snjvirtual/sp: the car's speed limit (m/s) when it reports one, else the limit the speed-limits networks read on the
  comma road camera (speedVisionSP, cristianku/openpilot), so every policy that uses the car source works with the camera.

  The vision value is used only while speedvisiond is publishing (seen, alive, valid): a stopped daemon leaves 0, not a
  stale limit. speedVisionSP.speedLimit is 0 whenever the networks are not sure."""
  car = sm['carStateSP'].speedLimit
  if car > 0.:
    return car
  service = VISION_SERVICE
  if allow_vision and service in sm.data and sm.seen[service] and sm.alive[service] and sm.valid[service]:
    return max(0., float(sm[service].speedLimit))
  return 0.
