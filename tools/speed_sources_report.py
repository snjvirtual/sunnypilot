#!/usr/bin/env python3
"""
snjvirtual/sunnypilot: summary of the speed_sources.csv files that sourcelogd writes into each recorded segment.

Per drive and overall, weighted by distance driven: how much of the time the device was online, and the share of the
road with a speed limit from OSM, from Mapbox, from either / both, from the camera reading, and the limit the resolver
actually used (by source). Where OSM and Mapbox both have a limit: how often they agree. Offline and no-limit
stretches are listed so they can be looked at on a map (they carry positions: the output stays on this PC).

Usage:  python sp/tools/speed_sources_report.py --drives %USERPROFILE%/c3xl_drives/realdata --out speed_sources_eval
"""
import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

FILE_NAME = "speed_sources.csv"
MAX_STEP_S = 5.0  # a longer gap between rows (a stop of logging) adds no distance


def metres(a, b):
  x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
  return 6371000 * math.hypot(x, math.radians(b[1] - a[1]))


def segment_key(path: Path):
  route, _, seg = path.parent.name.rpartition("--")
  return route, int(seg) if seg.isdigit() else 0


def read_rows(drives: Path) -> dict[str, list[dict]]:
  routes: dict[str, list[dict]] = defaultdict(list)
  for path in sorted(drives.glob(f"*--*/{FILE_NAME}"), key=segment_key):
    with open(path, newline="", encoding="utf-8") as f:
      routes[segment_key(path)[0]].extend(csv.DictReader(f))
  return routes


def num(value) -> float | None:
  try:
    return float(value)
  except (TypeError, ValueError):
    return None


def summarise(rows: list[dict]) -> tuple[dict, list[dict]]:
  """(distance-weighted shares, stretches without any map limit or offline)."""
  km = defaultdict(float)
  agree = disagree = 0.0
  gaps, gap = [], None
  last = None
  for row in rows:
    t, lat, lon = num(row.get("unix_time")), num(row.get("latitude")), num(row.get("longitude"))
    if t is None:
      continue
    if last is not None and lat is not None and last[1] is not None and 0 < t - last[0] <= MAX_STEP_S:
      d = metres((last[2], last[1]), (lon, lat)) / 1000
      if d > 0.5:  # a GPS jump
        d = 0.0
    else:
      d = 0.0
    last = (t, lat, lon)
    if d <= 0:
      continue
    osm, mapbox = num(row.get("osm_kph")), num(row.get("mapbox_kph"))
    km["total"] += d
    flags = {
      "online": row.get("online") == "1",
      "osm": osm is not None,
      "mapbox": mapbox is not None,
      "either": osm is not None or mapbox is not None,
      "both": osm is not None and mapbox is not None,
      "vision": num(row.get("vision_kph")) is not None,
      "resolver_any": num(row.get("resolver_kph")) is not None,
      "resolver_map": row.get("resolver_source") == "map" and num(row.get("resolver_kph")) is not None,
      "resolver_car_or_camera": row.get("resolver_source") == "car" and num(row.get("resolver_kph")) is not None,
      "camera_ahead": row.get("camera_active") == "1",
    }
    for name, on in flags.items():
      if on:
        km[name] += d
    if osm is not None and mapbox is not None:
      if abs(osm - mapbox) <= 1:
        agree += d
      else:
        disagree += d
    reason = "offline" if not flags["online"] and row.get("online") == "0" else ("no map limit" if not flags["either"] else None)
    if reason:
      if gap is None or gap["reason"] != reason:
        gap = {"reason": reason, "start_time": row["unix_time"], "start_lat": row["latitude"], "start_lon": row["longitude"],
               "km": 0.0, "road": row.get("osm_road", "")}
        gaps.append(gap)
      gap["km"] += d
      gap.update(end_lat=row["latitude"], end_lon=row["longitude"])
    else:
      gap = None
  total = km["total"] or 1.0
  summary = {"km": round(km["total"], 2)}
  for name in ("online", "osm", "mapbox", "either", "both", "vision", "resolver_any", "resolver_map",
               "resolver_car_or_camera", "camera_ahead"):
    summary[f"{name}_share"] = round(km[name] / total, 3)
  both = agree + disagree
  summary["osm_mapbox_agree_share"] = round(agree / both, 3) if both else ""
  return summary, [g for g in gaps if g["km"] >= 0.2]


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--drives", type=Path, required=True)
  ap.add_argument("--out", type=Path, required=True)
  a = ap.parse_args()
  routes = read_rows(a.drives)
  if not routes:
    raise SystemExit(f"no {FILE_NAME} under {a.drives} (drives recorded with sourcelogd)")
  a.out.mkdir(parents=True, exist_ok=True)
  per_route, all_rows, all_gaps = [], [], []
  for route, rows in routes.items():
    summary, gaps = summarise(rows)
    per_route.append({"route": route, **summary})
    all_rows += rows + [{}]  # {} breaks the distance between drives
    all_gaps += [{"route": route, **g} for g in gaps]
  overall, _ = summarise(all_rows)
  with open(a.out / "per_route.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, list(per_route[0]))
    w.writeheader()
    w.writerows(per_route)
  with open(a.out / "gaps.csv", "w", newline="", encoding="utf-8") as f:
    fields = ["route", "reason", "km", "road", "start_time", "start_lat", "start_lon", "end_lat", "end_lon"]
    w = csv.DictWriter(f, fields, extrasaction="ignore")
    w.writeheader()
    w.writerows(all_gaps)
  lines = [f"{len(routes)} drives, {overall['km']} km with GPS"]
  lines += [f"  {k.replace('_share', ''):24s} {v:.1%}" for k, v in overall.items()
            if k.endswith("_share") and k != "osm_mapbox_agree_share"]
  if overall.get("osm_mapbox_agree_share") != "":
    lines.append(f"  OSM and Mapbox agree where both have a limit: {overall['osm_mapbox_agree_share']:.1%}")
  lines.append(f"  stretches >= 0.2 km offline or without a map limit: {len(all_gaps)} (gaps.csv)")
  text = "\n".join(lines) + "\n"
  (a.out / "summary.txt").write_text(text, encoding="utf-8")
  print(text)


if __name__ == "__main__":
  main()
