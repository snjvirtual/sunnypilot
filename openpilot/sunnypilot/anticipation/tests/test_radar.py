"""Tests of radar anticipation (providers/radar.py), the planner's extra lead, and radard's lead guards."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from openpilot.sunnypilot.anticipation import limits, planner, settings
from openpilot.sunnypilot.anticipation.providers import radar

DT = 0.05


def row(oid, x, offset, v_ground, coasting=0.0):
  return [oid, x, offset, v_ground, offset, coasting]  # y_left == offset when our lane is centred on 0


def run(policy, frames, v_ego=15.0, lead_d=math.inf, blinker=False):
  out = []
  for k, tracks in enumerate(frames):
    out.append(policy.step(k * DT, v_ego, np.array(tracks, float).reshape(-1, 6), lead_d, 0.0, blinker))
  return out


# ---- policy ----

def test_cut_in_raises_caution():
  # 25 m ahead, moving from 2.2 m to the lane edge at 0.6 m/s
  frames = [[row(7, 25.0, 2.2 - 0.6 * k * DT, 14.0)] for k in range(40)]
  p = radar.RadarPolicy()
  out = run(p, frames)
  first = out.index(True)
  assert 15 <= first <= 25  # 11 frames of history, then 10 passing frames
  assert p.reason == "vehicle moving into our lane" or any(out)


def test_cut_in_ignored_during_our_lane_change():
  frames = [[row(7, 25.0, 2.2 - 0.6 * k * DT, 14.0)] for k in range(40)]
  assert not any(run(radar.RadarPolicy(), frames, blinker=True))


def test_safety_exception_candidate():
  # close (8 m at 15 m/s = 0.53 s) and slower than us
  frames = [[row(3, 8.0, 2.2 - 0.6 * k * DT, 10.0)] for k in range(30)]
  p = radar.RadarPolicy()
  promoted = []
  for k, tracks in enumerate(frames):
    p.step(k * DT, 15.0, np.array(tracks, float), math.inf, 0.0, False)
    promoted.append(p.promote_id)
  assert 3 in promoted


def test_car_ahead_of_lead_braking():
  frames = []
  for k in range(40):
    v2 = 15.0 - 3.0 * k * DT
    frames.append([row(1, 30.0, 0.0, 15.0), row(2, 55.0 - 1.5 * k * DT ** 2, 0.2, v2)])
  p = radar.RadarPolicy()
  out = run(p, frames)
  assert any(out) and p.l2_decel < -1.5


def test_steady_traffic_no_caution():
  frames = [[row(1, 30.0, 0.0, 15.0), row(2, 55.0, 0.2, 15.0), row(3, 20.0, 3.5, 15.0)] for _ in range(100)]
  assert not any(run(radar.RadarPolicy(), frames))


def test_standing_vehicle_stage1():
  frames = [[row(9, 90.0 - 15.0 * k * DT, 0.1, 0.0)] for k in range(40)]
  p = radar.RadarPolicy()
  out = run(p, frames)
  assert out.index(True) == radar.STAND_FRAMES - 1 and p.standing[0] == 9


def test_standing_vehicle_beside_lane_ignored():
  frames = [[row(9, 90.0 - 15.0 * k * DT, 2.5, 0.0)] for k in range(40)]
  assert not any(run(radar.RadarPolicy(), frames))


def test_no_lane_no_action():
  frames = [[[9, 60.0 - 15.0 * k * DT, 0.0, 0.0, math.nan, 0.0]] for k in range(40)]
  assert not any(run(radar.RadarPolicy(), frames))


def test_coasting_tracks_not_used():
  frames = [[row(9, 90.0 - 15.0 * k * DT, 0.1, 0.0, coasting=1.0)] for k in range(40)]
  assert not any(run(radar.RadarPolicy(), frames))


def test_caution_holds_1_5_s():
  frames = [[row(9, 90.0 - 15.0 * k * DT, 0.1, 0.0)] for k in range(25)] + [[] for _ in range(40)]
  out = run(radar.RadarPolicy(), frames)
  last = max(i for i, c in enumerate(out) if c)
  first_empty = 25
  assert last - first_empty >= radar.CAUTION_MIN - 2


def test_confirmed_standing():
  lead, plan = radar.CONFIRM_LEAD, radar.CONFIRM_PLAN
  assert radar.confirmed_standing(60.0, [(0.4, 58.0)], 10.0, 0.0, False, 0.0) == lead
  assert radar.confirmed_standing(60.0, [(0.2, 58.0)], 10.0, 0.0, False, 0.0) == 0
  assert radar.confirmed_standing(60.0, [(0.9, 30.0)], 10.0, 0.0, False, 0.0) == 0   # the model's lead is another car
  assert radar.confirmed_standing(60.0, [], 1.0, 0.0, False, 0.0) == plan            # plan stopping
  assert radar.confirmed_standing(60.0, [], 10.0, -0.8, False, 0.0) == plan          # plan braking
  assert radar.confirmed_standing(60.0, [], 10.0, -0.2, False, 0.0) == 0             # a light lift is not enough
  assert radar.confirmed_standing(60.0, [], 10.0, 0.0, True, 61.0) == lead           # leadOne agrees


def test_standing_vehicle_needs_confirmation_for_caution():
  frames = [[row(9, 90.0 - 15.0 * k * DT, 0.1, 0.0)] for k in range(40)]
  p = radar.RadarPolicy()
  out = [p.step(k * DT, 15.0, np.array(f, float), math.inf, 0.0, False, standing_confirm=lambda d: 0)
         for k, f in enumerate(frames)]
  assert not any(out) and p.standing is not None and p.standing_level == 0


# ---- provider with messages ----

def point(oid, d, y, v_rel, measured=True):
  return NS(trackId=oid, dRel=d, yRel=y, vRel=v_rel, deprecated=NS(measured=measured, aRel=0.0, yvRel=0.0))


def model(lead_prob=0.0, lead_x=0.0, plan_end_v=15.0, desired_accel=0.0):
  xs = list(np.linspace(0, 100, 33))
  left, right = NS(x=xs, y=[-1.8] * 33), NS(x=xs, y=[1.8] * 33)
  return NS(laneLines=[NS(x=xs, y=[-5.4] * 33), left, right, NS(x=xs, y=[5.4] * 33)], laneLineProbs=[0.1, 0.9, 0.9, 0.1],
            leadsV3=[NS(prob=lead_prob, x=[lead_x])], velocity=NS(x=[15.0, plan_end_v]),
            action=NS(desiredAcceleration=desired_accel))


class SM(dict):
  def __init__(self, t, points, md, v_ego=15.0, lead=None):
    super().__init__()
    self['modelV2'] = md
    self['radarTracks'] = NS(points=points)
    self['radarState'] = NS(leadOne=lead or NS(present=False, dRel=0.0))
    self['carState'] = NS(vEgo=v_ego, gasPressed=False, leftBlinker=False, rightBlinker=False)
    self['carControl'] = NS(enabled=True, cruiseControl=NS(override=False))
    self.logMonoTime = {'modelV2': int(t * 1e9), 'radarTracks': int(t * 1e9)}


VALUES = dict(settings.defaults(), radar_anticipation=True, radar_mode=settings.MODE_BRAKING)


def drive_standing(provider, md, frames=30, v_ego=10.0, start=95.0):
  """A standing vehicle in our lane, approached at v_ego. md: modelV2, or a function of the vehicle's distance."""
  out = None
  for k in range(frames):
    d = start - v_ego * k * DT
    m = md(d) if callable(md) else md
    out = provider.update(SM(k * DT, [point(1_000_001, d, 0.0, -v_ego)], m, v_ego), v_ego, VALUES)
  return out


