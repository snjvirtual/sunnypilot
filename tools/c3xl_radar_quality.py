#!/usr/bin/env python3
"""snjvirtual/sp: the radar tracks' quality fields and the consistency check, measured on recorded drives (nothing is changed).

  PYTHONPATH=. python tools/c3xl_radar_quality.py DIR_OR_RLOG [...] [--json out.json]

DIR is any folder with rlog / rlog.zst / rlog.bz2 files below it (e.g. the copied realdata folder). The tracks are decoded from the
raw CAN in the log, so drives recorded before the fields existed, or with the tracks switched off, work too. Prints:
  * TRACK_QUALITY, AGE and COAST_AGE for tracks that agree with their own sideways speed, tracks that don't, and coasted ones:
    a field is only worth filtering on when these groups differ;
  * the radar's MOTION_STATE against the speed over the ground (is its "oncoming" right?);
  * the sideways mismatch in m/s, to set track_filter.MAX_MISMATCH from;
  * the same mismatch by distance, by MOTION_STATE and by sideways speed: a limit that drops far or crossing objects more often than
    others would hide real traffic;
  * how often radar anticipation's caution would start as it is, and with the cut-in test skipping the inconsistent tracks, and when: every event with its
    log and the seconds into its video, so it can be watched.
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
from openpilot.sunnypilot.anticipation.track_filter import MAX_MISMATCH
from opendbc.sunnypilot.car.hyundai.radar_tracks_canfd import CanFdRadarTracks

MOTION = ("unknown", "stationary", "moving", "stopped", "oncoming")
ONCOMING_V, STOPPED_V = -2.0, 1.5  # m/s over the ground, as sunnypilot/c3xl/object_view.py
DISTANCE_M, SIDEWAYS_MPS = (20, 50, 100), (0.5, 2.0)  # upper edges of the groups
SAME_EVENT_S = 1.0  # cautions of the two runs this close are the same event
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


def bucket(x: float, edges, unit: str) -> str:
  low = 0
  for edge in edges:
    if x < edge:
      return f"{low}-{edge} {unit}"
    low = edge
  return f"{low}+ {unit}"


def compare_events(now: list[dict], filtered: list[dict]) -> list[dict]:
  """The two runs' caution periods side by side: seen by both, or by one of them only."""
  out = []
  unmatched = list(filtered)
  for e in now:
    same = [f for f in filtered if f["start"] < e["end"] + SAME_EVENT_S and e["start"] < f["end"] + SAME_EVENT_S]
    unmatched = [f for f in unmatched if f not in same]
    out.append({**e, "seen": "both" if same else "only without the filter"})
    if same:
      out[-1]["filtered_starts_later_s"] = round(same[0]["start"] - e["start"], 2)
  out += [{**f, "seen": "only with the filter"} for f in unmatched]
  return sorted(out, key=lambda e: e["start"])


class Analysis:
  def __init__(self):
    self.fields = defaultdict(lambda: defaultdict(Counter))  # field -> group -> value counts
    self.motion = Counter()       # (MOTION_STATE, speed class)
    self.mismatch: list[float] = []
    self.mismatch_by = defaultdict(lambda: defaultdict(list))  # breakdown -> group -> m/s
    self.events: list[dict] = []
    self.cycles = self.points = 0
    self.moving_s = 0.0
    self.starts = {"now": Counter(), "filtered": Counter()}
    self.filter_failed = False
    self.CP = None  # kept between logs: carParams is only logged every 50 s

  def segment(self, events, name: str = "") -> None:
    """One log. Each starts fresh: consecutive files may not be consecutive in time."""
    reader = provider = None
    if self.CP is not None:
      reader, provider = CanFdRadarTracks(self.CP), Provider(self.CP, None)
    sm = Replay()
    last = {"now": False, "filtered": False}
    first_model_t = last_model_t = None
    periods: dict[str, list[dict]] = {"now": [], "filtered": []}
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
        if which == "modelV2" and first_model_t is None:
          first_model_t = evt.logMonoTime
        if which == "modelV2" and provider is not None and "radarTracks" in sm and all(s in sm for s in NEEDED):
          v_ego = sm["carState"].vEgo
          provider.update(sm, v_ego, VALUES)
          self.filter_failed |= provider.filter_failed
          self._points(sm, provider, v_ego)
          if v_ego > 1.0 and last_model_t is not None:
            self.moving_s += min((evt.logMonoTime - last_model_t) * 1e-9, 0.2)
          last_model_t = evt.logMonoTime
          t = round((evt.logMonoTime - first_model_t) * 1e-9, 2)
          for run, on, policy in (("now", provider.caution, provider.policy), ("filtered", provider.filtered_caution, provider.filtered_policy)):
            if on and not last[run]:
              self.starts[run][policy.reason] += 1
              periods[run].append({"log": name, "start": t, "end": t, "reason": policy.reason, "v_ego": round(v_ego, 1),
                                   **self._where(sm, policy)})
            elif on:
              periods[run][-1]["end"] = t
            last[run] = on
    self.events += compare_events(periods["now"], periods["filtered"])

  @staticmethod
  def _where(sm, policy) -> dict:
    """Where the vehicle behind a caution is, when the reason names one track."""
    oid = policy.cut_in_id if policy.cut_in_id >= 0 else policy.standing[0] if policy.standing else -1
    return next(({"distance": round(p.dRel, 1), "left": round(p.yRel, 1)} for p in sm["radarTracks"].points if int(p.trackId) == oid), {})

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
      if group in ("consistent", "inconsistent"):
        for by, key in (("distance", bucket(p.dRel, DISTANCE_M, "m")), ("motion_state", state),
                        ("sideways_speed", bucket(abs(p.deprecated.yvRel), SIDEWAYS_MPS, "m/s"))):
          self.mismatch_by[by][key].append(mismatch[oid])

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
    for by, groups in self.mismatch_by.items():
      out[f"mismatch_by_{by}"] = {g: {"n": len(v), "p50": round(float(np.median(v)), 3), "p95": round(float(np.percentile(v, 95)), 3),
                                      "rejected": round(float((np.array(v) > MAX_MISMATCH).mean()), 4)} for g, v in sorted(groups.items())}
    out["caution_starts"] = {k: dict(c) for k, c in self.starts.items()}
    if hours > 0:
      out["caution_starts_per_hour"] = {k: round(sum(c.values()) / hours, 1) for k, c in self.starts.items()}
    out["caution_events"] = self.events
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
      an.segment(LogReader(str(path)), path.parent.name)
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
