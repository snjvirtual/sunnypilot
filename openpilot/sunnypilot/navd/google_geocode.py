"""
snjvirtual/sp: the user's own Google Maps Platform API key, for looking up the place or address of a shared Google Maps link that
carries it as text and no exact coordinates (see local_server.resolve_short_link).

The key is saved on the device in /data/params_extra/GoogleMapsKey (0600, outside the install: it survives updates), like the Mapbox
token. It is never printed, logged or sent to the settings page: the page shows only its last four characters, and no error text is
passed on (a network error's text can hold the request URL, and the key is in it). One lookup is one Geocoding request on the
user's own Google quota; a day's lookups are capped here, so a loop in a shortcut can't use the quota up.
"""
import os
import re
import time
from collections import deque
from pathlib import Path

from openpilot.sunnypilot.navd import mapbox

GOOGLE_KEY_NAME = "GoogleMapsKey"
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
KEY_PATTERN = re.compile(r"AIza[0-9A-Za-z_-]{35}")  # "AIza" and 35 more characters
BIAS_DEG = 0.2  # a soft preference for results within this many degrees (about 20 km) of the map's own view
MAX_LOOKUPS_PER_DAY = 100
DAY_S = 86400.0
CHECK_TEXT = "Taipei 101"

_sent: deque[float] = deque()


def key_file() -> Path:
  return mapbox.EXTRA_PARAMS_DIR / GOOGLE_KEY_NAME


def valid_google_key(key) -> bool:
  return isinstance(key, str) and KEY_PATTERN.fullmatch(key) is not None


def get_google_key() -> str | None:
  try:
    key = key_file().read_text(encoding="utf-8").strip()
  except OSError:
    return None
  return key if valid_google_key(key) else None  # a damaged file is no key


def put_google_key(key: str) -> None:
  """Save to the file (created 0600 from the start, never readable by others) and read it back; raises OSError if it didn't stay."""
  path = key_file()
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(".tmp")
  fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
  with os.fdopen(fd, "w", encoding="utf-8") as f:
    f.write(key)
  os.chmod(tmp, 0o600)
  os.replace(tmp, path)
  os.sync()
  if path.read_text(encoding="utf-8").strip() != key:
    raise OSError("Google key didn't persist")


def remove_google_key() -> None:
  key_file().unlink(missing_ok=True)


def key_hint(key: str | None) -> str:
  return f"…{key[-4:]}" if key else "none"


def _budget_left(clock=time.monotonic) -> bool:
  now = clock()
  while _sent and now - _sent[0] > DAY_S:
    _sent.popleft()
  return len(_sent) < MAX_LOOKUPS_PER_DAY


def lookup(text: str, key: str, near: tuple[float, float] | None = None, get=None, timeout: float = 8.0, clock=time.monotonic):
  """((lat, lon) or None, Google's status: "OK", "ZERO_RESULTS", "REQUEST_DENIED", "OVER_QUERY_LIMIT", ..., or "NETWORK",
  "BAD_RESPONSE", "LIMIT" (the day's cap here)). `near` (lat, lon) is a soft preference."""
  if not _budget_left(clock):
    return None, "LIMIT"
  _sent.append(clock())
  if get is None:
    import requests
    get = requests.get
  params = {"address": text, "key": key}
  if near is not None:
    params["bounds"] = f"{near[0] - BIAS_DEG:.6f},{near[1] - BIAS_DEG:.6f}|{near[0] + BIAS_DEG:.6f},{near[1] + BIAS_DEG:.6f}"
  try:
    data = get(GEOCODE_URL, params=params, timeout=timeout).json()
    status = str(data.get("status", "BAD_RESPONSE"))
  except Exception:  # no internet, a bad answer: nothing of the error is kept (it could hold the key)
    return None, "NETWORK"
  if status != "OK":
    return None, status
  for result in data.get("results") or []:
    location = ((result or {}).get("geometry") or {}).get("location") or {}
    lat, lon = location.get("lat"), location.get("lng")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and -90 <= lat <= 90 and -180 <= lon <= 180:
      return (float(lat), float(lon)), "OK"
  return None, "ZERO_RESULTS"


def google_geocode(text: str, key: str, near=None, get=None, timeout: float = 8.0):
  """(lat, lon) of the first Google result for the text, or None (no result, refused, no internet, or the day's cap)."""
  return lookup(text, key, near, get, timeout)[0]


def check_google_key(key: str, get=None, timeout: float = 8.0) -> tuple[bool | None, str]:
  """(True: Google accepts it, False: Google refuses it, None: can't tell, message). One test lookup. No message holds the key."""
  _, status = lookup(CHECK_TEXT, key, get=get, timeout=timeout)
  if status in ("OK", "ZERO_RESULTS"):
    return True, "Google accepts the key"
  if status in ("REQUEST_DENIED", "INVALID_REQUEST"):
    hint = "turn on the Geocoding API for it in Google Cloud, check billing, and that no restriction on the key blocks this device"
    return False, f"Google refuses the key ({status}): {hint}"
  if status in ("OVER_QUERY_LIMIT", "OVER_DAILY_LIMIT"):
    return None, "Google says the quota is used up (" + status + ")"
  if status == "LIMIT":
    return None, "Too many lookups today from this device"
  if status == "NETWORK":
    return None, "Google not reachable from the device (no internet on this network?)"
  return None, f"Google answered {status}"
