#!/usr/bin/env python3
"""
snjvirtual/sunnypilot: which speed-limit source covers the roads you drive best. Downloads the open Taiwan datasets
and OSM, reads the GPS tracks of your recorded drives, and reports, per source, the share of driven distance it gives a
speed limit for (plus each source's nationwide size). Positions stay on this PC; the report holds only shares/counts.

Sources:
  osm          OpenStreetMap Taiwan (Geofabrik extract): roads with a maxspeed tag within 25 m of the track
  thb_signs    DGH provincial speed-limit signs (data.gov.tw 105021): a sign passed within the last 3 km
  npa_cameras  NPA fixed cameras (data.gov.tw 7320): cameras within 30 m of the track (points, not coverage)
  tables       Freeway (40476), expressway (26376), Taipei (121671) speed tables: no coordinates,
               reported by size only
  mapbox       Mapbox Map Matching maxspeed on sampled stretches (optional: --mapbox-token or MAPBOX_TOKEN)
  tdx          MOTC TDX / digiroad: needs TDX_CLIENT_ID / TDX_CLIENT_SECRET; only the token is checked here until the
               digiroad endpoints are confirmed (see the printout)

Usage (PC):
  pip install requests pycapnp zstandard osmium
  python sp/tools/speed_sources_compare.py --drives %USERPROFILE%/c3xl_drives/realdata --out speed_sources
"""
import argparse
import csv
import io
import json
import math
import os
import re
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

DATASETS = {"thb_signs": 105021, "npa_cameras": 7320, "freeway_table": 40476, "expressway_table": 26376,
            "taipei_table": 121671}
GEOFABRIK = "https://download.geofabrik.de/asia/taiwan-latest.osm.pbf"
TDX_TOKEN_URL = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
ROAD_M = 25.0       # a road / sign this close to the track is on it
SIGN_HOLD_M = 3000  # a passed speed-limit sign covers the next 3 km
CELL = 0.005        # degrees, spatial grid (~500 m)
STEP_M = 20.0       # track resampling


def metres(a, b):
  x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
  return 6371000 * math.hypot(x, math.radians(b[1] - a[1]))


def seg_dist(p, a, b):
  """metres from point p to segment a-b ((lon, lat) each), locally flat."""
  k = math.cos(math.radians(p[1]))
  ax, ay, bx, by, px, py = a[0] * k, a[1], b[0] * k, b[1], p[0] * k, p[1]
  dx, dy = bx - ax, by - ay
  t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
  return math.radians(math.hypot(px - (ax + t * dx), py - (ay + t * dy))) * 6371000


class Grid:
  def __init__(self):
    self.cells: dict = {}

  def add(self, lon, lat, item):
    self.cells.setdefault((int(lon / CELL), int(lat / CELL)), []).append(item)

  def near(self, lon, lat):
    ci, cj = int(lon / CELL), int(lat / CELL)
    for di in (-1, 0, 1):
      for dj in (-1, 0, 1):
        yield from self.cells.get((ci + di, cj + dj), ())


# ---------------------------------------------------------------- downloads

def fetch(url, path: Path, session, timeout=120):
  if path.exists() and path.stat().st_size > 0:
    return path
  r = session.get(url, timeout=timeout, stream=True)
  r.raise_for_status()
  tmp = path.with_suffix(path.suffix + ".part")
  with open(tmp, "wb") as f:
    for chunk in r.iter_content(1 << 20):
      f.write(chunk)
  tmp.replace(path)
  return path


def decode(raw: bytes) -> str:
  for enc in ("utf-8-sig", "cp950", "big5"):
    try:
      return raw.decode(enc)
    except UnicodeDecodeError:
      continue
  return raw.decode("utf-8", errors="replace")


