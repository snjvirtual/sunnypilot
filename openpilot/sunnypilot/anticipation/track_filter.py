"""
snjvirtual/sp: consistency check of the radar tracks, shadow only (providers/radar.py logs the result, nothing acts on it).

The radar reports each track's sideways speed (yvRel) next to its position. For a real object the two agree: the reported
speed is the slope of the position. A track that hops between reflections, or whose slot was given to another object, has a
slope that doesn't match. So does a real, wide vehicle whose reflection wanders across its rear, so an inconsistent track must
never be dropped as an object: only its sideways motion is doubtful. Both values are relative to the car, so the car's own turning cancels out.

WINDOW_S and MAX_MISMATCH are starting values, not measured ones: tools/c3xl_radar_quality.py prints the distribution on
recorded drives to set them from.
"""
from collections import deque

WINDOW_S = 0.5        # s of positions the slope is taken over
MIN_SPAN_S = 0.24     # s: shorter histories are not judged (5 intervals of the 20 Hz radar, less timing jitter)
MIN_SAMPLES = 5
MAX_MISMATCH = 1.0    # m/s between the slope of yRel and the mean yvRel
MAX_GAP_S = 0.15      # a longer hole, or a jump of MAX_JUMP_M in distance, starts the history again (as in RadarPolicy)
MAX_JUMP_M = 4.0


class ConsistencyFilter:
  """update() once per radar message. mismatch: track id -> m/s, only for tracks with enough history."""
  def __init__(self):
    self.hist: dict[int, deque] = {}   # id -> (t, dRel, yRel, yvRel)
    self.mismatch: dict[int, float] = {}
    self.last_t: float | None = None

  def update(self, t: float, points) -> set[int]:
    """points: radarTracks.points; t: the time of that radar message. Returns the ids of the inconsistent tracks."""
    if t != self.last_t:  # the planner can see the same radar message twice
      self.last_t = t
      seen = set()
      for p in points:
        oid = int(p.trackId)
        seen.add(oid)
        h = self.hist.setdefault(oid, deque())
        if h and (not 0 < t - h[-1][0] <= MAX_GAP_S or abs(p.dRel - h[-1][1]) > MAX_JUMP_M):
          h.clear()
        # a coasted point is the radar's own prediction: it agrees with its speed by construction, so it proves nothing
        if p.deprecated.measured:
          h.append((t, p.dRel, p.yRel, p.deprecated.yvRel))
        while h and t - h[0][0] > WINDOW_S + 1e-3:
          h.popleft()
      for oid in list(self.hist):
        if oid not in seen:
          del self.hist[oid]
      self.mismatch = {oid: m for oid, h in self.hist.items() if (m := self._mismatch(h)) is not None}
    return {oid for oid, m in self.mismatch.items() if m > MAX_MISMATCH}

  @staticmethod
  def _mismatch(h) -> float | None:
    n = len(h)
    if n < MIN_SAMPLES or h[-1][0] - h[0][0] < MIN_SPAN_S:
      return None
    # least-squares slope over the window: one noisy end point doesn't decide it
    tm = sum(s[0] for s in h) / n
    ym = sum(s[2] for s in h) / n
    slope = sum((s[0] - tm) * (s[2] - ym) for s in h) / sum((s[0] - tm) ** 2 for s in h)
    return abs(slope - sum(s[3] for s in h) / n)
