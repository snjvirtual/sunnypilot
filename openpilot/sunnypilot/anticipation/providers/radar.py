"""
snjvirtual/sp: radar anticipation (snjvirtual radar research, PROPOSAL_radar_anticipation.md section 3).

From the radar tracks (radarTracks) and the driving model's lane lines, at the planner's 20 Hz:
  * caution, an acceleration cap of 0 held at least 1.5 s, when
      1. the car ahead of the lead brakes (< -1.5 m/s^2 over 0.5 s, held 0.3 s), or
      2. a vehicle nearer than the lead moves into our lane (strict sideways-motion test passing for 0.5 s), or
      3. a standing vehicle is in our lane 25-100 m ahead, seen for 1 s, and the camera or model agrees in any way
         (its lead near that distance, leadOne, or its plan slowing). Radar alone was right only 4 of 30 times in the
         shadow replay of the owner's drives, so it is never enough;
  * a stop-point speed cap behind that standing vehicle when the vehicle itself is confirmed: the model's lead
    probability above 0.3 near that distance, or leadOne within 3 m (the plan slowing alone is not enough). Bounded by
    limits.COMFORT_DECEL;
  * the cut-in safety exception (its own switch): a vehicle passing test 2 that is slower than us and within 0.8 s of
    time gap is handed to the planner as an extra lead.
The same tests also run with the cut-in test skipping the tracks whose sideways speed doesn't match their movement
(track_filter.py). Those tracks still count as standing or braking vehicles: on the owner's drives one of them was a bus
standing in our lane. That result is only logged (filteredCaution), in every mode.

It never brakes on radar alone: caution only stops acceleration, and the speed cap needs a second source.

The thresholds are the ones tested offline on the owner's 8 drives (fwd/policy.py, fwd/stops.py): caution was on 0.9 %
of driving and held back an accelerating car 0.1 % of the time. Lane offsets need real tracks with a sideways position:
with the camera's single cruise-control lead (yRel nan) nothing here fires.
"""
import math

import numpy as np

from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.anticipation import limits, settings
from openpilot.sunnypilot.anticipation.track_filter import ConsistencyFilter

RADAR_TO_CAMERA = 1.52
IN_LANE, OUT_LANE = 0.9, 1.3          # m from our lane centre: in lane / still near it
LANE_PROB = 0.3                       # both lane lines at least this sure, else no lane offsets
L2_DECEL, L2_HOLD, L2_WINDOW = -1.5, 6, 11     # car ahead of the lead: m/s^2, frames held, frames of the speed change
CUT_VLAT, CUT_OFF, CUT_X, CUT_TTE, CUT_HOLD = 0.3, 2.3, 50.0, 2.0, 10
CAUTION_MIN = 30                      # frames (1.5 s)
SAFETY_GAP = 0.8                      # s
HIST = 12                             # frames of history per track
STAND_V, STAND_MIN_X, STAND_MAX_X, STAND_FRAMES = 1.0, 25.0, 100.0, 20
CONFIRM_PROB, CONFIRM_LEAD_M = 0.3, 3.0
PLAN_STOP_V = 2.0                     # m/s at the end of the model's plan: it is stopping
PLAN_DECEL = -0.5                     # m/s^2, the model's desired acceleration: it is slowing (the proposal said < 0;
                                      # that is true of most light lifts off the gas, so a clear deceleration is asked)