def test_provider_off_by_default():
  p = radar.Provider(None, None)
  limit, mode = p.update(SM(0.0, [], model()), 15.0, settings.defaults())
  assert limit is limits.NONE and mode == settings.MODE_SHADOW


def test_provider_standing_radar_alone_does_nothing():
  p = radar.Provider(None, None)
  limit, mode = drive_standing(p, model())
  assert p.policy.standing is not None and not p.standing_confirmed and not p.caution
  assert not limit.any and mode == settings.MODE_BRAKING


def test_provider_standing_with_plan_slowing_caps_accel_only():
  p = radar.Provider(None, None)
  limit, mode = drive_standing(p, model(desired_accel=-0.8))
  assert p.caution and not p.standing_confirmed
  assert limit.a_max == 0.0 and limit.v_cap == limits.NO_CAP


def test_provider_standing_confirmed_gives_gentle_speed_cap():
  p = radar.Provider(None, None)
  limit, _ = drive_standing(p, lambda d: model(lead_prob=0.4, lead_x=d + radar.RADAR_TO_CAMERA))
  assert p.standing_confirmed
  assert math.isfinite(limit.v_cap) and limits.required_decel(limit.v_cap, p.policy.standing[1]) <= limits.COMFORT_DECEL + 1e-9


def test_provider_single_lead_does_nothing():
  # the camera's single cruise-control lead has no sideways position
  p = radar.Provider(None, None)
  for k in range(40):
    limit, _ = p.update(SM(k * DT, [point(0, 60.0 - 10 * k * DT, math.nan, -10.0)], model()), 10.0, VALUES)
  assert not p.caution and limit.v_cap == limits.NO_CAP


