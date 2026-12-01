#!/usr/bin/env python3
"""
Taiwan speed-sign training set from tools/speed_limits_eval.py output (readings.csv + crops/). Stdlib only.

  build  group the readings into tracks (one physical sign seen over several frames) -> <set>/tracks.json
  label  local labelling page on http://127.0.0.1:8765 (this PC only): one track at a time, keyboard labels
         -> <set>/labels.json (saved on every key press; safe to stop and resume)
  export every frame of every labelled track -> <set>/dataset.csv (crop, segment, t_s, box, label, track), plus counts

Usage (Windows):
  python sp/tools/tw_signs.py build  --eval sp_eval_out/signs --set tw_signs
  python sp/tools/tw_signs.py label  --eval sp_eval_out/signs --set tw_signs
  python sp/tools/tw_signs.py export --eval sp_eval_out/signs --set tw_signs

Keys in the page: 2-9 = 20-90, 0 = 100, 1 = 110 (with E first: an electronic/LED sign), C cancellation,
O other sign, N not a sign, U unreadable, S skip, Backspace back. Labels are the classifier's class names
(maximum_speed:90, variable_display:110, other_sign, not_a_sign, unreadable, cancellation).
"""
import argparse
import csv
import html
import json
import os
import sys
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

TRACK_GAP_S = 0.6     # a sign is followed frame to frame (eval runs at 5 fps)
TRACK_MOVE = 0.75     # max centre miss from the predicted position, in box sizes (min MIN_MOVE_PX)
MIN_MOVE_PX = 20.0
FIRST_MOVE = 1.5      # the gate before a track has a velocity (its 2nd reading)
MAX_GROWTH = 1.6      # a sign's box grows or shrinks less than this between readings 0.2-0.6 s apart
SPEEDISH = ("maximum_speed", "variable_display", "cancellation", "zone")
MAX_THUMBS = 8


def crop_path(eval_dir: Path, row: dict) -> Path:
  """The eval's crop of a reading. Its name rounds the confidence from the float, readings.csv from 3 decimals, so
  the two can differ in the last digit: then the frame's crop with the nearest confidence in the same folder."""
  folder = eval_dir / "crops" / (row["class"].replace(":", "_") if row["sure"] == "1" else "_unsure")
  stem = f"{row['segment']}_{float(row['t_s']):06.1f}_"
  path = folder / f"{stem}{float(row['confidence']):.2f}.jpg"
  if path.is_file():
    return path
  near = []
  for other in folder.glob(f"{stem}*.jpg"):
    try:
      near.append((abs(float(other.stem.rsplit("_", 1)[1]) - float(row["confidence"])), other))
    except ValueError:
      continue
  return min(near)[1] if near else path


_colour = None


def frame_colour(path: Path) -> str:
  """vision.sign_colour of a crop file ('red', 'blue', 'green', 'yellow', 'neutral'); '' without pillow/numpy or the
  file. The device rejects speed readings of blue, green and yellow signs the same way."""
  global _colour
  if _colour is None:
    try:
      import numpy as np
      from PIL import Image
      sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
      from openpilot.sunnypilot.speed_limits import vision

      def _colour(p: Path) -> str:
        rgb = np.asarray(Image.open(p).convert("RGB")).transpose(2, 0, 1).copy()
        return vision.sign_colour(vision.resize(rgb, vision.CLASSIFIER_SIZE, vision.CLASSIFIER_SIZE))
    except ImportError:
      _colour = False
  if not _colour or not path.is_file():
    return ""
  try:
    return _colour(path)
  except OSError:
    return ""


NOT_SPEED_COLOURS = ("blue", "green", "yellow")


def colours_clash(a: str, b: str) -> bool:
  """Two frames can't be the same sign: one is red (a limit) and the other blue/green/yellow, or two different of
  those. 'neutral' and '' (unknown) match anything."""
  sure = ("red", *NOT_SPEED_COLOURS)
  return a in sure and b in sure and a != b


def box(row: dict) -> tuple[float, float, float, float]:
  return tuple(float(row[k]) for k in ("x1", "y1", "x2", "y2"))


