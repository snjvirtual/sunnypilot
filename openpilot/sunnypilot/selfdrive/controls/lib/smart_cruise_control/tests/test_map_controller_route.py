"""snjvirtual C3XL: the map cruise control also slows for the curves and the exit ramp on the navigation route (navRouteSP), as
it does for mapd's targets on the road the car is on; off the route it is mapd's alone."""
from types import SimpleNamespace as NS

import pytest

from openpilot.common.params import Params
from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.map_controller import NO_TARGET, SmartCruiseControlMap


class Bus:
  def __init__(self, now):
    self.data = {"gpsLocationExternal": NS(latitude=0.0, longitude=0.0), "gpsLocation": NS(latitude=0.0, longitude=0.0)}
    self.recv_time = {}
    self.now = now

  def route(self, progress, targets, route_id=1, on_route=True, active=True):
    self.data["navRouteSP"] = NS(active=active, onRoute=on_route, progress=progress, routeId=route_id,
                                 curveDistances=[d for d, _ in targets], curveSpeeds=[v for _, v in targets])
    self.recv_time["navRouteSP"] = self.now

  def __getitem__(self, key):
    return self.data[key]


@pytest.fixture
def scc(monkeypatch):
  Params().put_bool("SmartCruiseControlMap", True)
  Params("/dev/shm/params").put("MapTargetVelocities", "[]")
  c = SmartCruiseControlMap()
  c.enabled = True
  return c


def run(scc, bus, monkeypatch, v_ego=27.0, v_cruise=30.0, now=100.0):
  import openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.map_controller as mc
  monkeypatch.setattr(mc.time, "monotonic", lambda: now)
  scc.update(bus, True, False, v_ego, 0.0, v_cruise)


def test_the_exit_ramp_ahead_on_the_route_slows_the_car(scc, monkeypatch):
  bus = Bus(100.0)
  bus.route(2000.0, [(1500.0, 70 / 3.6)])  # the ramp starts 1.5 km ahead: not yet
  run(scc, bus, monkeypatch)
  assert scc.v_target == NO_TARGET and not scc.is_active
  bus.route(3000.0, [(500.0, 70 / 3.6)])  # 500 m: slowing from 27 m/s at -1.2 m/s^2 needs ~190 m: not yet
  run(scc, bus, monkeypatch)
  assert scc.v_target == NO_TARGET
  bus.route(3320.0, [(180.0, 70 / 3.6)])  # 180 m: now
  run(scc, bus, monkeypatch)
  assert scc.v_target == pytest.approx(70 / 3.6) and scc.is_active
  bus.route(3400.0, [(100.0, 70 / 3.6)])
  run(scc, bus, monkeypatch, v_ego=18.0)  # slower than the target now: still held until the ramp
  assert scc.v_target == pytest.approx(70 / 3.6)
  bus.route(3530.0, [])  # past it
  run(scc, bus, monkeypatch, v_ego=19.0)
  assert scc.v_target == NO_TARGET


def test_the_lowest_target_in_reach_wins_and_a_new_route_forgets_the_old(scc, monkeypatch):
  bus = Bus(100.0)
  bus.route(0.0, [(80.0, 15.0), (120.0, 10.0)])
  run(scc, bus, monkeypatch, v_ego=20.0)
  assert scc.v_target == pytest.approx(10.0)
  bus.route(0.0, [(2000.0, 10.0)], route_id=2)
  run(scc, bus, monkeypatch, v_ego=20.0)
  assert scc.v_target == NO_TARGET


def test_off_the_route_or_a_stale_message_is_ignored(scc, monkeypatch):
  bus = Bus(100.0)
  bus.route(0.0, [(150.0, 10.0)], on_route=False)
  run(scc, bus, monkeypatch, v_ego=20.0)
  assert scc.v_target == NO_TARGET
  bus.route(0.0, [(150.0, 10.0)])
  run(scc, bus, monkeypatch, v_ego=20.0, now=110.0)  # 10 s old: navd stopped
  assert scc.v_target == NO_TARGET


def test_distances_move_on_with_the_age_of_the_message(scc, monkeypatch):
  bus = Bus(100.0)
  bus.route(0.0, [(300.0, 10.0)])  # just out of reach when sent (~255 m needed from 25 m/s)...
  run(scc, bus, monkeypatch, v_ego=25.0, now=100.0)
  assert scc.v_target == NO_TARGET
  run(scc, bus, monkeypatch, v_ego=25.0, now=102.5)  # ...the same message 2.5 s later: 62 m closer, in reach
  assert scc.v_target == pytest.approx(10.0)


