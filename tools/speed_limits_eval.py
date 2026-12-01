#!/usr/bin/env python3
"""
Offline check of the speed-limit networks (cristianku speed-limits-models) on recorded C3XL drives.

Runs SignNet + the classifier exactly as speedvisiond does (same preprocessing: openpilot/sunnypilot/speed_limits/
vision.py), but with onnxruntime on a PC instead of tinygrad on the device, over the road camera video (fcamera.hevc,
1344x760 on the C3XL) at 5 frames a second. Writes:

  readings.csv  every sign found: segment, time, class, confidence, speed (written number), box, sure (>= min_confidence)
  limits.csv    the limit confirmed by the rule-based memory (2 readings within 1.5 s), each change
                (the device's release also has a "brain" network that uses car speed/GPS/pedals; not run here)
  crops/<class>/<segment>_<t>_<conf>.jpg   the sign crops, sorted by predicted class: review them to measure accuracy
                                           and to build a Taiwan label set (move wrong ones to the right folder)
  summary.txt   counts per class and per segment

Usage (Windows: Git Bash or PowerShell; needs ffmpeg on PATH):
  pip install numpy onnxruntime pillow
  git clone -b c3xl-dev-vision --recurse-submodules https://github.com/snjvirtual/sunnypilot.git   (or: git submodule update --init)
  python sp/tools/speed_limits_eval.py --drives %USERPROFILE%/c3xl_drives/realdata --out eval_out [--route 00000176--a16915ac07]
"""
import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from openpilot.sunnypilot.speed_limits import vision  # noqa: E402  (numpy only)

MODELS = REPO / "openpilot/sunnypilot/speed_limits/models"
FPS_IN = 20
FPS_EVAL = 5


def onnx_callable(path: Path):
  import onnxruntime as ort
  session = ort.InferenceSession(str(path), providers=ort.get_available_providers())
  name = session.get_inputs()[0].name
  return lambda x: session.run(None, {name: np.ascontiguousarray(x, dtype=np.float32)})[0]


def frame_size(video: Path) -> tuple[int, int]:
  out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(video)], capture_output=True, text=True, check=True).stdout.strip()
  w, h = (int(v) for v in out.split(",")[:2])
  return w, h


def frames_nv12(video: Path, width: int, height: int):
  """(t seconds, y, uv) at FPS_EVAL from a raw HEVC road-camera file."""
  cmd = ["ffmpeg", "-v", "error", "-r", str(FPS_IN), "-i", str(video), "-vf", f"fps={FPS_EVAL}",
         "-f", "rawvideo", "-pix_fmt", "nv12", "-"]
  size = width * height * 3 // 2
  with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
    index = 0
    while True:
      raw = proc.stdout.read(size)
      if len(raw) < size:
        break
      data = np.frombuffer(raw, dtype=np.uint8)
      y, uv = vision.nv12_planes(data, width, height, width, width * height)
      yield index / FPS_EVAL, y, uv
      index += 1


def crop_rgb(y: np.ndarray, uv: np.ndarray, box, margin: float = 0.15):
  """The sign's crop as RGB, converted exactly as the networks see frames (vision.yuv_to_rgb), for review."""
  h, w = y.shape
  x1, y1, x2, y2 = box
  mx, my = (x2 - x1) * margin, (y2 - y1) * margin
  left, top = max(0, int(x1 - mx)), max(0, int(y1 - my))
  right, bottom = min(w, int(x2 + mx)), min(h, int(y2 + my))
  if right - left < 4 or bottom - top < 4:
    return None
  return np.ascontiguousarray(vision.yuv_to_rgb(y, uv, top, bottom, left, right).transpose(1, 2, 0))