def test_provider_stale_tracks_ignored():
  p = radar.Provider(None, None)
  sm = SM(1.0, [point(1, 60.0, 0.0, -10.0)], model())
  sm.logMonoTime['radarTracks'] = int(0.2 * 1e9)
  p.update(sm, 10.0, VALUES)
  assert p.n_tracks == 0


def test_provider_fill():
  p = radar.Provider(None, None)
  drive_standing(p, model(desired_accel=-0.8))
  anticipation = NS(radar=NS())
  p.fill(anticipation)
  r = anticipation.radar
  assert r.enabled and r.caution and r.standingDist > 0 and r.aMaxCapped and r.cutInTrackId == -1


# ---- planner: the safety exception's extra lead ----

def lead(present, d):
  return NS(present=present, dRel=d, vLead=10.0, aLeadK=0.0, aLeadTau=1.5, modelProb=0.9)


class ExtraLeadProvider:
  def __init__(self, extra):
    self.extra = extra

  def update(self, sm, v_ego, values):
    return limits.Limit("radar", a_max=0.0), settings.MODE_BRAKING

  def extra_lead(self, v_ego):
    return self.extra

  def fill(self, anticipation):
    pass


@pytest.fixture(autouse=True)
def _no_settings_file(tmp_path, monkeypatch):
  monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "none.json")
  settings._cache.update(t=-1e9, mtime=None, values=None)


def test_extra_lead_replaces_farther_lead_two():
  extra = {"present": True, "dRel": 8.0, "vLead": 9.0, "aLeadK": 0.0, "aLeadTau": 1.5, "modelProb": 0.0}
  p = planner.AnticipationPlanner(NS(openpilotLongitudinalControl=True), None, providers=[ExtraLeadProvider(extra)])
  p.update(SM(0.0, [], model()))
  rs = NS(leadOne=lead(True, 30.0), leadTwo=lead(True, 50.0))
  out = p.radar_state_for_mpc(rs, 15.0)
  assert out.leadOne is rs.leadOne and out.leadTwo.dRel == 8.0 and out.leadTwo.present
  assert p.radar_state_for_mpc(NS(leadOne=lead(True, 30.0), leadTwo=lead(True, 5.0)), 15.0).leadTwo.dRel == 5.0