LANE_JUMP, FREEZE_S = 0.5, 2.0        # our own lane change: lane centre jump (m), hold off the cut-in test (s)
STALE_S = 0.3                         # radarTracks older than this (vs modelV2): no tracks
CONFIRM_PLAN, CONFIRM_LEAD = 1, 2     # how a standing vehicle is confirmed (confirmed_standing)
# faster pull-away (GoDetector)
GO_IDLE, GO_ARMED, GO_GO = 0, 1, 2
GO_STANDSTILL = 0.3                   # m/s: we are stopped
GO_MAX_GAP, GO_Y = 10.0, 1.2          # m: the standing lead's distance; sideways limit when the lane is unknown
GO_LEAD_MATCH = 2.5                   # m: openpilot's leadOne must be within this of the radar gap
GO_STAND_FRAMES = 20                  # the same track standing (< GO_LEAD_STOPPED) for 1 s before it may fire
GO_V, GO_HOLD, GO_OPEN = 0.6, 4, 0.5  # the lead: faster than 0.6 m/s for 4 frames (0.2 s), 0.5 m further than at its nearest
GO_END_V, GO_MAX_S = 3.0, 3.0         # the window ends at 3 m/s or after 3 s
GO_LEAD_STOPPED = 0.3                 # m/s: the lead stopped again, the window ends at once
GO_RELIEF = 2.5                       # m the planner lets the departing lead's gap be shorter (6 m -> 3.5 m at standstill)
GO_KICK_ACCEL = 0.5                   # m/s^2 start request until rolling: the Sportage left its standstill hold only at
                                      # about 0.44 m/s^2 requested (the planner's own ramp took 1.6 s to get there)
GO_KICK_V = 0.5                       # m/s: rolling, the kick ends and the planner takes over
GO_KICK_MIN_GAP = 3.5                 # m: no kick with the lead nearer than this


def lane_centre(lane_x, left_y, right_y):
  """Our lane's centre (left positive, radar frame) as a function of the distance from the radar."""
  xs = np.asarray(lane_x, float) - RADAR_TO_CAMERA
  centre = -(np.asarray(left_y, float) + np.asarray(right_y, float)) / 2
  def at(d):
    d = np.asarray(d, float)
    return np.where(d <= xs[-1], np.interp(d, xs, centre), np.nan)
  return at


