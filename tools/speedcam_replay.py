#!/usr/bin/env python3
"""
Replay the speed-camera warning logic (openpilot/sunnypilot/speedcam) over recorded drives.

Reads each segment's rlog (rlog.zst / rlog.bz2 / rlog) with the repo's own cereal schema (pycapnp), takes the GPS track
(gpsLocationSP / gpsLocation / gpsLocationExternal) and carState.vEgoCluster, and runs SpeedCamDetector at 4 Hz exactly
as speedcamd does. Writes:

  warnings.csv    every beep: segment, time, camera address/limit/direction text, distance, speed
  approaches.csv  every camera the car actually passed within PASS_M: closest distance, max speed on the approach,
                  whether the detector had it as applicable and whether it beeped. Rows with applicable=0 on a camera you
                  know was for your direction show a miss; warnings for cameras you know were not for you show a false alarm.
  summary.txt

Usage (Windows Git Bash / PowerShell):
  pip install pycapnp zstandard requests
  python sp/tools/speedcam_replay.py --drives %USERPROFILE%/c3xl_drives/realdata --out speedcam_out --download
  (--cameras <file.json|file.csv> to use a saved list instead of downloading)
"""
import argparse
import bz2
import csv
import json
import math
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from openpilot.sunnypilot.speedcam import data  # noqa: E402
from openpilot.sunnypilot.speedcam.detector import (CROSS_TRACK_M, CROSS_TRACK_UNKNOWN_M, DIRECTION_DEG,  # noqa: E402
                                                     SpeedCamDetector, angle_diff, local_xy, relation)

GPS_SERVICES = ("gpsLocationSP", "gpsLocation", "gpsLocationExternal")
STEP_NS = int(0.25e9)
PASS_M = 60.0
APPROACH_M = 500.0
TRUNCATED: list[str] = []


def skip_reason(lat: float, lon: float, heading: float, cam: dict) -> str:
  """Why a camera close by did not apply, from where it was closest (no positions are written)."""
  distance, bearing, cross = relation(lat, lon, heading, cam)
  headings = cam.get("headings")
  if headings is None:
    return "unknown direction, off road" if cross > CROSS_TRACK_UNKNOWN_M else "unknown direction"
  diff = min(angle_diff(h, heading) for h in headings)
  if diff > DIRECTION_DEG:
    return "opposite direction" if diff >= 135 else "other direction"
  return "off road" if cross > CROSS_TRACK_M else "applicable"


def load_schema():
  import capnp
  capnp.remove_import_hook()
  cereal = REPO / "openpilot/cereal"
  car = os.path.realpath(REPO / "opendbc_repo/opendbc/car")
  return capnp.load(str(cereal / "log.capnp"), imports=[car])


def read_rlog(path: Path) -> bytes:
  raw = path.read_bytes()
  if path.suffix == ".zst":
    import zstandard
    try:
      return zstandard.ZstdDecompressor().stream_reader(raw).read()
    except zstandard.ZstdError:  # cut off: keep what decompresses
      return zstandard.ZstdDecompressor().decompressobj().decompress(raw)
  if path.suffix == ".bz2":
    return bz2.decompress(raw)
  return raw


def split_messages(raw: bytes):
  """The serialized capnp messages of a log, one by one (standard framing: segment count - 1, segment sizes in words,
  padding, segments). Stops at the first incomplete message, so a log cut off by power loss keeps what precedes it."""
  pos, n = 0, len(raw)
  while pos + 8 <= n:
    count = int.from_bytes(raw[pos:pos + 4], "little") + 1
    if count > 512:
      return
    header = 4 + 4 * count
    header += header % 8  # padded to a whole word
    if pos + header > n:
      return
    words = sum(int.from_bytes(raw[pos + 4 + 4 * k:pos + 8 + 4 * k], "little") for k in range(count))
    size = header + 8 * words
    if pos + size > n:
      return
    yield raw[pos:pos + size]
    pos += size


def segment_events(log, path: Path):
  """(t_ns, kind, payload) for GPS fixes and carState, in log order. A cut-off or damaged log keeps every message that
  can be read (each is parsed on its own)."""
  try:
    raw = read_rlog(path)
  except Exception as e:
    TRUNCATED.append(f"{path.parent.name}: unreadable ({type(e).__name__})")
    return
  complete = True
  for message in split_messages(raw):
    try:
      with log.Event.from_bytes(message) as event:
        which = event.which()
        if which in GPS_SERVICES:
          g = getattr(event, which)
          if getattr(g, "hasFix", True) or which != "gpsLocationSP":
            item = (event.logMonoTime, "gps", (which, g.latitude, g.longitude, g.bearingDeg, g.speed))
          else:
            continue
        elif which == "carState":
          item = (event.logMonoTime, "car", event.carState.vEgoCluster)
        else:
          continue
    except Exception:
      complete = False
      continue
    yield item
  if not complete:
    TRUNCATED.append(f"{path.parent.name}: some messages unreadable")