def download_dataset(name, dataset_id, out: Path, session) -> list[dict]:
  """The dataset's CSV (or JSON) resources as rows. Its metadata from the data.gov.tw API."""
  meta = session.get(f"https://data.gov.tw/api/v2/rest/dataset/{dataset_id}", timeout=30).json()["result"]
  rows = []
  for i, dist in enumerate(meta.get("distribution", [])):
    url, fmt = dist.get("resourceDownloadUrl"), (dist.get("resourceFormat") or "").upper()
    if not url or fmt not in ("CSV", "JSON"):
      continue
    path = out / f"{name}_{i}.{fmt.lower()}"
    fetch(url, path, session)
    text = decode(path.read_bytes())
    if text.lstrip()[:1] == "<" or "<html" in text[:2000].lower():  # a bot check (Incapsula) instead of the data
      path.unlink(missing_ok=True)
      raise RuntimeError(f"the site answered with a bot check: open {url} in a browser and save the file as {path}")
    if fmt == "CSV":
      rows += list(csv.DictReader(io.StringIO(text)))
    else:
      data = json.loads(text)
      rows += data if isinstance(data, list) else next((v for v in data.values() if isinstance(v, list)), [])
  print(f"  {name}: {len(rows)} rows ({meta.get('title')}, updated {meta.get('modifiedDate')})")
  return rows


def coordinates(row: dict):
  """(lon, lat) from the usual Taiwan column names, else None."""
  lon = lat = None
  for k, v in row.items():
    key = (k or "").replace(" ", "")
    try:
      val = float(str(v).strip())
    except ValueError:
      continue
    if re.search(r"(WGS84.*E|E.*WGS84|經度|Longitude|^lon|^X$|PositionLon)", key, re.I) and 118 < val < 123:
      lon = val
    elif re.search(r"(WGS84.*N|N.*WGS84|緯度|Latitude|^lat|^Y$|PositionLat)", key, re.I) and 21 < val < 27:
      lat = val
  return (lon, lat) if lon is not None and lat is not None else None


def speed_value(row: dict):
  for k in ("牌面內容", "速限", "limit", "SpeedLimit", "限速"):
    if k in row:
      m = re.search(r"(\d{2,3})", str(row[k]))
      if m:
        return int(m.group(1))
  return None


# ---------------------------------------------------------------- OSM

def load_osm(pbf: Path, track_grid: Grid):
  """Road segments near the driven tracks only: (a, b, maxspeed or None), on a Grid; plus nationwide road stats."""
  import osmium

  stats = {"ways": 0, "with_maxspeed": 0, "km": 0.0, "km_maxspeed": 0.0}
  grid = Grid()

  class Handler(osmium.SimpleHandler):
    def way(self, w):
      if "highway" not in w.tags or w.tags["highway"] in ("footway", "path", "cycleway", "steps", "pedestrian", "track",
                                                          "bridleway", "corridor", "proposed", "construction"):
        return
      try:
        pts = [(n.lon, n.lat) for n in w.nodes]
      except osmium.InvalidLocationError:
        return
      raw = w.tags.get("maxspeed") or w.tags.get("maxspeed:forward") or ""
      m = re.match(r"\s*(\d+)", raw)
      maxspeed = int(m.group(1)) if m else None
      length = sum(metres(a, b) for a, b in zip(pts, pts[1:], strict=False)) / 1000
      stats["ways"] += 1
      stats["km"] += length
      if maxspeed:
        stats["with_maxspeed"] += 1
        stats["km_maxspeed"] += length
      for a, b in zip(pts, pts[1:], strict=False):
        # filed in every grid cell along the segment (a long straight segment spans many cells)
        n = max(1, int(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / (CELL / 2)))
        cells = set()
        for k in range(n + 1):
          x, y = a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n
          cell = (int(x / CELL), int(y / CELL))
          if cell not in cells and any(True for _ in track_grid.near(x, y)):
            cells.add(cell)
            grid.cells.setdefault(cell, []).append((a, b, maxspeed))

  Handler().apply_file(str(pbf), locations=True, idx="flex_mem")
  return grid, stats


# ---------------------------------------------------------------- tracks

def load_tracks(drives: Path, route: str | None) -> list[list[tuple[float, float]]]:
  from speedcam_replay import find_rlog, load_schema, segment_events
  log = load_schema()
  segs = sorted((p for p in drives.glob("*--*") if find_rlog(p) and (route is None or p.name.rsplit("--", 1)[0] == route)),
                key=lambda p: (p.name.rsplit("--", 1)[0], int(p.name.rsplit("--", 1)[1])))
  tracks, current, last_route = [], [], None
  for seg in segs:
    r = seg.name.rsplit("--", 1)[0]
    if r != last_route and current:
      tracks.append(current)
      current = []
    last_route = r
    try:
      for _, kind, payload in segment_events(log, find_rlog(seg)):
        if kind != "gps":
          continue
        _, lat, lon, _, speed = payload
        if lat == 0 and lon == 0 or speed < 1.0:
          continue
        if not current or metres(current[-1], (lon, lat)) >= STEP_M:
          current.append((lon, lat))
    except Exception as e:  # a cut-off log keeps what was read
      print(f"  {seg.name}: {type(e).__name__}")
  if current:
    tracks.append(current)
  return tracks