class RadarPolicy:
  """The logic, on plain numbers (testable without messaging). step() once per planner cycle."""
  def __init__(self):
    self.hist: dict[int, list] = {}       # id -> [(t, x, offset, v_ground)]
    self.caution_left = 0
    self.l2_count = 0
    self.l2_hist: list = []
    self.cut_count: dict[int, int] = {}
    self.stand: dict[int, int] = {}       # id -> frames seen standing in lane
    self.freeze_until = -1e9
    self.last_centre0: float | None = None
    # outputs of the last step
    self.reason = ""
    self.cut_in_id = -1
    self.promote_id = -1
    self.standing: tuple[int, float] | None = None   # (id, distance)
    self.standing_level = 0                          # 0, CONFIRM_PLAN or CONFIRM_LEAD
    self.l2_decel = 0.0

  def step(self, t: float, v_ego: float, tracks: np.ndarray, lead_d: float, centre0: float | None, blinker: bool,
           standing_confirm=None, sideways_unreliable=frozenset()):
    """tracks: rows [id, x, y_left, v_ground, lane_offset, coasting]; lead_d: the followed lead's distance (inf: none);
    centre0: our lane centre at 0 m (lane change detection), None when unknown; standing_confirm(distance) -> 0 none,
    CONFIRM_PLAN or CONFIRM_LEAD (None: always CONFIRM_LEAD, for tests of the radar side alone); sideways_unreliable: ids the
    cut-in test must not judge, their other uses stay. Returns caution."""
    reason = ""
    self.cut_in_id = self.promote_id = -1
    if blinker or (centre0 is not None and self.last_centre0 is not None and abs(centre0 - self.last_centre0) > LANE_JUMP):
      self.freeze_until = t + FREEZE_S
    self.last_centre0 = centre0
    frozen = t < self.freeze_until

    seen = set()
    for r in tracks:
      oid = int(r[0])
      seen.add(oid)
      h = self.hist.setdefault(oid, [])
      if h and (abs(r[1] - h[-1][1]) > 4 or t - h[-1][0] > 0.15):
        h.clear()
      h.append((t, r[1], r[4], r[3]))
      del h[:-HIST]
    for oid in list(self.hist):
      if oid not in seen:
        del self.hist[oid]

    ok = np.isfinite(tracks[:, 4]) & (tracks[:, 5] == 0) if len(tracks) else np.zeros(0, bool)
    T = tracks[ok] if len(tracks) else tracks
    inl = T[(np.abs(T[:, 4]) < IN_LANE) & (T[:, 3] > 2)] if len(T) else T
    inl = inl[np.argsort(inl[:, 1])] if len(inl) else inl
    lead = inl[0] if len(inl) else None
    l2 = None
    if lead is not None and len(T):
      l2 = next((r for r in T[np.argsort(T[:, 1])] if r[1] > lead[1] + 4 and abs(r[4]) < OUT_LANE and r[3] > 2), None)

    # 1) the car ahead of the lead braking
    if l2 is not None and self.l2_hist and abs(l2[1] - self.l2_hist[-1][1]) < 2.5:
      self.l2_hist.append((t, l2[1], l2[3]))
    else:
      self.l2_hist = [(t, l2[1], l2[3])] if l2 is not None else []
    del self.l2_hist[:-L2_WINDOW]
    self.l2_decel = 0.0
    if len(self.l2_hist) == L2_WINDOW:
      dt = self.l2_hist[-1][0] - self.l2_hist[0][0]
      self.l2_decel = (self.l2_hist[-1][2] - self.l2_hist[0][2]) / dt if dt > 0 else 0.0
      self.l2_count = self.l2_count + 1 if self.l2_decel < L2_DECEL else 0
    else:
      self.l2_count = 0
    if self.l2_count >= L2_HOLD and v_ego > 5:
      reason = "car ahead of lead braking"

    # 2) a vehicle moving into our lane, nearer than the lead
    for oid, h in self.hist.items():
      passed = False
      if len(h) >= L2_WINDOW and not frozen and oid not in sideways_unreliable:
        (t0, _x0, o0, _), (t1, x1, o1, v1) = h[-L2_WINDOW], h[-1]
        if np.isfinite(o0) and np.isfinite(o1) and 3 < x1 < min(CUT_X, lead_d - 2) and IN_LANE < abs(o1) < CUT_OFF and v_ego > 3:
          vlat = (abs(o0) - abs(o1)) / (t1 - t0)
          passed = vlat > CUT_VLAT and (abs(o1) - IN_LANE) / vlat < CUT_TTE
      self.cut_count[oid] = self.cut_count.get(oid, 0) + 1 if passed else 0
      if self.cut_count[oid] >= CUT_HOLD:
        reason = reason or "vehicle moving into our lane"
        self.cut_in_id = oid
        if v1 < v_ego and x1 / max(v_ego, 1) < SAFETY_GAP:
          self.promote_id = oid
    for oid in list(self.cut_count):
      if oid not in self.hist:
        del self.cut_count[oid]

    # 3) a standing vehicle in our lane (stage 1): standing, not coasting, 25-100 m, seen for 1 s
    standing_now = {}
    for r in T:
      if abs(r[3]) < STAND_V and abs(r[4]) < IN_LANE and STAND_MIN_X <= r[1] <= STAND_MAX_X and v_ego > 3:
        standing_now[int(r[0])] = r[1]
    self.stand = {oid: self.stand.get(oid, 0) + 1 for oid in standing_now}
    ready = [(d, oid) for oid, d in standing_now.items() if self.stand[oid] >= STAND_FRAMES]
    self.standing = (min(ready)[1], min(ready)[0]) if ready else None
    self.standing_level = 0
    if self.standing is not None:
      # radar alone was right only 4 of 30 times on the owner's drives (parked cars, road furniture where the lane
      # bends): caution needs the camera or the model to agree as well
      self.standing_level = CONFIRM_LEAD if standing_confirm is None else standing_confirm(self.standing[1])
      if self.standing_level >= CONFIRM_PLAN:
        reason = reason or "standing vehicle ahead"

    self.reason = reason
    if reason:
      self.caution_left = max(self.caution_left, CAUTION_MIN)
    caution = self.caution_left > 0
    self.caution_left = max(0, self.caution_left - 1)
    return caution