def build(eval_dir: Path, set_dir: Path, all_tracks: bool, colours: bool = True, keep_coloured: bool = False) -> None:
  with open(eval_dir / "readings.csv", newline="", encoding="utf-8") as f:
    rows = list(csv.DictReader(f))
  rows.sort(key=lambda r: (r["segment"].rsplit("--", 1)[0], int(r["segment"].rsplit("--", 1)[1]), float(r["t_s"])))
  tracks, open_tracks = [], []
  frames_rows: dict[tuple[str, str], list[dict]] = {}
  for r in rows:
    frames_rows.setdefault((r["segment"], r["t_s"]), []).append(r)
  for (segment, t_s), frame in frames_rows.items():  # in time order (rows are sorted)
    t = float(t_s)
    open_tracks = [k for k in open_tracks if k["segment"] == segment and t - k["last_t"] <= TRACK_GAP_S]
    dets = []
    for r in frame:
      x1, y1, x2, y2 = box(r)
      crop = crop_path(eval_dir, r)
      dets.append((r, (x1, y1, x2, y2), (x1 + x2) / 2, (y1 + y2) / 2, max(x2 - x1, y2 - y1), crop,
                   frame_colour(crop) if colours else ""))
    # one detection per track per frame: two signs side by side (a gantry, a truck limit next to a car limit) never
    # merge. Cheapest pairs first, against where the track should be now (constant velocity from its last two frames).
    pairs = []
    for i, (_, _, cx, cy, size, _, colour) in enumerate(dets):
      for k in open_tracks:
        if colours_clash(colour, k.get("colour", "")):
          continue
        dt = t - k["last_t"]
        px, py = k["cx"] + k["vx"] * dt, k["cy"] + k["vy"] * dt
        d = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5
        ratio = size / max(k["size"], 1.0)
        gate = TRACK_MOVE if len(k["frames"]) >= 2 else FIRST_MOVE  # no velocity yet after one frame: a looser gate
        if d <= max(MIN_MOVE_PX, gate * max(size, k["size"])) and 1 / MAX_GROWTH <= ratio <= MAX_GROWTH:
          pairs.append((d, i, k))
    pairs.sort(key=lambda p: p[0])
    assigned: dict[int, dict] = {}
    used: set[int] = set()
    for d, i, k in pairs:
      if i not in assigned and id(k) not in used:
        assigned[i] = k
        used.add(id(k))
    for i, (r, (x1, y1, x2, y2), cx, cy, size, crop, colour) in enumerate(dets):
      k = assigned.get(i)
      if k is None:
        k = {"segment": segment, "frames": [], "vx": 0.0, "vy": 0.0}
        tracks.append(k)
        open_tracks.append(k)
      else:
        dt = max(t - k["last_t"], 1e-3)
        k["vx"], k["vy"] = (cx - k["cx"]) / dt, (cy - k["cy"]) / dt
      k.update(last_t=t, cx=cx, cy=cy, size=size)
      if colour in ("red", *NOT_SPEED_COLOURS):
        k["colour"] = colour  # the last sure colour: the next frame must not clash with it
      k["frames"].append({"t_s": r["t_s"], "class": r["class"], "confidence": float(r["confidence"]), "sure": r["sure"],
                          "box": [round(v) for v in (x1, y1, x2, y2)], "size": size, "colour": colour,
                          "crop": str(crop.relative_to(eval_dir))})
  out, taken, coloured = [], {}, []
  for k in tracks:
    frames = k["frames"]
    classes = Counter(fr["class"] for fr in frames if fr["sure"] == "1")
    speedish = any(fr["class"].startswith(SPEEDISH) for fr in frames)
    if not (all_tracks or speedish or any(fr["sure"] == "0" for fr in frames) and len(frames) >= 2):
      continue
    if classes and set(classes) == {"not_a_sign"} and not all_tracks:
      continue
    track_id = f"{k['segment']}@{frames[0]['t_s']}"
    taken[track_id] = taken.get(track_id, 0) + 1
    if taken[track_id] > 1:  # two signs first seen in the same frame: the first keeps the plain id (labels made with it)
      track_id += f"#{taken[track_id]}"
    seen = Counter(fr["colour"] for fr in frames if fr["colour"] in ("red", *NOT_SPEED_COLOURS))
    colour, n = seen.most_common(1)[0] if seen else ("", 0)
    track = {"id": track_id, "segment": k["segment"], "t_s": frames[0]["t_s"], "colour": colour,
             "model": classes.most_common(1)[0][0] if classes else "(unsure)", "frames": frames}
    if colour in NOT_SPEED_COLOURS and n >= 0.6 * len(frames) and not keep_coloured:
      # blue (Taiwan's minimum speed, or an information sign), green or yellow: not a speed limit; kept apart
      coloured.append({**track, "suggested": "minimum_speed" if colour == "blue" and classes and
                       any(c.startswith(SPEEDISH) for c in classes) else "other_sign"})
      continue
    out.append(track)
  set_dir.mkdir(parents=True, exist_ok=True)
  (set_dir / "tracks.json").write_text(json.dumps(out), encoding="utf-8")
  (set_dir / "colour_excluded.json").write_text(json.dumps(coloured), encoding="utf-8")
  if coloured:
    print(f"{len(coloured)} blue/green/yellow tracks kept apart (colour_excluded.json): " +
          ", ".join(f"{c} {n}" for c, n in Counter(t["colour"] for t in coloured).most_common()))
  by_model = Counter(k["model"] for k in out)
  print(f"{len(rows)} readings -> {len(tracks)} tracks, {len(out)} to label ({sum(len(k['frames']) for k in out)} frames)")
  for name, n in by_model.most_common():
    print(f"  {n:5d}  model said {name}")


