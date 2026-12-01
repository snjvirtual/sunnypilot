"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The user's own Mapbox public token, sent from the phone app with setMapboxToken and kept in the MapboxToken param.
With it navd asks Mapbox for the route directly, instead of comma's /v1/nav proxy. No numpy here: athenad imports this.
"""
import re

MAPBOX_TOKEN_PARAM = "MapboxToken"

# snjvirtual/sp: MapboxToken isn't in this prebuilt build's libparams (UnknownKeyName), so the token lives in a plain file
# when the key is unknown. Same semantics as the param: missing file = no token.
import os  # noqa: E402
from pathlib import Path  # noqa: E402
EXTRA_PARAMS_DIR = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))


def _token_file() -> Path:
  return EXTRA_PARAMS_DIR / MAPBOX_TOKEN_PARAM


def get_mapbox_token(params=None) -> str | None:
  """The saved token: the file first (one-time save, survives updates: /data/params_extra is outside /data/openpilot),
  else the MapboxToken param on builds that register it."""
  try:
    token = _token_file().read_text(encoding="utf-8").strip()
    if token:
      return token
  except OSError:
    pass
  from openpilot.common.params import Params, UnknownKeyName
  try:
    return (params or Params()).get(MAPBOX_TOKEN_PARAM)
  except UnknownKeyName:
    return None


def put_mapbox_token(token: str, params=None) -> None:
  """Save once to the file and read it back; raises OSError when it couldn't be stored."""
  path = _token_file()
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(".tmp")
  tmp.write_text(token, encoding="utf-8")
  os.chmod(tmp, 0o600)
  os.replace(tmp, path)
  os.sync()
  if path.read_text(encoding="utf-8").strip() != token:
    raise OSError("Mapbox token didn't persist")


def remove_mapbox_token(params=None) -> None:
  _token_file().unlink(missing_ok=True)
  from openpilot.common.params import Params, UnknownKeyName
  try:
    (params or Params()).remove(MAPBOX_TOKEN_PARAM)
  except UnknownKeyName:
    pass

MAPBOX_HOST = "https://api.mapbox.com"

# "pk." then the two base64url parts of a public token; secret (sk.) and temporary (tk.) tokens are refused
PUBLIC_TOKEN_PATTERN = re.compile(r"pk\.[A-Za-z0-9_=-]+\.[A-Za-z0-9_=-]+")
MAX_TOKEN_LENGTH = 512


def valid_mapbox_token(token) -> bool:
  if not isinstance(token, str):
    return False
  if len(token) > MAX_TOKEN_LENGTH:
    return False
  return PUBLIC_TOKEN_PATTERN.fullmatch(token) is not None
