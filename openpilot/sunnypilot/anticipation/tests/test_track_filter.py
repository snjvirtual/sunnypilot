"""The radar tracks' consistency check (track_filter.py): the check itself, that it is shadow only, and its log fields."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

from openpilot.sunnypilot.anticipation import settings
from openpilot.sunnypilot.anticipation.providers import radar
from openpilot.sunnypilot.anticipation.tests.test_radar import DT, SM, VALUES, model
from openpilot.sunnypilot.anticipation.track_filter import MIN_SAMPLES, ConsistencyFilter


def pt(oid, d, y, yv, measured=True, v_rel=0.0):
  return NS(trackId=oid, dRel=d, yRel=y, vRel=v_rel, deprecated=NS(measured=measured, aRel=0.0, yvRel=yv))


def feed(f, frames):
  return [f.update(k * DT, points) for k, points in enumerate(frames)]


@pytest.mark.parametrize("yv", [0.0, 0.6, -8.0])  # straight ahead, a cut-in, crossing traffic
def test_real_motion_is_consistent(yv):
  rng = np.random.default_rng(1)
  frames = [[pt(1, 30.0, 5.0 + yv * k * DT + rng.normal(0, 0.05), yv)] for k in range(40)]
  f = ConsistencyFilter()
  assert not any(feed(f, frames)) and 1 in f.mismatch


def test_reported_speed_without_movement_is_inconsistent():
  out = feed(ConsistencyFilter(), [[pt(1, 30.0, 2.0, -3.0), pt(2, 40.0, 0.0, 0.0)] for _ in range(20)])
  assert out[-1] == {1}


def test_movement_without_reported_speed_is_inconsistent():
  assert feed(ConsistencyFilter(), [[pt(1, 30.0, 2.0 - 2.5 * k * DT, 0.0)] for k in range(20)])[-1] == {1}


def test_too_little_history_is_not_judged():
  f = ConsistencyFilter()
  assert not any(feed(f, [[pt(1, 30.0, 2.0, -3.0)] for _ in range(MIN_SAMPLES - 1)])) and not f.mismatch


def test_same_radar_message_twice_counts_once():
  f = ConsistencyFilter()
  for _ in range(20):
    f.update(1.0, [pt(1, 30.0, 2.0, -3.0)])
  assert len(f.hist[1]) == 1


def test_history_restarts_on_a_hole_a_jump_and_a_lost_track():
  def filled():
    f = ConsistencyFilter()
    feed(f, [[pt(1, 30.0, 2.0, -3.0)] for _ in range(12)])
    assert f.mismatch
    return f
  hole, jump, lost = filled(), filled(), filled()
  assert not hole.update(12 * DT + 0.3, [pt(1, 30.0, 2.0, -3.0)])
  assert not jump.update(12 * DT, [pt(1, 45.0, 2.0, -3.0)])
  assert not lost.update(12 * DT, []) and not lost.hist


def test_coasted_points_are_not_evidence():
  f = ConsistencyFilter()
  feed(f, [[pt(1, 30.0, 2.0, -3.0, measured=False)] for _ in range(20)])
  assert not f.mismatch


# ---- in the provider ----

def drive(provider, yv, values=VALUES, frames=40):
  """A vehicle that looks like a cut-in from its positions, reporting the sideways speed yv."""
  out = []
  for k in range(frames):
    sm = SM(k * DT, [pt(7, 25.0, 2.2 - 0.9 * k * DT, yv, v_rel=-1.0)], model())
    out.append((provider.update(sm, 15.0, values), provider.caution, provider.filtered_caution))
  return out


def test_a_consistent_cut_in_is_kept():
  out = drive(radar.Provider(None, None), -0.9)
  assert any(o[1] for o in out) and [o[1] for o in out] == [o[2] for o in out]


def test_an_inconsistent_one_only_changes_the_log():
  p = radar.Provider(None, None)
  out = drive(p, 3.0)
  assert any(o[1] for o in out) and not any(o[2] for o in out)
  # what acts is the same as for the vehicle that reports the right speed
  assert [o[0] for o in out] == [o[0] for o in drive(radar.Provider(None, None), -0.9)]


def test_an_inconsistent_standing_vehicle_still_counts():
  # the bus on the owner's drive: standing in our lane, its reflection wandering
  p = radar.Provider(None, None)
  out = []
  for k in range(40):
    sm = SM(k * DT, [pt(9, 60.0 - 10.0 * k * DT, 0.2, 2.5, v_rel=-10.0)], model(desired_accel=-0.8), v_ego=10.0)
    p.update(sm, 10.0, VALUES)
    out.append((p.caution, p.filtered_caution))
  assert p.inconsistent == {9} and out[-1] == (True, True) and all(a == b for a, b in out)


def test_a_failing_check_never_stops_the_planner(monkeypatch):
  p = radar.Provider(None, None)
  p.update(SM(0.0, [], model()), 15.0, VALUES)
  monkeypatch.setattr(p.filter, "update", lambda *a: 1 / 0)
  out = drive(p, -0.9)
  assert any(o[1] for o in out) and p.filter_failed and not p.filtered_caution
  p.update(SM(9.0, [], model()), 15.0, settings.defaults())
  assert not p.filter_failed


def test_log_fields_exist_in_the_schema():
  from openpilot.cereal import custom
  p = radar.Provider(None, None)
  for k in range(20):
    p.update(SM(k * DT, [pt(1, 30.0, 2.0, -3.0)], model()), 15.0, VALUES)
  plan = custom.LongitudinalPlanSP.new_message()
  p.fill(plan.anticipation)
  r = plan.as_reader().anticipation.radar
  assert r.inconsistentTracks == 1 and not r.filteredCaution and r.filteredCautionReason == ""