def confirmed_standing(distance: float, model_leads, plan_end_v: float, desired_accel: float,
                       lead_one_present: bool, lead_one_d: float) -> int:
  """How well a standing vehicle at `distance` is confirmed: CONFIRM_LEAD when the model's lead (prob, distance from the
  radar) or leadOne agrees on the vehicle itself, CONFIRM_PLAN when only the model's plan is slowing, else 0.
  Caution needs CONFIRM_PLAN, the stop-point speed cap CONFIRM_LEAD."""
  for p, d in model_leads:
    if p > CONFIRM_PROB and abs(d - distance) < max(5.0, 0.15 * distance):
      return CONFIRM_LEAD
  if lead_one_present and abs(lead_one_d - distance) < CONFIRM_LEAD_M:
    return CONFIRM_LEAD
  if plan_end_v < PLAN_STOP_V or desired_accel < PLAN_DECEL:
    return CONFIRM_PLAN
  return 0


class GoDetector:
  """Faster pull-away. Armed while openpilot holds the car at a standstill behind a lead within GO_MAX_GAP; it fires when
  that lead is clearly pulling away: faster than GO_V for GO_HOLD frames and GO_OPEN further away than its nearest
  point since we stopped. A lead creeping forward and stopping again (seen on the owner's drives: 0.5 m/s, 0.9 m) does
  not fire it. The window ends once we roll past GO_END_V, after GO_MAX_S, or as soon as the lead stops or is lost."""
  def __init__(self):
    self.reset()

  def reset(self):
    self.state = GO_IDLE
    self.min_gap = math.inf
    self.fast = 0
    self.stood = 0
    self.t_go = -1e9
    self.gap = math.nan
    self.lead_v = math.nan

  def update(self, t: float, v_ego: float, in_control: bool, gap: float, lead_v: float, track_id: int | None = None) -> int:
    # the same radar track must be followed through the whole check, and it must first have stood for GO_STAND_FRAMES:
    # a flickering neighbour, or a scooter passing in front already moving, starts the check again (both seen on the
    # owner's drives)
    if track_id != getattr(self, "track_id", None) and self.state == GO_ARMED:
      self.min_gap, self.fast, self.stood = gap, 0, 0
    self.track_id = track_id
    self.gap, self.lead_v = gap, lead_v
    have_lead = math.isfinite(gap) and math.isfinite(lead_v)
    if not in_control or not have_lead:
      self.reset()
      self.gap, self.lead_v = gap, lead_v
      return self.state
    if self.state == GO_GO:
      if v_ego > GO_END_V or t - self.t_go > GO_MAX_S or lead_v < GO_LEAD_STOPPED:
        self.reset()
        self.gap, self.lead_v = gap, lead_v
      return self.state
    if v_ego < GO_STANDSTILL:
      if self.state == GO_IDLE:
        self.state, self.min_gap, self.fast, self.stood = GO_ARMED, gap, 0, 0
      self.min_gap = min(self.min_gap, gap)
      if lead_v < GO_LEAD_STOPPED:
        self.stood += 1
      self.fast = self.fast + 1 if lead_v > GO_V else 0
      if self.stood >= GO_STAND_FRAMES and self.fast >= GO_HOLD and gap - self.min_gap >= GO_OPEN:
        self.state, self.t_go = GO_GO, t
    else:
      self.reset()
      self.gap, self.lead_v = gap, lead_v
    return self.state