@pytest.fixture
def offset_file(tmp_path, monkeypatch):
  from openpilot.sunnypilot.c3xl import settings as c3xl_settings
  monkeypatch.setattr(c3xl_settings, "EXTRA", tmp_path)
  return tmp_path


def test_the_map_curve_offset_setting_is_a_file_with_choices(offset_file):
  from openpilot.sunnypilot.c3xl import settings as c3xl_settings
  assert c3xl_settings.map_curve_offset_kph() == 0.0  # missing: off
  c3xl_settings.set_map_curve_offset_kph(10.0)
  assert (offset_file / "MapCurveOffset").read_text() == "10.0"
  assert c3xl_settings.map_curve_offset_kph() == 10.0
  c3xl_settings.set_map_curve_offset_kph(50.0)  # not a choice's range: ignored
  assert c3xl_settings.map_curve_offset_kph() == 10.0
  (offset_file / "MapCurveOffset").write_text("junk")
  assert c3xl_settings.map_curve_offset_kph() == 0.0
  (offset_file / "MapCurveOffset").write_text("nan")
  assert c3xl_settings.map_curve_offset_kph() == 0.0
  (offset_file / "MapCurveOffset").write_text("99")  # clamped
  assert c3xl_settings.map_curve_offset_kph() == 20.0


def test_the_offset_is_added_but_never_more_than_a_quarter_of_the_speed():
  from openpilot.sunnypilot.c3xl.settings import offset_curve_speed
  assert offset_curve_speed(100 / 3.6, 0.0) == pytest.approx(100 / 3.6)
  assert offset_curve_speed(100 / 3.6, 10.0) == pytest.approx(110 / 3.6)  # a highway curve: the full offset
  assert offset_curve_speed(100 / 3.6, 20.0) == pytest.approx(120 / 3.6)
  assert offset_curve_speed(30 / 3.6, 20.0) == pytest.approx(37.5 / 3.6)  # a turn: a quarter, not +20
  assert offset_curve_speed(0.0, 20.0) == 0.0  # a stop stays a stop
  assert offset_curve_speed(-1.0, 20.0) == -1.0


def test_the_offset_raises_the_route_targets_and_mapd_s(scc, monkeypatch, offset_file):
  scc.offset_kph = 10.0
  bus = Bus(100.0)
  bus.route(3380.0, [(120.0, 70 / 3.6)])  # the ramp from the test above, 120 m ahead, at 70 km/h
  run(scc, bus, monkeypatch)
  assert scc.v_target == pytest.approx(80 / 3.6)  # 70 + min(10, 17.5)
  # a target at or above the car's speed after the offset needs no slowing
  scc.route_latched.clear()
  bus.route(3380.0, [(120.0, 100 / 3.6)])
  run(scc, bus, monkeypatch, v_ego=27.0)  # 27 m/s = 97.2 km/h; 100 + 10 = 110 > that
  assert scc.v_target == NO_TARGET
  # mapd's own targets get it too
  import json
  from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.map_controller import R
  import math
  lon = (40.0 / R) * (180.0 / math.pi)
  from openpilot.common.params import Params
  Params("/dev/shm/params").put("MapTargetVelocities", json.dumps([{"latitude": 0.0, "longitude": lon, "velocity": 24.0}]))
  scc.route_latched.clear()
  scc.offset_kph = 0.0
  bus.route(0.0, [])
  run(scc, bus, monkeypatch, v_ego=27.0, v_cruise=30.0)
  assert scc.mapd_v_target == pytest.approx(24.0)
  scc.mapd_v_target, scc.target_lat, scc.target_lon = 0.0, 0.0, 0.0
  scc.offset_kph = 5.0
  run(scc, bus, monkeypatch, v_ego=27.0, v_cruise=30.0)
  assert scc.mapd_v_target == pytest.approx(24.0 + 5 / 3.6)


def test_the_offset_is_read_again_every_few_seconds(scc, monkeypatch, offset_file):
  from openpilot.sunnypilot.c3xl import settings as c3xl_settings
  bus = Bus(100.0)
  bus.route(0.0, [])
  scc.frame = 0  # a refresh frame
  c3xl_settings.set_map_curve_offset_kph(15.0)
  run(scc, bus, monkeypatch)
  assert scc.offset_kph == 15.0

