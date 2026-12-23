#!/usr/bin/env python3
"""snjvirtual/sp: the radar tracks' quality fields and the consistency check, measured on recorded drives (nothing is changed).

  PYTHONPATH=. python tools/c3xl_radar_quality.py DIR_OR_RLOG [...] [--json out.json]

DIR is any folder with rlog / rlog.zst / rlog.bz2 files below it (e.g. the copied realdata folder). The tracks are decoded from the
raw CAN in the log, so drives recorded before the fields existed, or with the tracks switched off, work too. Prints:
  * TRACK_QUALITY, AGE and COAST_AGE for tracks that agree with their own sideways speed, tracks that don't, and coasted ones:
    a field is only worth filtering on when these groups differ;
  * the radar's MOTION_STATE against the speed over the ground (is its "oncoming" right?);
  * the sideways mismatch in m/s, to set track_filter.MAX_MISMATCH from;
  * how often radar anticipation's caution would start as it is, and without the inconsistent tracks.
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from openpilot.sunnypilot.anticipation import settings
from openpilot.sunnypilot.anticipation.providers.radar import Provider
from opendbc.sunnypilot.car.hyundai.radar_tracks_canfd import CanFdRadarTracks

MOTION = ("unknown", "stationary", "moving", "stopped", "oncoming")
ONCOMING_V, STOPPED_V = -2.0, 1.5  # m/s over the ground, as sunnypilot/c3xl/object_view.py
PERCENTILES = (5, 25, 50, 75, 95)
NEEDED = ("modelV2", "radarState", "carState", "carControl")
VALUES = dict(settings.defaults(), radar_anticipation=True, radar_mode=settings.MODE_SHADOW)


class Replay(dict):
  """The latest message of each service, as the provider reads its SubMaster."""
  def __init__(self):
    super().__init__()
    self.logMonoTime = {"radarTracks": 0}


def speed_class(v: float) -> str:
  return "oncoming" if v < ONCOMING_V else "stopped" if abs(v) < STOPPED_V else "moving"


class Analysis:
  def __init__(self):
    self.fields = defaultdict(lambda: defaultdict(Counter))  # field -> group -> value counts
    self.motion = Counter()       # (MOTION_STATE, speed class)
    self.mismatch: list[float] = []
    self.cycles = self.points = 0
    self.moving_s = 0.0
    self.starts = {"now": Counter(), "filtered": Counter()}
    self.filter_failed = False
    self.CP = None  # kept between logs: carParams is only logged every 50 s

  def segment(self, events) -> None:
    """One log. Each starts fresh: consecutive files may not be consecutive in time."""
    reader = provider = None
    if self.CP is not None:
      reader, provider = CanFdRadarTracks(self.CP), Provider(self.CP, None)
    sm = Replay()
    last = {"now": False, "filtered": False}
    last_model_t = None
    for evt in events:
      which = evt.which()
      if which == "carParams" and reader is None:
        self.CP = evt.carParams
        reader, provider = CanFdRadarTracks(self.CP), Provider(self.CP, None)
      elif which == "can" and reader is not None:
        rd = reader.update([(evt.logMonoTime, [(c.address, c.dat, c.src) for c in evt.can])])
        if rd is not None and not rd.errors.canError:
          sm["radarTracks"] = SimpleNamespace(points=list(rd.points))
          sm.logMonoTime["radarTracks"] = evt.logMonoTime
      elif which in NEEDED:
        sm[which] = getattr(evt, which)
        sm.logMonoTime[which] = evt.logMonoTime
        if which == "modelV2" and provider is not None and "radarTracks" in sm and all(s in sm for s in NEEDED):
          v_ego = sm["carState"].vEgo
          provider.update(sm, v_ego, VALUES)
          self.filter_failed |= provider.filter_failed
          self._points(sm, provider, v_ego)
          if v_ego > 1.0 and last_model_t is not None:
            self.moving_s += min((evt.logMonoTime - last_model_t) * 1e-9, 0.2)
          last_model_t = evt.logMonoTime
          for name, on, reason in (("now", provider.caution, provider.policy.reason),
                                   ("filtered", provider.filtered_caution, provider.filtered_policy.reason)):
            if on and not last[name]:
              self.starts[name][reason] += 1
            last[name] = on

  def _points(self, sm, provider, v_ego: float) -> None:
    if provider.n_tracks == 0:  # none, or too old for the provider
      return
    self.cycles += 1
    mismatch = provider.filter.mismatch
    self.mismatch.extend(mismatch.values())
    for p in sm["radarTracks"].points:
      self.points += 1
      oid = int(p.trackId)
      group = ("coasted" if not p.deprecated.measured else "too new to judge" if oid not in mismatch else
               "inconsistent" if oid in provider.inconsistent else "consistent")
      for name in ("trackQuality", "age", "coastAge"):
        self.fields[name][group][int(getattr(p, name))] += 1
      state = MOTION[p.motionState] if p.motionState < len(MOTION) else str(p.motionState)
      self.motion[(state, speed_class(v_ego + p.vRel))] += 1

  def report(self) -> dict:
    hours = self.moving_s / 3600
    out: dict = {"radar_cycles": self.cycles, "points": self.points, "hours_moving": round(hours, 3), "filter_failed": self.filter_failed}
    for name, groups in self.fields.items():
      out[name] = {}
      for group, counts in groups.items():
        values = np.repeat(list(counts), list(counts.values()))
        out[name][group] = {"n": len(values), **{f"p{q}": float(np.percentile(values, q)) for q in PERCENTILES}}
    out["motion_state_vs_ground_speed"] = {f"{s} / {v}": n for (s, v), n in sorted(self.motion.items())}
    if self.mismatch:
      m = np.array(self.mismatch)
      out["mismatch_mps"] = {f"p{q}": round(float(np.percentile(m, q)), 3) for q in (50, 75, 90, 95, 99)}
      out["share_rejected_at_mps"] = {str(x): round(float((m > x).mean()), 4) for x in (0.5, 1.0, 1.5, 2.0, 3.0)}
    out["caution_starts"] = {k: dict(c) for k, c in self.starts.items()}
    if hours > 0:
      out["caution_starts_per_hour"] = {k: round(sum(c.values()) / hours, 1) for k, c in self.starts.items()}
    return out


def natural(p: Path) -> list:
  return [int(s) if s.isdigit() else s for s in re.split(r"(\d+)", str(p))]


def logs_in(paths) -> list[Path]:
  out: list[Path] = []
  for p in map(Path, paths):
    if p.is_dir():
      folders = {f.parent for f in p.rglob("rlog*")}
      # one log per segment folder, even when it holds the same log compressed and not
      out += [next(d / n for n in ("rlog.zst", "rlog.bz2", "rlog") if (d / n).exists())
              for d in folders if any((d / n).exists() for n in ("rlog.zst", "rlog.bz2", "rlog"))]
    else:
      out.append(p)
  return sorted(out, key=natural)


def main() -> int:
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("paths", nargs="+")
  ap.add_argument("--json", default="")
  a = ap.parse_args()
  from openpilot.tools.lib.logreader import LogReader
  logs = logs_in(a.paths)
  if not logs:
    print("no rlog found")
    return 1
  an = Analysis()
  unreadable = 0
  for i, path in enumerate(logs, 1):
    print(f"[{i}/{len(logs)}] {path.parent.name}/{path.name}", file=sys.stderr)
    try:
      an.segment(LogReader(str(path)))
    except Exception as e:
      unreadable += 1
      print(f"  stopped early: {type(e).__name__}: {str(e)[:100]}", file=sys.stderr)
  report = {"logs": len(logs), "logs_stopped_early": unreadable, **an.report()}
  text = json.dumps(report, indent=1)
  print(text)
  if a.json:
    Path(a.json).write_text(text)
  return 0


if __name__ == "__main__":
  sys.exit(main())