def find_rlog(seg: Path) -> Path | None:
  for name in ("rlog.zst", "rlog.bz2", "rlog"):
    if (seg / name).is_file():
      return seg / name
  return None


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--drives", required=True, type=Path)
  ap.add_argument("--out", required=True, type=Path)
  ap.add_argument("--cameras", type=Path, help="stored speed_cameras_tw.json or the dataset CSV")
  ap.add_argument("--download", action="store_true", help="download the current list from data.gov.tw")
  ap.add_argument("--margin", type=float, default=9.0)
  ap.add_argument("--route")
  a = ap.parse_args()

  if a.download:
    import requests
    raw = requests.get(data.SOURCE_URL, timeout=60).content
    cameras = data.clean(data.parse_csv(raw.decode("utf-8-sig", errors="replace")))
  elif a.cameras and a.cameras.suffix == ".json":
    cameras = json.loads(a.cameras.read_text(encoding="utf-8"))["cameras"]
  elif a.cameras:
    cameras = data.clean(data.parse_csv(a.cameras.read_text(encoding="utf-8-sig")))
  else:
    sys.exit("give --download or --cameras")
  index = data.CameraIndex(cameras)
  log = load_schema()

  segments = [p for p in a.drives.glob("*--*") if find_rlog(p) and (a.route is None or p.name.rsplit("--", 1)[0] == a.route)]
  segments.sort(key=lambda p: (p.name.rsplit("--", 1)[0], int(p.name.rsplit("--", 1)[1])))
  if not segments:
    sys.exit("no <route>--<seg>/rlog* found")
  a.out.mkdir(parents=True, exist_ok=True)

  warnings, approaches = [], []
  route, detector = None, None
  near: dict[int, dict] = {}  # camera id -> approach record while within APPROACH_M
  gps_points = 0
  for seg in segments:
    seg_route = seg.name.rsplit("--", 1)[0]
    if seg_route != route:  # a new drive: keep what the last one passed, then start fresh
      approaches.extend(r for r in near.values() if r["closest"] <= PASS_M)
      route, detector, near = seg_route, SpeedCamDetector(index, a.margin), {}
    v_cluster, last_step, t0 = 0.0, None, None
    for t_ns, kind, payload in segment_events(log, find_rlog(seg)):
      t0 = t0 or t_ns
      if kind == "car":
        v_cluster = payload
        continue
      _, lat, lon, bearing, speed = payload
      if lat == 0 and lon == 0:
        continue
      if last_step is not None and t_ns - last_step < STEP_NS:
        continue
      last_step = t_ns
      gps_points += 1
      now = t_ns * 1e-9
      detector.update(now, lat, lon, bearing, speed, v_cluster)
      t_s = (t_ns - t0) * 1e-9
      if detector.beep:
        c = detector.camera
        warnings.append({"segment": seg.name, "t_s": f"{t_s:.1f}", "distance_m": f"{detector.distance:.0f}",
                         "speed_kmh": f"{v_cluster * 3.6:.0f}", "limit_kmh": f"{c['limit_kmh']:.0f}",
                         "direction": c.get("direction_text", ""), "address": c.get("address", "")})
      for cam in index.near(lat, lon):
        x, y = local_xy(lat, lon, cam["lat"], cam["lon"])
        d = math.hypot(x, y)
        key = id(cam)
        rec = near.get(key)
        if d <= APPROACH_M:
          if rec is None:
            rec = near[key] = {"cam": cam, "closest": d, "segment": seg.name, "t_s": t_s, "max_kmh": 0.0,
                               "applicable": False, "beeped": False, "reason": ""}
          rec["max_kmh"] = max(rec["max_kmh"], v_cluster * 3.6)
          if d < rec["closest"] or not rec["reason"]:
            rec["closest"], rec["segment"], rec["t_s"] = min(d, rec["closest"]), seg.name, t_s
            # judged a little before the camera, where the heading is still the approach heading
            if d >= 25.0 and speed >= 2.0:
              rec["reason"] = skip_reason(lat, lon, bearing, cam)
          if detector.camera is cam:
            rec["applicable"] = True
            rec["beeped"] = rec["beeped"] or detector.beep
        elif rec is not None:
          if rec["closest"] <= PASS_M:
            approaches.append(rec)
          near.pop(key)
    print(f"{seg.name}: {len(warnings)} warnings so far", flush=True)
  approaches.extend(r for r in near.values() if r["closest"] <= PASS_M)

  with open(a.out / "warnings.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, ["segment", "t_s", "distance_m", "speed_kmh", "limit_kmh", "direction", "address"])
    w.writeheader()
    w.writerows(warnings)
  with open(a.out / "approaches.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["segment", "t_s", "closest_m", "max_kmh", "limit_kmh", "applicable", "beeped", "reason", "direction",
                "address"])
    for r in approaches:
      c = r["cam"]
      w.writerow([r["segment"], f"{r['t_s']:.1f}", f"{r['closest']:.0f}", f"{r['max_kmh']:.0f}", f"{c['limit_kmh']:.0f}",
                  int(r["applicable"]), int(r["beeped"]), "applicable" if r["applicable"] else r["reason"] or "too slow",
                  c.get("direction_text", ""), c.get("address", "")])
  summary = (f"{len(segments)} segments, {gps_points} GPS steps, {len(cameras)} cameras, margin {a.margin} km/h\n"
             f"cameras passed within {PASS_M:.0f} m: {len(approaches)} (applicable: {sum(r['applicable'] for r in approaches)}, "
             f"beeped: {sum(r['beeped'] for r in approaches)})\nwarnings: {len(warnings)}\n")
  reasons: dict[str, int] = {}
  over = 0
  for r in approaches:
    key = "applicable" if r["applicable"] else r["reason"] or "too slow"
    reasons[key] = reasons.get(key, 0) + 1
    over += r["applicable"] and r["max_kmh"] > r["cam"]["limit_kmh"] + a.margin
  summary += "passed cameras by reason: " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items())) + "\n"
  summary += f"applicable cameras approached over limit+margin: {over}\n"
  summary += f"truncated rlogs (events before the break kept): {len(TRUNCATED)}\n" + "".join(f"  {t}\n" for t in TRUNCATED)
  (a.out / "summary.txt").write_text(summary, encoding="utf-8")
  print(summary)


if __name__ == "__main__":
  main()