def test_extra_lead_needs_active():
  extra = {"present": True, "dRel": 8.0, "vLead": 9.0, "aLeadK": 0.0, "aLeadTau": 1.5, "modelProb": 0.0}
  p = planner.AnticipationPlanner(NS(openpilotLongitudinalControl=False), None, providers=[ExtraLeadProvider(extra)])
  p.update(SM(0.0, [], model()))
  rs = NS(leadOne=lead(True, 30.0), leadTwo=lead(False, 0.0))
  assert p.radar_state_for_mpc(rs, 15.0) is rs


def test_radar_provider_extra_lead_needs_its_switch_and_braking_mode():
  p = radar.Provider(None, None)
  p.enabled, p.mode, p.cutin_exception = True, settings.MODE_BRAKING, False
  p.policy.promote_id = 5
  p.tracks_by_id = {5: (8.0, -4.0, 0.0)}
  assert p.extra_lead(15.0) is None
  p.cutin_exception = True
  assert p.extra_lead(15.0)["vLead"] == 11.0
  p.mode = settings.MODE_CAPS
  assert p.extra_lead(15.0) is None


# ---- radard lead guards (radard.py executed with its imports stripped: no messaging/params on a PC) ----

def radard_functions():
  from openpilot.common.filter_simple import FirstOrderFilter
  from openpilot.common.simple_kalman import KF1D
  path = Path(__file__).resolve().parents[3] / "selfdrive/controls/radard.py"
  tree = ast.parse(path.read_text())
  tree.body = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
  env = {"math": math, "np": np, "Any": object, "capnp": NS(_DynamicStructReader=object, _DynamicStructBuilder=object),
         "deque": __import__("collections").deque, "FirstOrderFilter": FirstOrderFilter, "KF1D": KF1D, "DT_MDL": 0.05,
         "structs": NS(CarParams=object, CarParamsSP=object), "car": NS(RadarData=object), "messaging": NS(SubMaster=object, PubMaster=object),
         "__name__": "radard_test"}
  exec(compile(tree, str(path), "exec"), env)
  return env


def track(env, oid, d, y, v_lead, v_ego, history=()):
  t = env["Track"](oid, v_lead, env["KalmanParams"](0.05))
  for v in history:
    t.update(d, y, v - v_ego, v)
  t.update(d, y, v_lead - v_ego, v_lead)
  return t


def camera_lead(x, y, v, x_std=3000.0, v_std=3000.0):
  return NS(x=[x + 1.52], y=[-y], v=[v], xStd=[x_std], yStd=[0.5], vStd=[v_std])


def test_guards_off_keeps_stock_matching():
  env = radard_functions()
  v_ego = 12.0
  # slow traffic ahead (6 m/s): a standing object exactly on the camera lead's line, the real car 6 m further and
  # 0.5 m to the side. The stock speed check passes the object (within 10 m/s of the camera lead's speed).
  tracks = {1: track(env, 1, 40.0, 0.5, 0.0, v_ego), 2: track(env, 2, 46.0, 1.0, 6.0, v_ego, history=[6.0])}
  lead_msg = camera_lead(45.0, 0.5, 6.0)
  stock = env["match_vision_to_track"](v_ego, lead_msg, tracks)
  guarded = env["match_vision_to_track"](v_ego, lead_msg, tracks, True)
  assert stock is not None and stock.identifier == 1   # huge uncertainties: the sideways position decides
  assert guarded is not None and guarded.identifier == 2


def test_guard_b_keeps_a_stopped_car_that_moved_before():
  env = radard_functions()
  v_ego = 10.0
  stopped = track(env, 3, 30.0, 0.0, 0.0, v_ego, history=[8.0, 4.0])  # was moving, now standing
  lead_msg = camera_lead(30.0, 0.0, 0.5)  # the camera sees it standing too: guard B doesn't apply
  assert env["match_vision_to_track"](v_ego, lead_msg, {3: stopped}, True).identifier == 3


def test_guard_b_no_match_returns_none():
  env = radard_functions()
  v_ego = 20.0
  pole = track(env, 4, 45.0, 0.0, 0.0, v_ego)
  assert env["match_vision_to_track"](v_ego, camera_lead(45.0, 0.0, 18.0), {4: pole}, True) is None


