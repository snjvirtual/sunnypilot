"""Tests of the shared anticipation pieces: limits, settings and the planner hook."""
import math
from types import SimpleNamespace as NS

import pytest

from openpilot.sunnypilot.anticipation import limits, planner, settings


# ---- limits ----

def test_stop_speed_cap_bounded_decel():
  # following the cap down never needs more than the comfort deceleration
  for v in (5.0, 10.0, 15.0):
    for d in (40.0, 80.0, 150.0):
      cap = limits.stop_speed_cap(v, d)
      if math.isfinite(cap):
        assert limits.required_decel(cap, d) <= limits.COMFORT_DECEL + 1e-9
        assert limits.required_decel(v, d) <= limits.COMFORT_DECEL + 1e-9


def test_stop_speed_cap_too_late_gives_none():
  # 50 km/h with the stop point 40 m ahead needs ~2.8 m/s^2: no cap (stock planner and driver handle it)
  assert limits.stop_speed_cap(13.9, 40.0) == limits.NO_CAP
  assert limits.stop_speed_cap(13.9, 120.0) == pytest.approx(math.sqrt(2 * 1.0 * 114.0))


def test_stop_speed_cap_never_above_comfort():
  assert limits.stop_speed_cap(5.0, 100.0, decel=3.0) == pytest.approx(math.sqrt(2 * 1.0 * 94.0))


def test_combine():
  a = limits.Limit("radar", a_max=0.0, reason="caution")
  b = limits.Limit("tlight", v_cap=8.0)
  c = limits.combine([a, b, limits.NONE])
  assert c.v_cap == 8.0 and c.a_max == 0.0 and c.source == "tlight"
  assert limits.combine([limits.NONE]) is limits.NONE
  assert limits.combine([a]).source == "radar"


# ---- settings ----

def test_settings_defaults_off(tmp_path):
  s = settings.load(tmp_path / "missing.json")
  assert s["radar_anticipation"] is False and s["radar_tracks"] is False
  assert s["radar_mode"] == settings.MODE_SHADOW


def test_settings_put_and_clean(tmp_path):
  path = tmp_path / "Anticipation.json"
  settings.put("radar_mode", 2, path)
  settings.put("radar_anticipation", 1, path)
  settings.put("unknown", True, path)
  s = settings.load(path)
  assert s["radar_mode"] == 2 and s["radar_anticipation"] is True and "unknown" not in s
  path.write_text('{"radar_mode": 7, "radar_go": "yes"}')
  s = settings.load(path)
  assert s["radar_mode"] == settings.MODE_SHADOW and s["radar_go"] is True
  path.write_text("not json")
  assert settings.load(path) == settings.defaults()


# ---- planner hook ----

class FakeProvider:
  def __init__(self, limit, mode):
    self.limit, self.mode, self.filled = limit, mode, False

  def update(self, sm, v_ego, values):
    return self.limit, self.mode

  def fill(self, anticipation):
    self.filled = True


def make_sm(enabled=True, gas=False, override=False, v_ego=15.0):
  return {"carState": NS(vEgo=v_ego, gasPressed=gas),
          "carControl": NS(enabled=enabled, cruiseControl=NS(override=override))}


@pytest.fixture(autouse=True)
def _no_settings_file(tmp_path, monkeypatch):
  monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "none.json")
  settings._cache.update(t=-1e9, mtime=None, values=None)


def plan(provider, CP_long=True, **sm):
  p = planner.AnticipationPlanner(NS(openpilotLongitudinalControl=CP_long), None, providers=[provider])
  p.update(make_sm(**sm))
  return p


def test_planner_shadow_never_acts():
  p = plan(FakeProvider(limits.Limit("radar", v_cap=5.0, a_max=0.0), settings.MODE_SHADOW))
  assert not p.active and p.v_target(20.0) == 20.0 and p.cap_accel(1.0) == 1.0


def test_planner_caps_mode_only_accel():
  p = plan(FakeProvider(limits.Limit("radar", v_cap=5.0, a_max=0.0), settings.MODE_CAPS))
  assert p.active and p.v_target(20.0) == 20.0 and p.cap_accel(1.0) == 0.0 and p.cap_accel(-2.0) == -2.0


def test_planner_braking_mode():
  p = plan(FakeProvider(limits.Limit("radar", v_cap=5.0, a_max=0.0), settings.MODE_BRAKING))
  assert p.v_target(20.0) == 5.0 and p.v_target(3.0) == 3.0


@pytest.mark.parametrize("kw", [{"enabled": False}, {"gas": True}, {"override": True}, {"CP_long": False}])
def test_planner_needs_openpilot_in_control(kw):
  p = plan(FakeProvider(limits.Limit("radar", v_cap=5.0, a_max=0.0), settings.MODE_BRAKING), **kw)
  assert not p.active and p.v_target(20.0) == 20.0 and p.cap_accel(1.0) == 1.0


def test_planner_without_providers():
  p = planner.AnticipationPlanner(NS(openpilotLongitudinalControl=True), None, providers=[])
  p.update(make_sm())
  assert not p.active and p.v_target(20.0) == 20.0


def test_load_providers_skips_missing():
  assert planner.load_providers(None, None, names=("does_not_exist",)) == []