def load_labels(set_dir: Path) -> dict:
  try:
    return json.loads((set_dir / "labels.json").read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return {}


def save_labels(set_dir: Path, labels: dict) -> None:
  tmp = set_dir / "labels.json.tmp"
  tmp.write_text(json.dumps(labels, indent=0), encoding="utf-8")
  os.replace(tmp, set_dir / "labels.json")


PAGE = """<!doctype html><meta charset=utf-8><title>Taiwan sign labels</title>
<style>body{font:14px system-ui;margin:16px;background:#14181f;color:#e6e9ef}img{height:150px;margin:2px;image-rendering:auto;
border:1px solid #333}#big img{height:260px}.k{display:inline-block;border:1px solid #556;border-radius:4px;padding:1px 6px;
margin:2px}#e.on{background:#c60;color:#fff}#msg{color:#9ab}</style>
<div id=top></div><div id=big></div><div id=strip></div>
<p>Speed: <span class=k>2</span>-<span class=k>9</span> = 20-90, <span class=k>0</span> = 100, <span class=k>1</span> = 110.
<span class=k id=e>E</span> electronic/LED next. <span class=k>C</span> end of limit, <span class=k>O</span> other sign,
<span class=k>N</span> not a sign, <span class=k>U</span> unreadable, <span class=k>S</span> skip, <span class=k>Backspace</span> back.</p>
<p id=msg></p>
<script>
let tracks=[],labels={},i=0,led=false;
const V={'2':20,'3':30,'4':40,'5':50,'6':60,'7':70,'8':80,'9':90,'0':100,'1':110};
const L={c:'cancellation',o:'other_sign',n:'not_a_sign',u:'unreadable',s:'skip'};
function img(p){return '<img src="/img?p='+encodeURIComponent(p)+'">'}
function show(){while(i<tracks.length&&labels[tracks[i].id]!==undefined&&!window.revisit)i++;window.revisit=false;
 const done=Object.keys(labels).length;if(i>=tracks.length){document.getElementById('top').textContent='All '+tracks.length+' tracks labelled. Run export.';return}
 const k=tracks[i],fr=k.frames.slice().sort((a,b)=>b.size-a.size);
 document.getElementById('top').textContent=(i+1)+' / '+tracks.length+'  ('+done+' labelled)  model: '+k.model+'  frames: '+k.frames.length+(k.colour?'  colour: '+k.colour:'')+(labels[k.id]?'  current: '+labels[k.id]:'');
 document.getElementById('big').innerHTML=img(fr[0].crop);
 const step=Math.max(1,Math.floor(k.frames.length/8));let s='';for(let j=0;j<k.frames.length&&j/step<8;j+=step)s+=img(k.frames[j].crop);
 document.getElementById('strip').innerHTML=s;document.getElementById('e').className='k'+(led?' on':'')}
async function put(label){const k=tracks[i];labels[k.id]=label;led=false;
 const r=await fetch('/label',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:k.id,label})});
 document.getElementById('msg').textContent=r.ok?'saved '+label:'save failed';i++;show()}
document.addEventListener('keydown',e=>{const key=e.key.toLowerCase();
 if(key==='e'){led=!led;show();return}
 if(key==='backspace'){e.preventDefault();if(i>0){i--;window.revisit=true;show()}return}
 if(V[key])put((led?'variable_display:':'maximum_speed:')+V[key]);else if(L[key])put(L[key])});
Promise.all([fetch('/tracks').then(r=>r.json()),fetch('/labels').then(r=>r.json())]).then(([t,l])=>{tracks=t;labels=l;i=0;show()});
</script>"""


def serve(eval_dir: Path, set_dir: Path, port: int) -> None:
  tracks = (set_dir / "tracks.json").read_bytes()
  labels = load_labels(set_dir)
  ids = {k["id"] for k in json.loads(tracks)}
  crops_root = (eval_dir / "crops").resolve()

  class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
      pass

    def reply(self, code: int, body: bytes, ctype: str) -> None:
      self.send_response(code)
      self.send_header("Content-Type", ctype)
      self.send_header("Content-Length", str(len(body)))
      self.end_headers()
      self.wfile.write(body)

    def do_GET(self):
      url = urlparse(self.path)
      if url.path == "/":
        return self.reply(200, PAGE.encode(), "text/html; charset=utf-8")
      if url.path == "/tracks":
        return self.reply(200, tracks, "application/json")
      if url.path == "/labels":
        return self.reply(200, json.dumps(labels).encode(), "application/json")
      if url.path == "/img":
        p = (eval_dir / parse_qs(url.query).get("p", [""])[0]).resolve()
        if p.is_relative_to(crops_root) and p.is_file():
          return self.reply(200, p.read_bytes(), "image/jpeg")
      self.reply(404, html.escape("not found").encode(), "text/plain")

    def do_POST(self):
      if self.path != "/label":
        return self.reply(404, b"", "text/plain")
      try:
        n = int(self.headers.get("Content-Length", "0"))
        if not 0 < n <= 4096:
          raise ValueError
        body = json.loads(self.rfile.read(n))
        if body["id"] not in ids or not isinstance(body["label"], str) or len(body["label"]) > 40:
          raise ValueError
      except (ValueError, KeyError, TypeError):
        return self.reply(400, b"bad request", "text/plain")
      labels[body["id"]] = body["label"]
      save_labels(set_dir, labels)
      self.reply(200, b"ok", "text/plain")

  server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
  print(f"open http://127.0.0.1:{port}  ({len(labels)} of {len(ids)} labelled; Ctrl+C to stop)")
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass


def export(eval_dir: Path, set_dir: Path) -> None:
  tracks = json.loads((set_dir / "tracks.json").read_text(encoding="utf-8"))
  labels = load_labels(set_dir)
  counts, frames = Counter(), 0
  with open(set_dir / "dataset.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["crop", "segment", "t_s", "x1", "y1", "x2", "y2", "label", "model_class", "track"])
    for k in tracks:
      label = labels.get(k["id"])
      if label in (None, "skip"):
        continue
      counts[label] += 1
      for fr in k["frames"]:
        w.writerow([fr["crop"], k["segment"], fr["t_s"], *fr["box"], label, fr["class"], k["id"]])
        frames += 1
  summary = f"{sum(counts.values())} labelled tracks, {frames} frames\n" + \
            "".join(f"  {n:5d}  {name}\n" for name, n in counts.most_common())
  (set_dir / "summary.txt").write_text(summary, encoding="utf-8")
  print(summary)


def main() -> None:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("command", choices=("build", "label", "export"))
  ap.add_argument("--eval", required=True, type=Path, help="speed_limits_eval.py --out directory")
  ap.add_argument("--set", required=True, type=Path, help="training-set directory")
  ap.add_argument("--port", type=int, default=8765)
  ap.add_argument("--all", action="store_true", help="build: also tracks the model called not_a_sign")
  ap.add_argument("--no-colour", action="store_true", help="build: no colour check of the crops (needs pillow, numpy)")
  ap.add_argument("--keep-coloured", action="store_true", help="build: label blue/green/yellow tracks too")
  a = ap.parse_args()
  if not (a.eval / "readings.csv").is_file():
    sys.exit(f"{a.eval / 'readings.csv'} not found")
  if a.command == "build":
    build(a.eval, a.set, a.all, not a.no_colour, a.keep_coloured)
  elif a.command == "label":
    serve(a.eval, a.set, a.port)
  else:
    export(a.eval, a.set)


if __name__ == "__main__":
  main()