# ---- faster pull-away and standstill gap ----

def go_run(gaps_speeds, v_ego=0.0, in_control=True):
  g = radar.GoDetector()
  states = []
  for k, (gap, v) in enumerate(gaps_speeds):
    states.append(g.update(k * DT, v_ego, in_control, gap, v))
  return states


def test_go_fires_when_the_lead_pulls_away():
  # standing at 4.4 m, then the lead accelerates at 1.5 m/s^2
  seq = [(4.4, 0.0)] * 20
  gap, v = 4.4, 0.0
  for _ in range(30):
    v += 1.5 * DT
    gap += v * DT
    seq.append((gap, v))
  states = go_run(seq)
  assert states[0] == radar.GO_ARMED and radar.GO_GO in states
  fired = states.index(radar.GO_GO) - 20
  assert fired * DT < 1.0  # within a second of the lead starting


def test_go_ignores_a_creeping_lead():
  # seen on the owner's drive: 0.5 m/s, 0.9 m forward, then stopped again
  seq = [(3.5, 0.0)] * 10 + [(3.5 + 0.05 * k, 0.45) for k in range(18)] + [(4.4, 0.0)] * 20
  assert radar.GO_GO not in go_run(seq)


def test_go_needs_openpilot_in_control_and_a_lead():
  seq = [(4.4, 0.0)] * 5 + [(4.4 + 0.2 * k, 2.0) for k in range(10)]
  assert set(go_run(seq, in_control=False)) == {radar.GO_IDLE}
  assert set(go_run([(math.nan, math.nan)] * 10)) == {radar.GO_IDLE}


def test_go_window_ends_when_the_lead_stops():
  g = radar.GoDetector()
  for k in range(25):
    g.update(k * DT, 0.0, True, 4.4, 0.0)
  for k in range(25, 32):
    g.update(k * DT, 0.0, True, 4.4 + 0.2 * (k - 24), 2.0)
  assert g.state == radar.GO_GO
  g.update(1.7, 0.5, True, 6.0, 0.1)
  assert g.state == radar.GO_IDLE


def test_go_window_ends_by_speed_and_time():
  g = radar.GoDetector()
  for k in range(25):
    g.update(k * DT, 0.0, True, 4.4, 0.0)
  for k in range(25, 32):
    g.update(k * DT, 0.0, True, 4.4 + 0.2 * (k - 24), 2.0)
  assert g.state == radar.GO_GO
  g.update(1.7, radar.GO_END_V + 0.1, True, 8.0, 4.0)
  assert g.state == radar.GO_IDLE


class GoProvider:
  go_relief, go_end_v = 2.5, 3.0

  def __init__(self, acting):
    self.go_acting = acting

  def update(self, sm, v_ego, values):
    return limits.NONE, settings.MODE_SHADOW

  def fill(self, anticipation):
    pass


def go_planner(acting, extra=0, CP_long=True, enabled=True, v_ego=0.0):
  p = planner.AnticipationPlanner(NS(openpilotLongitudinalControl=CP_long), None, providers=[GoProvider(acting)])
  sm = SM(0.0, [], model(), v_ego=v_ego)
  sm['carControl'] = NS(enabled=enabled, cruiseControl=NS(override=False))
  p.update(sm)
  p.values = dict(p.values, stop_gap_extra=extra)
  return p


def test_standstill_gap_offset_fades_with_speed():
  assert go_planner(False, extra=2).lead_gap_offset(0.0) == -2.0
  assert go_planner(False, extra=2).lead_gap_offset(5.0) == pytest.approx(-1.0)
  assert go_planner(False, extra=2).lead_gap_offset(12.0) == 0.0
  assert go_planner(False, extra=2, enabled=False).lead_gap_offset(0.0) == 0.0