def main():
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("--drives", required=True, type=Path, help="folder with <route>--<seg>/fcamera.hevc")
  ap.add_argument("--out", required=True, type=Path)
  ap.add_argument("--route", help="only segments of this route")
  ap.add_argument("--country", default="TW", help="ISO country for the units/implicit rules (default TW: km/h)")
  ap.add_argument("--no-crops", action="store_true")
  a = ap.parse_args()

  if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
    sys.exit("ffmpeg/ffprobe not found on PATH (Windows: winget install ffmpeg)")
  manifest_path = MODELS / "speed_limits.json"
  if not manifest_path.is_file():
    sys.exit(f"{manifest_path} missing: run `git submodule update --init` in the repo")
  manifest = json.loads(manifest_path.read_text())
  classes = json.loads((MODELS / manifest["classifier"]["contract"]).read_text())["output"]["classes"]
  vision.apply_settings(manifest.get("settings", {}))
  finder = onnx_callable(MODELS / manifest["finder"]["file"])
  classifier = onnx_callable(MODELS / manifest["classifier"]["file"])

  segments = sorted(p for p in a.drives.glob("*--*") if (p / "fcamera.hevc").is_file()
                    and (a.route is None or p.name.rsplit("--", 1)[0] == a.route))
  segments.sort(key=lambda p: (p.name.rsplit("--", 1)[0], int(p.name.rsplit("--", 1)[1])))
  if not segments:
    sys.exit("no <route>--<seg>/fcamera.hevc found")
  a.out.mkdir(parents=True, exist_ok=True)
  save = None
  if not a.no_crops:
    try:
      from PIL import Image
      save = Image
    except ImportError:
      print("pillow not installed: no crops")

  counts, per_segment = Counter(), Counter()
  started = time.monotonic()
  with open(a.out / "readings.csv", "w", newline="") as rf, open(a.out / "limits.csv", "w", newline="") as lf:
    readings, limits = csv.writer(rf), csv.writer(lf)
    readings.writerow(["segment", "t_s", "class", "confidence", "speed", "sure", "x1", "y1", "x2", "y2", "box_score"])
    limits.writerow(["route", "segment", "t_s", "limit_kmh", "reason"])
    route, memory, signnet_input, clock, last_limit = None, None, None, 0.0, None
    for seg in segments:
      seg_route = seg.name.rsplit("--", 1)[0]
      width, height = frame_size(seg / "fcamera.hevc")
      if seg_route != route:  # a new drive: fresh memory and clock
        route, memory, clock, last_limit = seg_route, vision.SpeedLimitMemory(a.country), 0.0, None
      if signnet_input is None or (signnet_input.width, signnet_input.height) != (width, height):
        signnet_input = vision.SignNetInput(width, height)
      seg_start = clock
      for t, y, uv in frames_nv12(seg / "fcamera.hevc", width, height):
        now = seg_start + t
        clock = now + 1 / FPS_EVAL
        signs = vision.read_signs(y, uv, signnet_input, finder, classifier, classes)
        for sign in signs:
          sure = sign["confidence"] >= vision.MIN_CONFIDENCE
          readings.writerow([seg.name, f"{t:.1f}", sign["class"], f"{sign['confidence']:.3f}",
                             "" if sign["speed"] is None else sign["speed"], int(sure),
                             *(f"{v:.0f}" for v in sign["box"]), f"{sign['score']:.2f}"])
          counts[sign["class"] if sure else "(unsure)"] += 1
          per_segment[seg.name] += 1
          if save is not None:
            rgb = crop_rgb(y, uv, sign["box"])
            if rgb is not None:
              folder = a.out / "crops" / (sign["class"].replace(":", "_") if sure else "_unsure")
              folder.mkdir(parents=True, exist_ok=True)
              save.fromarray(rgb).save(folder / f"{seg.name}_{t:06.1f}_{sign['confidence']:.2f}.jpg", quality=92)
        limit = memory.update_frame(now, signs, seen=signs)
        if limit != last_limit:
          limits.writerow([route, seg.name, f"{t:.1f}", f"{limit * 3.6:.0f}", memory.limit_reason])
          last_limit = limit
      print(f"{seg.name}: {per_segment[seg.name]} signs ({time.monotonic() - started:.0f} s elapsed)", flush=True)

  with open(a.out / "summary.txt", "w") as f:
    f.write(f"models {manifest['version']}, {len(segments)} segments, country {a.country}\n\nsigns by class:\n")
    for name, n in counts.most_common():
      f.write(f"  {n:6d}  {name}\n")
  print((a.out / "summary.txt").read_text())


if __name__ == "__main__":
  main()
