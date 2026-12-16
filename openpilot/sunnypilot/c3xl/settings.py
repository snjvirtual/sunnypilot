"""
snjvirtual C3XL: settings Mr-One keeps as params (RoadCameraViewMode, BeepEnabled) and ours (NavFullScreenMap, NavMapSource), stored as small files instead:
upstream's prebuilt params library only accepts the keys it was compiled with.
"""
import functools
import os
import time
from pathlib import Path

EXTRA = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))

ROAD_CAMERA_VIEW_AUTO = 0
ROAD_CAMERA_VIEW_WIDE = 1
ROAD_CAMERA_VIEW_STANDARD = 2


def road_camera_view_mode() -> int:
  try:
    v = int((EXTRA / "RoadCameraViewMode").read_text().strip())
  except (OSError, ValueError):
    return ROAD_CAMERA_VIEW_AUTO
  return v if v in (0, 1, 2) else ROAD_CAMERA_VIEW_AUTO


def set_road_camera_view_mode(mode: int) -> None:
  if mode not in (0, 1, 2):
    return
  EXTRA.mkdir(parents=True, exist_ok=True)
  (EXTRA / "RoadCameraViewMode").write_text(str(mode))


def beep_enabled() -> bool:
  return not (EXTRA / "BeepDisabled").exists()


def set_beep_enabled(on: bool) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  if on:
    (EXTRA / "BeepDisabled").unlink(missing_ok=True)
  else:
    (EXTRA / "BeepDisabled").touch()


def nav_fullscreen_enabled() -> bool:
  """Settings > Display > Full-Screen Navigation Map. Off unless switched on."""
  return (EXTRA / "NavFullScreenMap").exists()


def set_nav_fullscreen_enabled(on: bool) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  if on:
    (EXTRA / "NavFullScreenMap").touch()
  else:
    (EXTRA / "NavFullScreenMap").unlink(missing_ok=True)


NAV_MAP_SOURCES = ("mapbox", "osm")


def nav_map_source() -> str:
  """Settings > Display > Map Source: "mapbox" (default: needs the user's Mapbox token) or "osm" (OpenStreetMap, no token)."""
  try:
    value = (EXTRA / "NavMapSource").read_text().strip().lower()
  except OSError:
    return NAV_MAP_SOURCES[0]
  return value if value in NAV_MAP_SOURCES else NAV_MAP_SOURCES[0]


def set_nav_map_source(name: str) -> None:
  if name not in NAV_MAP_SOURCES:
    return
  EXTRA.mkdir(parents=True, exist_ok=True)
  (EXTRA / "NavMapSource").write_text(name)


# Curve speed (Settings > Steering): how fast the car may take curves and exit ramps. Plain-number files, read by plannerd and navd.
CURVE_LAT_ACCEL_CHOICES = (2.0, 2.4, 2.8, 3.2, 3.6)  # m/s^2 sideways; 2.0 was the fixed value before, upstream's own curve limit is 2.8
CURVE_LAT_ACCEL_DEFAULT = 2.8
CURVE_SLOW_IN_CHOICES = (0.0, 1.0, 2.0, 3.0, 4.0)  # s: how far below the curve speed the planner aims while it slows for a curve
CURVE_SLOW_IN_DEFAULT = 2.0  # was 4.0
CURVE_RAMP_FACTOR_CHOICES = (0.8, 0.9, 1.0)  # route exit/entry ramps: their share of the curve limit
CURVE_RAMP_FACTOR_DEFAULT = 0.9  # was 0.8


def _read_number(name: str, default: float, choices: tuple[float, ...]) -> float:
  """A number from a file, kept inside the range of the choices; the default when the file is missing or not a number."""
  try:
    value = float((EXTRA / name).read_text().strip())
  except (OSError, ValueError):
    return default
  if value != value:  # nan
    return default
  return min(max(value, min(choices)), max(choices))


def _write_number(name: str, value: float, choices: tuple[float, ...]) -> None:
  if not min(choices) <= value <= max(choices):
    return
  EXTRA.mkdir(parents=True, exist_ok=True)
  tmp = EXTRA / (name + ".tmp")
  tmp.write_text(repr(float(value)))
  os.replace(tmp, EXTRA / name)


def curve_lat_accel_cap() -> float:
  return _read_number("CurveLatAccelCap", CURVE_LAT_ACCEL_DEFAULT, CURVE_LAT_ACCEL_CHOICES)


def set_curve_lat_accel_cap(value: float) -> None:
  _write_number("CurveLatAccelCap", value, CURVE_LAT_ACCEL_CHOICES)


def curve_slow_in_s() -> float:
  return _read_number("CurveSlowInTime", CURVE_SLOW_IN_DEFAULT, CURVE_SLOW_IN_CHOICES)


def set_curve_slow_in_s(value: float) -> None:
  _write_number("CurveSlowInTime", value, CURVE_SLOW_IN_CHOICES)


def curve_ramp_factor() -> float:
  return _read_number("CurveRampFactor", CURVE_RAMP_FACTOR_DEFAULT, CURVE_RAMP_FACTOR_CHOICES)


def set_curve_ramp_factor(value: float) -> None:
  _write_number("CurveRampFactor", value, CURVE_RAMP_FACTOR_CHOICES)


# Map curve speed offset (Settings > Steering): added to the curve and ramp speeds the map cruise control gets from mapd (OpenStreetMap
# roads) and from the Mapbox route, so the car slows less for them. A plain-number file read by plannerd.
MAP_CURVE_OFFSET_CHOICES = (0.0, 5.0, 10.0, 15.0, 20.0)  # km/h
MAP_CURVE_OFFSET_DEFAULT = 0.0  # off: the map speeds as they were
MAP_CURVE_OFFSET_MAX_SHARE = 0.25  # but never more than this share of the curve's own speed: a 30 km/h turn gets at most 7.5, not 20


