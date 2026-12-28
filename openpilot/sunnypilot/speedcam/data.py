# ruff: noqa: ISC002, TID251  (stored timestamps and file dates are wall-clock times)
"""
snjvirtual/sp: Taiwan fixed speed-camera locations (data.gov.tw dataset 7320, National Police Agency, "測速執法設置點",
Open Government Data License 1.0). Download, parse, validate, store and index. Stdlib only (also used by the PC replay
tool).
"""
import csv
import hashlib
import io
import json
import math
import os
import re
import time
from pathlib import Path

SOURCE_URL = ("https://opdadm.moi.gov.tw/api/v1/no-auth/resource/api/dataset/EA5E6FCD-B82D-43B7-A5CF-E9893253187E/"
              "resource/7A4A616A-476C-48F7-8DEA-1265A7019139/download")
SOURCE_NAME = "data.gov.tw 7320"
EXTRA_PARAMS_DIR = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
DATA_FILE = EXTRA_PARAMS_DIR / "speed_cameras_tw.json"
MAX_AGE_S = 30 * 24 * 3600
MIN_RECORDS = 500
MAX_SHRINK = 0.30
TW_BOX = (118.0, 21.5, 123.0, 26.5)  # lon_min, lat_min, lon_max, lat_max
GRID = 0.01  # degrees (~1.1 km)

ANY_DIRECTION = (0.0, 90.0, 180.0, 270.0)  # with the ±45° match this covers every heading
_ANGLE = {"北": 0.0, "東北": 45.0, "東": 90.0, "東南": 135.0, "南": 180.0, "西南": 225.0, "西": 270.0, "西北": 315.0}
_DIR = "(東北|東南|西北|西南|東|西|南|北)"
_FROM_TO = re.compile(f"^{_DIR}(?:向|往){_DIR}")      # 北向南, 西南向東北, 南往北: travel towards the 2nd
_TOWARDS = re.compile(f"^(?:往|向){_DIR}(?:$|方向|車道)")  # 往南, 向北
_UP_DOWN = re.compile(f"^{_DIR}(?:下|上)")            # 南下車道, 北上方向
_SINGLE = re.compile(f"^{_DIR}向(?:$|車道|方向)")       # 南向, 北向 (lane direction = travel direction)


def parse_direction(text: str) -> tuple[list[float] | None, str]:
  """(travel headings in degrees, or None when unknown/both-unknown-axis; kind 'fixed' or 'average')."""
  t = (text or "").strip().replace(" ", "")
  kind = "average" if "區間" in t else "fixed"
  t = re.sub(r"[（(].*?[)）]", "", t)
  if "雙向" in t or t in ("南北向", "東西向", "南北", "北南", "東西", "西東"):
    if t.startswith(("南北", "北南")):
      return [0.0, 180.0], kind
    if t.startswith(("東西", "西東")):
      return [90.0, 270.0], kind
    return list(ANY_DIRECTION), kind  # plain 雙向: applies whichever way you travel
  for pattern, group in ((_FROM_TO, 2), (_TOWARDS, 1), (_UP_DOWN, 1), (_SINGLE, 1)):
    m = pattern.match(t)
    if m:
      return [_ANGLE[m.group(group)]], kind
  return None, kind


def parse_csv(text: str) -> list[dict]:
  """Cameras from the dataset CSV (its 2nd line repeats the header in Chinese and is skipped)."""
  cameras = []
  for row in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
    try:
      lon, lat, limit = float(row["Longitude"]), float(row["Latitude"]), float(row["limit"])
    except (KeyError, TypeError, ValueError):
      continue
    headings, kind = parse_direction(row.get("direct", ""))
    cameras.append({"lat": lat, "lon": lon, "limit_kmh": limit, "headings": headings, "kind": kind,
                    "direction_text": (row.get("direct") or "").strip(),
                    "address": f"{row.get('CityName', '')}{row.get('Address', '')}".strip()})
  return cameras


def validate(cameras: list[dict], previous_count: int | None = None) -> str:
  """'' when acceptable, else the reason."""
  if len(cameras) < MIN_RECORDS:
    return f"only {len(cameras)} records"
  if previous_count and len(cameras) < previous_count * (1 - MAX_SHRINK):
    return f"{len(cameras)} records, previous {previous_count}"
  lon0, lat0, lon1, lat1 = TW_BOX
  bad = [c for c in cameras if not (lon0 <= c["lon"] <= lon1 and lat0 <= c["lat"] <= lat1 and 10 <= c["limit_kmh"] <= 130)]
  if len(bad) > len(cameras) * 0.02:
    return f"{len(bad)} records outside Taiwan or with an implausible limit"
  return ""


def clean(cameras: list[dict]) -> list[dict]:
  lon0, lat0, lon1, lat1 = TW_BOX
  return [c for c in cameras if lon0 <= c["lon"] <= lon1 and lat0 <= c["lat"] <= lat1 and 10 <= c["limit_kmh"] <= 130]


def load(path: Path = DATA_FILE) -> dict | None:
  try:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) and isinstance(data.get("cameras"), list) else None
  except (OSError, ValueError):
    return None


def save(cameras: list[dict], raw: bytes, path: Path = DATA_FILE) -> dict:
  data = {"fetched": time.time(), "source": SOURCE_NAME, "sha256": hashlib.sha256(raw).hexdigest(),
          "count": len(cameras), "cameras": cameras}
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(".tmp")
  tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
  os.replace(tmp, path)
  return data


def is_stale(data: dict | None, now: float | None = None) -> bool:
  return data is None or (now or time.time()) - float(data.get("fetched", 0)) > MAX_AGE_S


def download_and_store(path: Path = DATA_FILE, timeout: float = 60.0) -> tuple[bool, str]:
  """Fetch, validate, store. Keeps the previous file on any failure. (ok, message)"""
  import requests
  try:
    response = requests.get(SOURCE_URL, timeout=timeout)
    response.raise_for_status()
  except requests.RequestException as e:
    return False, f"download failed: {type(e).__name__}"
  raw = response.content
  cameras = parse_csv(raw.decode("utf-8-sig", errors="replace"))
  previous = load(path)
  reason = validate(cameras, previous.get("count") if previous else None)
  if reason:
    return False, f"rejected: {reason}"
  data = save(clean(cameras), raw, path)
  return True, f"{data['count']} cameras"


class CameraIndex:
  """Cameras bucketed on a GRID-degree grid for cheap lookups around a position."""
  def __init__(self, cameras: list[dict]):
    self.cells: dict[tuple[int, int], list[dict]] = {}
    for c in cameras:
      self.cells.setdefault((math.floor(c["lat"] / GRID), math.floor(c["lon"] / GRID)), []).append(c)

  def near(self, lat: float, lon: float, cells: int = 1) -> list[dict]:
    ci, cj = math.floor(lat / GRID), math.floor(lon / GRID)
    out = []
    for di in range(-cells, cells + 1):
      for dj in range(-cells, cells + 1):
        out.extend(self.cells.get((ci + di, cj + dj), ()))
    return out
