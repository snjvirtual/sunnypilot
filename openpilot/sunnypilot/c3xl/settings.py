"""
snjvirtual C3XL: settings Mr-One keeps as params (RoadCameraViewMode, BeepEnabled) and ours (NavFullScreenMap, NavMapSource), stored as small files instead:
upstream's prebuilt params library only accepts the keys it was compiled with.
"""
import os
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