# ---------------------------------------------------------------- coverage

def coverage(tracks, covered) -> tuple[float, float]:
  """(covered km, total km); covered(track, i) says whether the step ending at point i is covered."""
  total = cov = 0.0
  for track in tracks:
    for i in range(1, len(track)):
      d = metres(track[i - 1], track[i])
      if d > 500:  # a GPS jump
        continue
      total += d
      if covered(track, i):
        cov += d
  return cov / 1000, total / 1000


def sign_coverage(tracks, signs: list[tuple[float, float]]):
  grid = Grid()
  for s in signs:
    grid.add(s[0], s[1], s)

  def build(track):
    dist_since = [math.inf] * len(track)
    run = math.inf
    for i, p in enumerate(track):
      if i:
        run += metres(track[i - 1], p)
      if any(metres(p, s) <= ROAD_M for s in grid.near(*p)):
        run = 0.0
      dist_since[i] = run
    return dist_since

  cache = {}

  def covered(track, i):
    key = id(track)
    if key not in cache:
      cache[key] = build(track)
    return cache[key][i] <= SIGN_HOLD_M
  return coverage(tracks, covered)


def mapbox_coverage(tracks, token, max_requests, session):
  """Map Matching on short stretches sampled evenly over the driven distance."""
  stretches = []
  for track in tracks:
    for i in range(3, len(track), 100):  # every ~2 km (100 x 20 m)
      stretches.append(track[i - 3:i + 1])
  if len(stretches) > max_requests:
    step = len(stretches) / max_requests
    stretches = [stretches[int(k * step)] for k in range(max_requests)]
  known, errors = 0, {}
  for pts in stretches:
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in pts)
    try:
      r = session.get(f"https://api.mapbox.com/matching/v5/mapbox/driving/{coords}",
                      params={"access_token": token, "annotations": "maxspeed", "overview": "full",  # maxspeed needs overview=full
                              "radiuses": ";".join(["25"] * len(pts))}, timeout=15)
      body = r.json()
    except Exception as e:
      errors[type(e).__name__] = errors.get(type(e).__name__, 0) + 1
      continue
    if r.status_code != 200:  # reported, not swallowed (a refused parameter once read as "no data")
      key = f"{r.status_code} {body.get('message') or body.get('code', '')}"
      errors[key] = errors.get(key, 0) + 1
      continue
    speeds = [e for m in body.get("matchings", []) for leg in m.get("legs", [])
              for e in (leg.get("annotation") or {}).get("maxspeed", [])]
    if speeds and "speed" in speeds[-1]:
      known += 1
    time.sleep(0.1)
  return known, len(stretches), errors


