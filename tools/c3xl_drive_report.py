#!/usr/bin/env python3
"""snjvirtual/sunnypilot: what happened on a drive, from its logs. Navigation, map, lead cars, low-speed steering.

  cd /data/openpilot && PYTHONPATH=/data/openpilot nice -n 15 <openpilot python> \
      tools/c3xl_drive_report.py [ROUTE_ID|latest] [--max-segments N] [--json out.json]

Reads the rlogs in /data/media/0/realdata (ROUTE_ID is the first two parts of a segment folder, e.g. 00000187--443246a1d9).
Every section is independent: one that fails says so and the others still run. No secrets are printed (positions are rounded).
"""
import argparse
import json
import math
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path("/data/media/0/realdata")
WATCH = ("navd", "mapbox_map", "nav_local", "mapbox_speed", "sourcelogd", "speedcamd", "speedcam_updater", "ui", "pandad",
         "modeld", "plannerd", "radard", "controlsd", "selfdrived", "locationd", "loggerd", "encoderd", "camerad", "pigeond")


def haversine(a, b) -> float:
  (la1, lo1), (la2, lo2) = a, b
  p1, p2 = math.radians(la1), math.radians(la2)
  h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
  return 12_742_000 * math.asin(math.sqrt(h))


def g(obj, name, default=None):
  try:
    return getattr(obj, name)
  except Exception:
    return default


def route_length(coords) -> float:
  return sum(haversine(a, b) for a, b in zip(coords[:-1], coords[1:], strict=False))


