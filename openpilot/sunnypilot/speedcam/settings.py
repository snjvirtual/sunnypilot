"""snjvirtual/sp: speed-camera warning settings, as files in /data/params_extra (no new param keys in this prebuilt build)."""
import os
from pathlib import Path

EXTRA_PARAMS_DIR = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
OFF_FILE = EXTRA_PARAMS_DIR / "SpeedCameraWarningsOff"   # present = warnings off (default on)
MARGIN_FILE = EXTRA_PARAMS_DIR / "SpeedCameraMarginKmh"  # integer km/h over the limit before warning (default 9)
UPDATE_NOW_FILE = EXTRA_PARAMS_DIR / "SpeedCameraUpdateNow"
DEFAULT_MARGIN_KMH = 9


def enabled() -> bool:
  return not OFF_FILE.exists()


def set_enabled(on: bool) -> None:
  if on:
    OFF_FILE.unlink(missing_ok=True)
  else:
    OFF_FILE.parent.mkdir(parents=True, exist_ok=True)
    OFF_FILE.touch()


def margin_kmh() -> int:
  try:
    return max(0, min(30, int(MARGIN_FILE.read_text().strip())))
  except (OSError, ValueError):
    return DEFAULT_MARGIN_KMH


def set_margin_kmh(value: int) -> None:
  MARGIN_FILE.parent.mkdir(parents=True, exist_ok=True)
  MARGIN_FILE.write_text(str(max(0, min(30, int(value)))))


def request_update() -> None:
  UPDATE_NOW_FILE.parent.mkdir(parents=True, exist_ok=True)
  UPDATE_NOW_FILE.touch()