def main():
  import requests
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--drives", type=Path, required=True)
  ap.add_argument("--out", type=Path, required=True)
  ap.add_argument("--route", help="only this route")
  ap.add_argument("--mapbox-token", default=os.environ.get("MAPBOX_TOKEN", ""))
  ap.add_argument("--mapbox-requests", type=int, default=150)
  ap.add_argument("--no-osm", action="store_true")
  a = ap.parse_args()
  a.out.mkdir(parents=True, exist_ok=True)
  session = requests.Session()
  session.headers["User-Agent"] = "speed-sources-compare/1"
  report = {"generated": time.strftime("%Y-%m-%d %H:%M"), "sources": {}}

  print("tracks ...")
  tracks = load_tracks(a.drives, a.route)
  track_grid = Grid()
  for t in tracks:
    for p in t:
      track_grid.add(p[0], p[1], 1)
  driven_km = coverage(tracks, lambda t, i: False)[1]
  print(f"  {len(tracks)} drives, {driven_km:.1f} km driven")
  report["driven_km"] = round(driven_km, 1)

  print("open datasets (data.gov.tw) ...")
  rows = {}
  for name, dataset_id in DATASETS.items():
    try:
      rows[name] = download_dataset(name, dataset_id, a.out, session)
    except Exception as e:
      print(f"  {name}: download failed ({type(e).__name__}: {e})")
      rows[name] = None

  for name in ("thb_signs",):
    if rows.get(name) is None:
      report["sources"][name] = {"error": "download failed (see the printout)"}
      continue
    pts = [c for r in rows[name] if (c := coordinates(r))]
    values = [v for r in rows[name] if (v := speed_value(r))]
    cov, total = sign_coverage(tracks, pts)
    report["sources"][name] = {"rows": len(rows[name]), "with_coordinates": len(pts), "with_speed_value": len(values),
                               "speed_values": {str(k): values.count(k) for k in sorted(set(values))},
                               "driven_km_covered": round(cov, 1), "driven_share": round(cov / total, 3) if total else 0}
  if rows.get("npa_cameras") is not None:
    cams = [c for r in rows["npa_cameras"] if (c := coordinates(r))]
    points = Grid()
    for t in tracks:
      for pt in t:
        points.add(pt[0], pt[1], pt)
    near = sum(1 for c in cams if any(metres(c, pt) <= 30 + STEP_M / 2 for pt in points.near(*c)))
    report["sources"]["npa_cameras"] = {"rows": len(rows["npa_cameras"]), "cameras_on_driven_roads": near,
                                        "note": "points with a limit at the camera only"}
  for name in ("freeway_table", "expressway_table", "taipei_table"):
    report["sources"][name] = ({"rows": len(rows[name]), "columns": list(rows[name][0].keys())[:12] if rows[name] else [],
                                "note": "a table of road sections without coordinates: not mappable to the track"}
                               if rows.get(name) is not None else {"error": "download failed"})

  if not a.no_osm:
    print("OSM Taiwan (Geofabrik, ~300 MB) ...")
    try:
      pbf = fetch(GEOFABRIK, a.out / "taiwan-latest.osm.pbf", session, timeout=600)
      grid, stats = load_osm(pbf, track_grid)

      def osm_covered(track, i):
        p = track[i]
        best = None
        for seg_a, seg_b, speed in grid.near(*p):
          d = seg_dist(p, seg_a, seg_b)
          if d <= ROAD_M and (best is None or d < best[0]):
            best = (d, speed)
        return best is not None and best[1] is not None
      cov, total = coverage(tracks, osm_covered)
      report["sources"]["osm"] = {"nationwide_road_km": round(stats["km"]), "nationwide_km_with_maxspeed": round(stats["km_maxspeed"]),
                                  "nationwide_share": round(stats["km_maxspeed"] / stats["km"], 3) if stats["km"] else 0,
                                  "driven_km_covered": round(cov, 1), "driven_share": round(cov / total, 3) if total else 0}
    except Exception as e:
      report["sources"]["osm"] = {"error": f"{type(e).__name__}: {e}"}

  if a.mapbox_token:
    print("Mapbox (sampled) ...")
    known, n, errors = mapbox_coverage(tracks, a.mapbox_token, a.mapbox_requests, session)
    report["sources"]["mapbox"] = {"stretches_sampled": n, "with_maxspeed": known, "driven_share": round(known / n, 3) if n else 0,
                                   "errors": errors}
  else:
    report["sources"]["mapbox"] = {"skipped": "no --mapbox-token / MAPBOX_TOKEN"}

  cid, secret = os.environ.get("TDX_CLIENT_ID"), os.environ.get("TDX_CLIENT_SECRET")
  if cid and secret:
    try:
      r = session.post(TDX_TOKEN_URL, data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret}, timeout=30)
      report["sources"]["tdx"] = {"token": "ok" if r.status_code == 200 and "access_token" in r.text else f"failed {r.status_code}",
                                  "note": "digiroad endpoints to be confirmed from its API page before downloading"}
    except Exception as e:
      report["sources"]["tdx"] = {"error": type(e).__name__}
  else:
    report["sources"]["tdx"] = {"skipped": "no TDX_CLIENT_ID / TDX_CLIENT_SECRET"}

  (a.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
  print("\n" + json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
  main()
