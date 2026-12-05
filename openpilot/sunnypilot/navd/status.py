"""
snjvirtual/sunnypilot: what navd is doing, for the screen and the destination page: a small JSON file in
/data/params_extra (no param keys can be added to this prebuilt build). Never holds the token.
"""
import json
import os
import time

from openpilot.sunnypilot.navd.mapbox import EXTRA_PARAMS_DIR

STATUS_FILE = EXTRA_PARAMS_DIR / "NavStatus.json"
STALE_S = 15.0  # navd writes at least this often while it runs; older means navd isn't running

MESSAGES = {
  "idle": "No destination",
  "no_gps": "Waiting for a GPS fix",
  "no_token": "No Mapbox token: save one on the destination page",
  "requesting": "Asking Mapbox for the route",
  "routing": "Route ready",
  "no_route": "Mapbox found no route",
  "error": "Mapbox request failed",
  "tile_error": "Map tiles could not be fetched",
  "disk_low": "Map tiles paused",
  "limit": "Mapbox monthly limit reached",
}


def write_status(state: str, detail: str = "", path=STATUS_FILE) -> None:
  try:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "detail": detail[:200], "time": time.time()}), encoding="utf-8")  # noqa: TID251  (read by other processes: wall clock)
    os.replace(tmp, path)
  except OSError:
    pass


def read_status(path=STATUS_FILE, now: float | None = None) -> tuple[str, str]:
  """(state, text for people). state 'not_running' when navd hasn't written lately."""
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
    if (now or time.time()) - float(data.get("time", 0)) > STALE_S:  # noqa: TID251
      return "not_running", "Navigation service not running"
    state = str(data.get("state", ""))
    text = MESSAGES.get(state, state)
    detail = str(data.get("detail", ""))
    return state, f"{text}: {detail}" if detail else text
  except (OSError, ValueError, TypeError):
    return "not_running", "Navigation service not running"