class Analysis:
  """Feed it log events in time order (anything with which(), logMonoTime and the cereal fields)."""

  def __init__(self):
    self.t0 = self.t1 = None
    self.car = []      # (t, v, steer_deg, left_blinker, right_blinker, brake)
    self.gps = []      # (t, lat, lon, speed, has_fix, accuracy)
    self.nav = []      # (t, dist_remaining, time_remaining, maneuver_dist, modifier, primary_text)
    self.routes = []   # (t, [(lat, lon)...])
    self.pids = {}     # process -> set of pids, and not-running counts
    self.down = Counter()
    self.logs = Counter()
    self.log_first = {}
    self.leads = []    # (t, one(present,d,y,v,radar), two(...))
    self.lane = []     # (t, left prob, right prob, left y0, right y0, outer left prob, outer right prob)
    self.speedlimit = []  # (t, resolved kph, source text)
    self.errors = []
    self.nav_status_seen = set()

  def add(self, evt) -> None:
    t = evt.logMonoTime / 1e9
    self.t0 = t if self.t0 is None else self.t0
    self.t1 = t
    try:
      w = evt.which()
      self._add(w, evt, t)
    except Exception as e:  # never stop for one odd message
      self.errors.append(f"{type(e).__name__}: {e}"[:120])

  def _add(self, w, evt, t) -> None:
    if w == "carState":
      c = evt.carState
      self.car.append((t, c.vEgo, g(c, "steeringAngleDeg", 0.0), bool(g(c, "leftBlinker", False)), bool(g(c, "rightBlinker", False)),
                       bool(g(c, "brakePressed", False))))
    elif w in ("gpsLocationExternal", "gpsLocation"):
      s = getattr(evt, w)
      self.gps.append((t, s.latitude, s.longitude, s.speed, bool(g(s, "hasFix", True)), g(s, "horizontalAccuracy", 0.0)))
    elif w == "navInstruction":
      n = evt.navInstruction
      self.nav.append((t, n.distanceRemaining, n.timeRemaining, g(n, "maneuverDistance", 0.0), g(n, "maneuverModifier", ""),
                       g(n, "maneuverPrimaryText", "")))
    elif w == "navRoute":
      self.routes.append((t, [(c.latitude, c.longitude) for c in evt.navRoute.coordinates]))
    elif w == "managerState":
      for p in evt.managerState.processes:
        if p.name in WATCH:
          self.pids.setdefault(p.name, set()).add(p.pid)
          if not p.running and p.shouldBeRunning:
            self.down[p.name] += 1
    elif w == "logMessage":
      try:
        m = json.loads(evt.logMessage)
      except ValueError:
        return
      if not isinstance(m, dict):
        return
      level = m.get("levelnum", m.get("level"))
      if isinstance(level, str):
        level = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}.get(level.upper(), 0)
      if isinstance(level, int) and level >= 30:
        text = str(m.get("msg") or m.get("message") or "")[:100]
        ctx = m.get("ctx") if isinstance(m.get("ctx"), dict) else {}
        key = (str(ctx.get("daemon") or m.get("name") or m.get("process") or ""), text)
        self.logs[key] += 1
        self.log_first.setdefault(key, t)
    elif w == "radarState":
      r = evt.radarState
      def pack(ld):
        # this build's lead has `present` (older ones `status`)
        return (bool(g(ld, "present", g(ld, "status", False))), ld.dRel, ld.yRel, ld.vLead, bool(g(ld, "radar", False)))
      self.leads.append((t, pack(r.leadOne), pack(r.leadTwo)))
    elif w == "modelV2":
      m = evt.modelV2
      lines, probs = m.laneLines, list(m.laneLineProbs)
      if len(lines) == 4 and len(probs) == 4 and len(lines[1].y) and len(lines[2].y):
        self.lane.append((t, probs[1], probs[2], lines[1].y[0], lines[2].y[0], probs[0], probs[3]))
    elif w == "longitudinalPlanSP":
      p = evt.longitudinalPlanSP
      sl = g(p, "speedLimit")
      res = g(sl, "resolver") if sl is not None else None
      if res is not None:
        self.speedlimit.append((t, g(res, "speedLimit", 0.0) * 3.6, str(g(res, "source", ""))))

  # ---- sections -------------------------------------------------------------------------------------------------
  def gps_at(self, t):
    best = None
    for s in self.gps:
      if best is None or abs(s[0] - t) < abs(best[0] - t):
        best = s
    return best if best and abs(best[0] - t) < 5 else None

  def overview(self) -> dict:
    out = {"seconds": round((self.t1 or 0) - (self.t0 or 0)), "car_msgs": len(self.car), "gps_msgs": len(self.gps)}
    if len(self.car) > 1:
      dist = sum((b[0] - a[0]) * a[1] for a, b in zip(self.car[:-1], self.car[1:], strict=False) if b[0] - a[0] < 2)
      out.update(odometer_km=round(dist / 1000, 2), max_kph=round(max(c[1] for c in self.car) * 3.6),
                 stopped_pct=round(100 * sum(1 for c in self.car if c[1] < 0.3) / len(self.car)))
    if self.gps:
      fixes = [s for s in self.gps if s[4]]
      out.update(gps_fix_pct=round(100 * len(fixes) / len(self.gps)),
                 gps_accuracy_m_median=round(sorted(s[5] for s in fixes)[len(fixes) // 2], 1) if fixes else None)
      if len(fixes) > 1:
        out["gps_track_km"] = round(sum(haversine((a[1], a[2]), (b[1], b[2])) for a, b in zip(fixes[:-1], fixes[1:], strict=False)
                                        if b[0] - a[0] < 5) / 1000, 2)
    return out

  def navigation(self) -> dict:
    out = {"route_messages": len(self.routes), "instruction_messages": len(self.nav)}
    if self.routes:
      lens = [route_length(c) for _, c in self.routes if len(c) > 1]
      distinct = {(c[0], c[-1], len(c)) for _, c in self.routes if c}
      first_gps = self.gps_at(self.routes[0][0])
      last = self.routes[-1][1]
      out.update(distinct_routes=len(distinct), route_km_first=round(lens[0] / 1000, 2) if lens else None,
                 route_km_last=round(lens[-1] / 1000, 2) if lens else None,
                 route_start_vs_car_m=round(haversine(self.routes[0][1][0], (first_gps[1], first_gps[2]))) if first_gps and self.routes[0][1] else None,
                 destination=[round(last[-1][0], 4), round(last[-1][1], 4)] if last else None)
      end_gps = self.gps[-1] if self.gps else None
      if end_gps and last:
        out["car_to_destination_m_at_end"] = round(haversine((end_gps[1], end_gps[2]), last[-1]))
    if self.nav:
      rem = [n[1] for n in self.nav]
      rises = sum(1 for a, b in zip(rem[:-1], rem[1:], strict=False) if b > a + 30)
      out.update(first_distance_remaining_km=round(rem[0] / 1000, 2), last_distance_remaining_km=round(rem[-1] / 1000, 2),
                 first_time_remaining_min=round(self.nav[0][2] / 60, 1), last_time_remaining_min=round(self.nav[-1][2] / 60, 1),
                 distance_remaining_jumps_up=rises, maneuver_texts=len({n[5] for n in self.nav}))
      # promised vs real: remaining distance should fall as fast as the car drives
      span = self.nav[-1][0] - self.nav[0][0]
      if span > 60 and len(self.car) > 1:
        driven = sum((b[0] - a[0]) * a[1] for a, b in zip(self.car[:-1], self.car[1:], strict=False)
                     if self.nav[0][0] <= a[0] <= self.nav[-1][0] and b[0] - a[0] < 2)
        out.update(driven_km_while_routing=round(driven / 1000, 2),
                   remaining_fell_km=round((rem[0] - rem[-1]) / 1000, 2))
      out["seconds_with_instruction"] = round(len(self.nav) / max(1.0, len(self.nav) / max(1.0, self.nav[-1][0] - self.nav[0][0])))
    return out

  @staticmethod
  def distance_to_polyline(point, poly) -> float:
    """Metres from `point` (lat, lon) to the closest part of the polyline (local flat-earth projection)."""
    if not poly:
      return float("inf")
    lat0 = math.radians(point[0])
    kx, ky = 111_320 * math.cos(lat0), 111_320

    def xy(p):
      return ((p[1] - point[1]) * kx, (p[0] - point[0]) * ky)
    best = float("inf")
    pts = [xy(p) for p in poly]
    for (x1, y1), (x2, y2) in zip(pts[:-1], pts[1:], strict=False):
      dx, dy = x2 - x1, y2 - y1
      seg = dx * dx + dy * dy
      u = 0.0 if seg == 0 else max(0.0, min(1.0, -(x1 * dx + y1 * dy) / seg))
      best = min(best, math.hypot(x1 + u * dx, y1 + u * dy))
    return best

  def reroutes(self, show: int = 14) -> dict:
    """Every time a new route was calculated: how long after the previous one, how far the car was from the previous route then
    (upstream reroutes after 25 m for 4 s), and how the length changed. Tells GPS noise and a really wrong way apart."""
    distinct = []
    for t, c in self.routes:
      if len(c) < 2:
        continue
      key = (round(c[0][0], 5), round(c[0][1], 5), len(c))
      if not distinct or distinct[-1][0] != key:
        distinct.append((key, t, c))
    rows = []
    for (_, t0, c0), (_, t1, c1) in zip(distinct[:-1], distinct[1:], strict=False):
      off = self.distance_to_polyline(c1[0], c0)  # where the car was when the new route started, vs the old route
      rows.append({"t_s": round(t1 - (self.t0 or 0)), "since_previous_s": round(t1 - t0), "car_off_previous_route_m": round(off),
                   "km_before": round(route_length(c0) / 1000, 1), "km_after": round(route_length(c1) / 1000, 1), **self.at(t1)})
    offs = sorted(r["car_off_previous_route_m"] for r in rows)
    out = {"routes": len(distinct), "reroutes": len(rows)}
    if rows:
      out.update(median_off_route_m=offs[len(offs) // 2], over_25m=sum(1 for o in offs if o > 25), over_100m=sum(1 for o in offs if o > 100),
                 median_gap_s=sorted(r["since_previous_s"] for r in rows)[len(rows) // 2], first=rows[:show], last=rows[-5:])
    return out

  def timeline(self, every: float = 120.0) -> list:
    """What the screen showed over the drive: remaining distance/time, the next maneuver, the car's position and speed."""
    out, nxt = [], None
    for t, rem, tim, mdist, mod, text in self.nav:
      if nxt is not None and t < nxt:
        continue
      nxt = t + every
      speed = min(self.car, key=lambda c: abs(c[0] - t))[1] * 3.6 if self.car else None
      out.append({**self.at(t), "remaining_km": round(rem / 1000, 1), "remaining_min": round(tim / 60), "next_m": round(mdist),
                  "next": f"{mod} {text}".strip()[:40], "kph": None if speed is None else round(speed)})
    return out

  def processes(self) -> dict:
    return {name: {"pids_seen": len(pids), "restarts": max(0, len(pids) - 1), "not_running_samples": self.down.get(name, 0)}
            for name, pids in sorted(self.pids.items()) if len(pids) > 1 or self.down.get(name)} or {"all_stable": True}

  def log_problems(self, top: int = 15) -> list:
    return [{"count": n, "daemon": k[0], "message": k[1], "first_s": round(self.log_first[k] - (self.t0 or 0))}
            for k, n in self.logs.most_common(top)]

  def leads_summary(self) -> dict:
    if not self.leads:
      return {}
    n = len(self.leads)
    one = sum(1 for _, a, _ in self.leads if a[0])
    two = sum(1 for _, _, b in self.leads if b[0])
    both = [(t, a, b) for t, a, b in self.leads if a[0] and b[0]]
    dup = [x for x in both if abs(x[1][1] - x[2][1]) < 3.0 and abs(x[1][2] - x[2][2]) < 1.5]
    # stretches with both leads for more than 2 s
    spans, start = [], None
    for t, a, b in self.leads:
      if a[0] and b[0]:
        start = t if start is None else start
      elif start is not None:
        if t - start > 2:
          spans.append(start)
        start = None
    return {"frames": n, "lead_one_pct": round(100 * one / n), "lead_two_pct": round(100 * two / n), "both_pct": round(100 * len(both) / n),
            "both_but_look_like_one_car_pct": round(100 * len(dup) / n),
            "both_from_radar_pct": round(100 * sum(1 for _, a, b in both if a[4] and b[4]) / max(1, n)),
            "both_for_over_2s": len(spans),
            "examples": [self.at(t) for t in spans[:5]]}

  def at(self, t) -> dict:
    g_ = self.gps_at(t)
    return {"t_s": round(t - (self.t0 or 0)), "lat": round(g_[1], 4) if g_ else None, "lon": round(g_[2], 4) if g_ else None}

  def low_speed_steering(self, max_events: int = 12) -> list:
    """Creeping or waiting (< 5 m/s) behind a lead with the steering turned: where, which way, the blinker, what navigation said."""
    events = []
    lead_by_time = {round(t): a for t, a, _ in self.leads}
    nav_by_time = {round(n[0]): n for n in self.nav}
    run = None
    for t, v, steer, lb, rb, _brake in self.car:
      a = lead_by_time.get(round(t))
      cond = v < 5.0 and a is not None and a[0] and a[1] < 25 and abs(steer) > 6
      if cond:
        run = run or [t, t, steer, lb, rb, v, a[1]]
        run[1], run[2] = t, steer if abs(steer) > abs(run[2]) else run[2]
        run[3], run[4] = run[3] or lb, run[4] or rb
      elif run is not None:
        if run[1] - run[0] > 1.5:
          n = nav_by_time.get(round(run[0]))
          gp = self.at(run[0])
          events.append({**gp, "seconds": round(run[1] - run[0], 1), "max_steer_deg": round(run[2], 1),
                         "toward": "left" if run[2] > 0 else "right", "left_blinker": run[3], "right_blinker": run[4],
                         "speed_kph": round(run[5] * 3.6), "lead_dRel_m": round(run[6], 1),
                         "nav_next": f"{n[4]} in {round(n[3])} m" if n else None, "lane_at_start": self.lane_near(run[0])})
        run = None
    return events[:max_events]

  def lane_near(self, t) -> dict | None:
    best = None
    for s in self.lane:
      if best is None or abs(s[0] - t) < abs(best[0] - t):
        best = s
    if best is None or abs(best[0] - t) > 2:
      return None
    return {"left_line_prob": round(best[1], 2), "right_line_prob": round(best[2], 2), "left_edge_m": round(abs(best[3]), 2),
            "right_edge_m": round(abs(best[4]), 2), "outer_left_prob": round(best[5], 2), "outer_right_prob": round(best[6], 2)}

  def near_line_events(self, close_m: float = 1.1, max_events: int = 15) -> dict:
    """Waiting or creeping (< 8 m/s) with the car close to a lane line: the 'tried to cut the double line behind a lead' kind of event.
    A line distance is the model's lateral distance from the car centre to that line (a car is about 1.8 m wide)."""
    lead_by_time = {round(t): a for t, a, _ in self.leads}
    nav_by_time = {round(n[0]): n for n in self.nav}
    lane_by_time = {round(s[0]): s for s in self.lane}
    events, run = [], None
    moving_rows = near_left = near_right = 0
    for t, v, steer, lb, rb, _brake in self.car:
      lane = lane_by_time.get(round(t))
      if lane is None:
        continue
      left, right = abs(lane[3]), abs(lane[4])
      if v > 8:
        moving_rows += 1
        near_left += left < close_m
        near_right += right < close_m
      a = lead_by_time.get(round(t))
      side = "left" if left < close_m else ("right" if right < close_m else None)
      if v < 8 and side and a is not None and a[0]:
        if run is None or run["side"] != side:
          run = {"t0": t, "t1": t, "side": side, "min_m": min(left, right), "steer": steer, "lb": lb, "rb": rb, "v": v, "d": a[1], "prob": lane[1]}
          events.append(run)
        run["t1"] = t
        run["min_m"] = min(run["min_m"], left, right)
        run["lb"], run["rb"] = run["lb"] or lb, run["rb"] or rb
      else:
        run = None
    out = []
    for e in events:
      if e["t1"] - e["t0"] < 1.5:
        continue
      n = nav_by_time.get(round(e["t0"]))
      out.append({**self.at(e["t0"]), "seconds": round(e["t1"] - e["t0"], 1), "toward": e["side"], "closest_to_line_m": round(e["min_m"], 2),
                  "speed_kph": round(e["v"] * 3.6), "lead_dRel_m": round(e["d"], 1), "left_blinker": e["lb"], "right_blinker": e["rb"],
                  "nav_next": f"{n[4]} in {round(n[3])} m" if n else None, "line_prob_at_start": round(e["prob"], 2)})
    return {"moving_close_to_left_line_pct": round(100 * near_left / max(1, moving_rows), 1),
            "moving_close_to_right_line_pct": round(100 * near_right / max(1, moving_rows), 1), "events": out[:max_events]}

  def lane_summary(self) -> dict:
    if not self.lane:
      return {}
    moving = {round(c[0]) for c in self.car if c[1] > 8}
    rows = [s for s in self.lane if round(s[0]) in moving]
    if not rows:
      return {}
    off = [(abs(s[3]) - abs(s[4])) / 2 for s in rows]  # + : closer to the right line
    weak_left = sum(1 for s in rows if s[1] < 0.3)
    return {"samples_moving": len(rows), "left_line_weak_pct": round(100 * weak_left / len(rows)),
            "median_offset_m": round(sorted(off)[len(off) // 2], 2), "offset_p10_p90_m": [round(sorted(off)[len(off) // 10], 2),
                                                                                         round(sorted(off)[9 * len(off) // 10], 2)],
            "lane_width_median_m": round(sorted(abs(s[3]) + abs(s[4]) for s in rows)[len(rows) // 2], 2)}

  def speed_limits(self) -> dict:
    if not self.speedlimit:
      return {}
    srcs = Counter(s[2] for s in self.speedlimit)
    have = sum(1 for s in self.speedlimit if s[1] > 0)
    return {"samples": len(self.speedlimit), "with_a_limit_pct": round(100 * have / len(self.speedlimit)), "sources": dict(srcs)}

  def report(self) -> dict:
    out = {}
    for name, fn in (("overview", self.overview), ("navigation", self.navigation), ("reroutes", self.reroutes),
                     ("timeline", self.timeline), ("processes", self.processes),
                     ("log_problems", self.log_problems), ("leads", self.leads_summary), ("lane", self.lane_summary),
                     ("low_speed_steering", self.low_speed_steering), ("near_line_events", self.near_line_events), ("speed_limits", self.speed_limits)):
      try:
        out[name] = fn()
      except Exception as e:
        out[name] = {"section_failed": f"{type(e).__name__}: {e}"[:160]}
    out["unreadable_messages"] = len(self.errors)
    if self.errors:
      out["unreadable_examples"] = sorted(set(self.errors))[:3]
    return out


def segments_of(route: str, root: Path = ROOT) -> list[Path]:
  segs = [d for d in os.listdir(root) if d.startswith(route + "--") and (root / d / "rlog.zst").exists()
          or d.startswith(route + "--") and (root / d / "rlog").exists()]
  return sorted((root / d for d in segs), key=lambda p: int(p.name.rsplit("--", 1)[1]))


def latest_route(root: Path = ROOT) -> str | None:
  routes = {}
  for d in os.listdir(root):
    parts = d.split("--")
    if len(parts) == 3 and (root / d / "rlog.zst").exists():
      routes[parts[0] + "--" + parts[1]] = max(routes.get(parts[0] + "--" + parts[1], 0.0), (root / d).stat().st_mtime)
  return max(routes, key=routes.get) if routes else None


def main() -> int:
  ap = argparse.ArgumentParser()
  ap.add_argument("route", nargs="?", default="latest")
  ap.add_argument("--max-segments", type=int, default=0)
  ap.add_argument("--json", default="")
  a = ap.parse_args()
  from openpilot.tools.lib.logreader import LogReader
  route = latest_route() if a.route == "latest" else a.route
  if not route:
    print("no drive found")
    return 1
  segs = segments_of(route)
  if a.max_segments:
    segs = segs[: a.max_segments]
  print(f"route {route}: {len(segs)} segments")
  an = Analysis()
  for s in segs:
    path = s / "rlog.zst" if (s / "rlog.zst").exists() else s / "rlog"
    try:
      for evt in LogReader(str(path)):
        an.add(evt)
    except Exception as e:
      print(f"  {s.name}: unreadable ({type(e).__name__}: {str(e)[:80]})")
  rep = an.report()
  text = json.dumps(rep, indent=1, default=str)
  print(text)
  if a.json:
    Path(a.json).write_text(text)
  return 0


if __name__ == "__main__":
  sys.exit(main())
