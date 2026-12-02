"""
snjvirtual/sp: settings of radar anticipation and traffic lights, one JSON file in /data/params_extra because this
prebuilt build's libparams can't take new param keys (as beep_settings.py and speedcam/settings.py). Stdlib only: the
UI, plannerd, radard, card and the camera daemons read it.

Every feature is off by default, and a feature that is on starts in shadow mode: it computes and logs what it would do
and changes nothing on the car.
"""
import json
import os
import time
from pathlib import Path

EXTRA_PARAMS_DIR = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
SETTINGS_FILE = EXTRA_PARAMS_DIR / "Anticipation.json"

MODE_SHADOW, MODE_CAPS, MODE_BRAKING = 0, 1, 2
MODES = (MODE_SHADOW, MODE_CAPS, MODE_BRAKING)

# name -> (default, description). Booleans are bool, modes are int in MODES.
FIELDS: dict[str, tuple[bool | int, str]] = {
  # radar (sunnypilot/anticipation/providers/radar.py, radard, the Hyundai CAN FD radar-track reader)
  "radar_tracks": (False, "Read the 32 radar tracks of Hyundai/Kia CAN FD radars (0x210-0x21F) instead of the camera's "
                          "single cruise-control lead. Applied when the car starts."),
  "radar_lead_guards": (False, "Lead guards in radard: cap the camera lead's distance/speed uncertainty for radar "
                               "matching, and don't match a standing radar track to a moving camera lead at speed."),
  "radar_anticipation": (False, "Radar anticipation: caution for the car ahead of the lead braking and vehicles moving "
                                "into our lane, early gentle slowing for a standing vehicle."),
  "radar_mode": (MODE_SHADOW, "0 shadow (log only), 1 acceleration caps, 2 caps + gentle braking (at most 1.0 m/s^2)."),
  "radar_cutin_exception": (False, "Safety exception: a close incoming vehicle (time gap under 0.8 s, slower than us) "
                                   "becomes the lead at once."),
  "stop_gap_extra": (0, "Extra gap to a stopped lead, in metres on top of openpilot's 6 m. Fades out by 36 km/h, so "
                        "the following distance on the road stays as it is."),
  "radar_go": (False, "Faster pull-away: when the radar sees the stopped lead clearly pulling away, start at once "
                      "instead of waiting for the full standing gap and the driving model's slower ramp."),
  # traffic lights (sunnypilot/traffic_lights, sunnypilot/anticipation/providers/traffic_light.py)
  "tlight": (False, "Traffic lights: read the lights on the narrow road camera."),
  "tlight_mode": (MODE_SHADOW, "0 shadow (log only), 1 acceleration caps, 2 caps + gentle braking (at most 1.0 m/s^2)."),
  "tlight_priority": (True, "Under GPU load, turn off the speed-sign networks before the traffic-light network."),
}

_cache: dict = {"t": -1e9, "mtime": None, "values": None}
RELOAD_SECONDS = 1.0


def defaults() -> dict:
  return {k: v[0] for k, v in FIELDS.items()}


# allowed values of the integer fields (the others are modes)
CHOICES: dict[str, tuple[int, ...]] = {"stop_gap_extra": (0, 1, 2, 3)}


def _clean(name: str, value):
  default = FIELDS[name][0]
  if isinstance(default, bool):
    return bool(value)
  try:
    value = int(value)
  except (TypeError, ValueError):
    return default
  return value if value in CHOICES.get(name, MODES) else default


def load(path: Path = SETTINGS_FILE) -> dict:
  values = defaults()
  try:
    stored = json.loads(path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return values
  if isinstance(stored, dict):
    values.update({k: _clean(k, v) for k, v in stored.items() if k in FIELDS})
  return values


def cached(path: Path = SETTINGS_FILE, now: float | None = None) -> dict:
  """load(), read again at most once a second and only when the file changed: cheap enough for a 20 Hz loop."""
  now = time.monotonic() if now is None else now
  if _cache["values"] is None or now - _cache["t"] >= RELOAD_SECONDS:
    _cache["t"] = now
    try:
      mtime = path.stat().st_mtime_ns
    except OSError:
      mtime = None
    if mtime != _cache["mtime"] or _cache["values"] is None:
      _cache["mtime"] = mtime
      _cache["values"] = load(path)
  return _cache["values"]


def save(values: dict, path: Path = SETTINGS_FILE) -> None:
  clean = {k: _clean(k, values.get(k, d)) for k, d in defaults().items()}
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(".tmp")
  tmp.write_text(json.dumps(clean, indent=1), encoding="utf-8")
  os.replace(tmp, path)


def put(name: str, value, path: Path = SETTINGS_FILE) -> dict:
  values = load(path)
  if name in FIELDS:
    values[name] = _clean(name, value)
    save(values, path)
  return values