def map_curve_offset_kph() -> float:
  return _read_number("MapCurveOffset", MAP_CURVE_OFFSET_DEFAULT, MAP_CURVE_OFFSET_CHOICES)


def set_map_curve_offset_kph(value: float) -> None:
  _write_number("MapCurveOffset", value, MAP_CURVE_OFFSET_CHOICES)


def offset_curve_speed(speed: float, offset_kph: float) -> float:
  """A map curve speed (m/s) raised by the offset (km/h), at most by MAP_CURVE_OFFSET_MAX_SHARE of itself. Speeds of 0 or less stay."""
  if speed <= 0.0 or offset_kph <= 0.0:
    return speed
  return speed + min(offset_kph / 3.6, MAP_CURVE_OFFSET_MAX_SHARE * speed)


# Relaxed personality accel boost (Settings > Steering): 0 off (Mr-One's Relaxed: none), 1 the Standard boost, 2 the Aggressive boost.
RELAXED_ACCEL_LEVEL_CHOICES = (0.0, 1.0, 2.0)
RELAXED_ACCEL_LEVEL_DEFAULT = 0.0


def relaxed_accel_level() -> float:
  return _read_number("RelaxedAccelLevel", RELAXED_ACCEL_LEVEL_DEFAULT, RELAXED_ACCEL_LEVEL_CHOICES)


def set_relaxed_accel_level(value: float) -> None:
  _write_number("RelaxedAccelLevel", value, RELAXED_ACCEL_LEVEL_CHOICES)


def brake_pause_long_enabled() -> bool:
  """Settings > Steering > Pause Long on Brake, Resume on Release. On unless switched off (a file marks it off)."""
  return not (EXTRA / "BrakePauseLongOff").exists()


def set_brake_pause_long_enabled(on: bool) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  if on:
    (EXTRA / "BrakePauseLongOff").unlink(missing_ok=True)
  else:
    (EXTRA / "BrakePauseLongOff").touch()


def turn_signal_control_enabled() -> bool:
  """Settings > Steering > Turn Signals from openpilot. Off unless switched on (a file marks it on)."""
  return (EXTRA / "TurnSignalControlOn").exists()


def set_turn_signal_control_enabled(on: bool) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  if on:
    (EXTRA / "TurnSignalControlOn").touch()
  else:
    (EXTRA / "TurnSignalControlOn").unlink(missing_ok=True)


TURN_SIGNAL_TEST_S = 4.0  # a test request counts for this long after the button press


@functools.cache
def _boot_id() -> str:
  """This boot's id: a stamp from an earlier boot never counts (the monotonic clock starts again at every boot, so a stamp of
  51 s replayed the 4 s test at 51-55 s of uptime of every later boot)."""
  try:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
  except OSError:
    return "unknown"


def turn_signal_test() -> str | None:
  """'left' or 'right' while a Turn Signal Test request is fresh (same boot, within TURN_SIGNAL_TEST_S); None otherwise
  (including 'off' and any request left over from an earlier boot)."""
  try:
    side, stamp, boot = (EXTRA / "TurnSignalTest").read_text().split()
    if side in ("left", "right") and boot == _boot_id() and 0.0 <= time.monotonic() - float(stamp) <= TURN_SIGNAL_TEST_S:
      return side
  except (OSError, ValueError):
    pass
  return None


def set_turn_signal_test(side: str) -> None:
  """'left', 'right' or 'off' (a request to stop the test)."""
  if side not in ("left", "right", "off"):
    return
  EXTRA.mkdir(parents=True, exist_ok=True)
  tmp = EXTRA / "TurnSignalTest.tmp"
  tmp.write_text(f"{side} {time.monotonic():.3f} {_boot_id()}")
  os.replace(tmp, EXTRA / "TurnSignalTest")


def turn_signal_assist_enabled() -> bool:
  """Settings > Steering > Turn Signal Assist (the route's exits and junctions). Off unless switched on (a file marks it on)."""
  return (EXTRA / "TurnSignalAssistOn").exists()


def set_turn_signal_assist_enabled(on: bool) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  if on:
    (EXTRA / "TurnSignalAssistOn").touch()
  else:
    (EXTRA / "TurnSignalAssistOn").unlink(missing_ok=True)


def nnlc_speed_blend_enabled() -> bool:
  """Settings > Steering > Blend NNLC with Torque by Speed. On unless switched off (a file marks it off)."""
  return not (EXTRA / "NnlcSpeedBlendOff").exists()


def set_nnlc_speed_blend_enabled(on: bool) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  if on:
    (EXTRA / "NnlcSpeedBlendOff").unlink(missing_ok=True)
  else:
    (EXTRA / "NnlcSpeedBlendOff").touch()


def choice_index(choices: tuple[float, ...], value: float) -> int:
  """The button of the choice nearest to a value (the menu's selected button)."""
  return min(range(len(choices)), key=lambda i: abs(choices[i] - value))


def camera_stream_target(mode: int, current, v_ego: float, op_long: bool, available: list, wide, narrow,
                         wide_max_speed: float, narrow_min_speed: float):
  """Mr-One's road-camera view choice: Wide / Standard fixed, Auto = upstream's speed-based switch."""
  if mode == ROAD_CAMERA_VIEW_WIDE and wide in available:
    return wide
  if mode == ROAD_CAMERA_VIEW_STANDARD:
    return narrow
  if op_long and wide in available:
    if v_ego < wide_max_speed:
      return wide
    if v_ego > narrow_min_speed:
      return narrow
    return current
  return narrow