def test_pull_away_relief_blends_into_the_normal_gap():
  p = go_planner(True, extra=2)
  assert p.go_active
  assert p.lead_gap_offset(0.0) == pytest.approx(2.5)
  # at the window's end speed it equals the offset without the window: no jump when it ends
  assert p.lead_gap_offset(3.0) == pytest.approx(go_planner(False, extra=2).lead_gap_offset(3.0))


def test_pull_away_drops_the_model_candidate():
  cands = [(0.6, "lead0", False), (0.5, "cruise", False), (0.09, "e2e", True)]
  assert [c[1] for c in go_planner(True).filter_candidates(cands, "e2e")] == ["lead0", "cruise"]
  assert go_planner(False).filter_candidates(cands, "e2e") == cands
  assert go_planner(True, CP_long=False).filter_candidates(cands, "e2e") == cands


def test_provider_go_only_switch_runs_without_anticipation():
  p = radar.Provider(NS(openpilotLongitudinalControl=True), None)
  values = dict(settings.defaults(), radar_go=True)
  gap, v = 4.4, 0.0
  for k in range(60):
    if k >= 30:
      v += 1.5 * DT
      gap += v * DT
    sm = SM(k * DT, [point(1_000_002, gap, 0.0, v)], model(), v_ego=0.0, lead=NS(present=True, dRel=gap, vLead=v, radar=True))
    limit, mode = p.update(sm, 0.0, values)
  assert not limit.any and p.go.state == radar.GO_GO and p.go_acting
  assert p.start_kick(0.0) == radar.GO_KICK_ACCEL and p.start_kick(radar.GO_KICK_V) is None


def test_provider_go_needs_the_published_lead():
  p = radar.Provider(NS(openpilotLongitudinalControl=True), None)
  values = dict(settings.defaults(), radar_go=True)
  gap, v = 4.4, 0.0
  for k in range(60):
    if k >= 30:
      v += 1.5 * DT
      gap += v * DT
    p.update(SM(k * DT, [point(1_000_002, gap, 0.0, v)], model(), v_ego=0.0), 0.0, values)  # no leadOne
  assert p.go.state == radar.GO_IDLE


def test_go_ignores_a_vehicle_already_moving_when_seen():
  # a scooter appearing in front at 1.4 m, already at 2.5 m/s (seen on the owner's drive)
  seq = [(4.4, 0.0)] * 25
  g = radar.GoDetector()
  for k, (gap, v) in enumerate(seq):
    g.update(k * DT, 0.0, True, gap, v, 1)
  for k in range(25, 45):
    g.update(k * DT, 0.0, True, 1.4 + 0.125 * (k - 25), 2.5, 2)
  assert g.state != radar.GO_GO


class KickProvider(GoProvider):
  def start_kick(self, v_ego):
    return 0.5 if v_ego < 0.5 else None


def kick_planner(acting=True, caution=False):
  p = planner.AnticipationPlanner(NS(openpilotLongitudinalControl=True), None, providers=[KickProvider(acting)])
  p.update(SM(0.0, [], model(), v_ego=0.0))
  if caution:
    p.limit = limits.Limit("radar", a_max=0.0)
  return p


def test_start_kick():
  assert kick_planner().start_kick(0.06, True, 0.0) == (0.5, False)
  assert kick_planner().start_kick(0.06, True, 0.6) == (0.06, True)     # rolling: the planner's own request
  assert kick_planner().start_kick(-0.5, True, 0.0) == (-0.5, True)     # something asks to brake
  assert kick_planner(acting=False).start_kick(0.06, True, 0.0) == (0.06, True)
  assert kick_planner(caution=True).start_kick(0.06, True, 0.0) == (0.06, True)


def test_settings_stop_gap_choices(tmp_path):
  path = tmp_path / "a.json"
  assert settings.put("stop_gap_extra", 3, path)["stop_gap_extra"] == 3
  assert settings.put("stop_gap_extra", 5, path)["stop_gap_extra"] == 0
  assert settings.put("radar_go", 1, path)["radar_go"] is True