class Provider:
  name = "radar"

  def __init__(self, CP, CP_SP):
    self.openpilot_long = bool(getattr(CP, "openpilotLongitudinalControl", True))
    self.policy = RadarPolicy()
    self.go = GoDetector()
    self.enabled = False
    self.go_enabled = False
    self.mode = settings.MODE_SHADOW
    self.caution = False
    self.n_tracks = 0
    self.lane_known = False
    self.standing_confirmed = False
    self.limit = limits.NONE
    self.tracks_by_id: dict[int, tuple[float, float, float]] = {}   # id -> (dRel, vRel, aRel)
    self.cutin_exception = False
    self._reset_filter()

  go_relief = GO_RELIEF
  go_end_v = GO_END_V

  def start_kick(self, v_ego: float) -> float | None:
    """The pull-away start request (m/s^2) while we haven't started rolling, None when it must not apply: the lead too
    near, or not pulling away faster than we move."""
    g = self.go
    if not self.go_acting or v_ego >= GO_KICK_V or not math.isfinite(g.gap) or not math.isfinite(g.lead_v):
      return None
    if g.gap < GO_KICK_MIN_GAP or g.lead_v < v_ego + GO_V:
      return None
    return GO_KICK_ACCEL

  def _reset_filter(self):
    self.filter = ConsistencyFilter()
    self.filtered_policy = RadarPolicy()
    self.inconsistent: set[int] = set()
    self.filtered_caution = False
    self.filter_failed = False

  def _shadow_filter(self, t_radar: float, points, t: float, v_ego: float, tracks: np.ndarray, *args) -> None:
    """The caution tests again, not trusting the inconsistent tracks' sideways motion, for the log only. It must never take plannerd down."""
    if self.filter_failed:
      return
    try:
      self.inconsistent = self.filter.update(t_radar, points)
      self.filtered_caution = self.filtered_policy.step(t, v_ego, tracks, *args, sideways_unreliable=self.inconsistent)
    except Exception:
      cloudlog.exception("radar anticipation: consistency check failed, off until it is switched on again")
      self.inconsistent, self.filtered_caution, self.filter_failed = set(), False, True

  @property
  def go_acting(self) -> bool:
    """Faster pull-away acts now (its switch on and the lead departing); logged in shadow otherwise."""
    return self.go_enabled and self.go.state == GO_GO

  def update(self, sm, v_ego: float, values: dict):
    self.enabled = bool(values["radar_anticipation"])
    self.go_enabled = bool(values["radar_go"])
    self.mode = int(values["radar_mode"])
    self.cutin_exception = bool(values["radar_cutin_exception"])
    if not (self.enabled or self.go_enabled):
      self.caution, self.standing_confirmed, self.limit = False, False, limits.NONE
      self.go.reset()
      self._reset_filter()
      return limits.NONE, settings.MODE_SHADOW

    md = sm['modelV2']
    t = sm.logMonoTime['modelV2'] * 1e-9
    fresh = abs(sm.logMonoTime['radarTracks'] - sm.logMonoTime['modelV2']) * 1e-9 < STALE_S
    points = list(sm['radarTracks'].points) if fresh else []
    self.n_tracks = len(points)

    probs = list(md.laneLineProbs)
    lines = list(md.laneLines)
    self.lane_known = len(probs) > 2 and len(lines) > 2 and probs[1] > LANE_PROB and probs[2] > LANE_PROB and len(lines[1].x) > 1
    centre = lane_centre(lines[1].x, lines[1].y, lines[2].y) if self.lane_known else None

    rows = []
    self.tracks_by_id = {}
    for p in points:
      if not math.isfinite(p.yRel):
        continue
      offset = float(p.yRel - centre(p.dRel)) if centre is not None else math.nan
      rows.append((p.trackId, p.dRel, p.yRel, p.vRel + v_ego, offset, 0.0 if p.deprecated.measured else 1.0))
      self.tracks_by_id[int(p.trackId)] = (p.dRel, p.vRel, p.deprecated.aRel)
    tracks = np.array(rows, float).reshape(-1, 6)

    rs = sm['radarState']
    lead_d = rs.leadOne.dRel if rs.leadOne.present else math.inf
    CS = sm['carState']

    # faster pull-away: the standing lead's gap and speed, from the nearest track in our lane, else the radar leadOne
    in_control = bool(sm['carControl'].enabled) and self.openpilot_long
    go_gap, go_v, go_id = math.nan, math.nan, None
    if len(tracks):
      near = tracks[(tracks[:, 1] > 0.5) & (tracks[:, 1] < GO_MAX_GAP) &
                    np.where(np.isfinite(tracks[:, 4]), np.abs(tracks[:, 4]) < IN_LANE, np.abs(tracks[:, 2]) < GO_Y)]
      if len(near):
        r = near[np.argmin(near[:, 1])]
        go_gap, go_v, go_id = float(r[1]), float(r[3]), int(r[0])
    if not math.isfinite(go_gap) and rs.leadOne.present and rs.leadOne.radar and rs.leadOne.dRel < GO_MAX_GAP:
      go_gap, go_v, go_id = float(rs.leadOne.dRel), float(rs.leadOne.vLead), -1
    # only the car we are stopped behind: openpilot's published lead must be there and agree on the distance (a
    # distant track moving with no lead published fired falsely on the owner's drives)
    if not (rs.leadOne.present and abs(rs.leadOne.dRel - go_gap) < GO_LEAD_MATCH):
      go_gap, go_v, go_id = math.nan, math.nan, None
    self.go.update(t, v_ego, in_control, go_gap, go_v, go_id)

    if not self.enabled:
      self.caution, self.standing_confirmed, self.limit = False, False, limits.NONE
      self._reset_filter()
      return limits.NONE, settings.MODE_SHADOW
    blinker = bool(CS.leftBlinker or CS.rightBlinker)
    model_leads = [(ld.prob, ld.x[0] - RADAR_TO_CAMERA) for ld in md.leadsV3 if len(ld.x)]
    plan_v = md.velocity.x[-1] if len(md.velocity.x) else 99.0
    desired_accel = md.action.desiredAcceleration

    def confirm(d):
      return confirmed_standing(d, model_leads, plan_v, desired_accel, rs.leadOne.present, rs.leadOne.dRel)

    centre0 = float(centre(0.0)) if centre is not None else None
    self.caution = self.policy.step(t, v_ego, tracks, lead_d, centre0, blinker, standing_confirm=confirm)
    self._shadow_filter(sm.logMonoTime['radarTracks'] * 1e-9, points, t, v_ego, tracks, lead_d, centre0, blinker, confirm)

    v_cap = limits.NO_CAP
    self.standing_confirmed = self.policy.standing is not None and self.policy.standing_level >= CONFIRM_LEAD
    if self.standing_confirmed:
      v_cap = limits.stop_speed_cap(v_ego, self.policy.standing[1])

    self.limit = limits.Limit("radar", v_cap, 0.0 if self.caution else limits.NO_CAP, self.policy.reason)
    return self.limit, self.mode

  def extra_lead(self, v_ego: float) -> dict | None:
    """The safety exception's lead for the planner (radarState lead fields), None when there is none or it is off."""
    if not (self.enabled and self.cutin_exception and self.mode >= settings.MODE_BRAKING):
      return None
    oid = self.policy.promote_id
    if oid < 0 or oid not in self.tracks_by_id:
      return None
    d, v_rel, a_rel = self.tracks_by_id[oid]
    return {"present": True, "dRel": float(d), "vLead": float(v_ego + v_rel), "aLeadK": float(a_rel), "aLeadTau": 1.5,
                "modelProb": 0.0, "radar": True, "radarTrackId": oid}

  def fill(self, anticipation) -> None:
    r = anticipation.radar
    r.enabled = self.enabled
    r.mode = self.mode
    r.tracks = min(self.n_tracks, 65535)
    r.laneKnown = self.lane_known
    r.caution = self.caution
    r.cautionReason = self.policy.reason if self.enabled else ""
    r.cutInTrackId = int(self.policy.cut_in_id) if self.enabled else -1
    r.promoteTrackId = int(self.policy.promote_id) if self.enabled else -1
    r.standingDist = float(self.policy.standing[1]) if self.enabled and self.policy.standing else 0.0
    r.standingConfirmed = self.standing_confirmed
    r.vCap = float(self.limit.v_cap) if math.isfinite(self.limit.v_cap) else 0.0
    r.aMaxCapped = math.isfinite(self.limit.a_max)
    r.aMaxCap = float(self.limit.a_max) if math.isfinite(self.limit.a_max) else 0.0
    r.leadTwoAheadDecel = float(self.policy.l2_decel) if self.enabled else 0.0
    r.inconsistentTracks = len(self.inconsistent)
    r.filteredCaution = self.filtered_caution
    r.filteredCautionReason = self.filtered_policy.reason if self.enabled and not self.filter_failed else ""
    r.goEnabled = self.go_enabled
    r.goState = self.go.state
    r.goLeadGap = float(self.go.gap) if math.isfinite(self.go.gap) else 0.0
    r.goLeadSpeed = float(self.go.lead_v) if math.isfinite(self.go.lead_v) else 0.0
