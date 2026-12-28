"""navd with the route matcher: the step and the maneuver distance come from the matched progress (carried through a tunnel, not
moved by drift), a re-route only when the car has left the route, and navRouteSP says what the route knows ahead."""
import time
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import pytest

from openpilot.sunnypilot.navd import navd as m
from openpilot.sunnypilot.navd.tests.test_route_matcher import ll, motorway_with_exit


def banner(text="Exit"):
  return [{"distanceAlongGeometry": 1000, "primary": {"text": text, "type": "off ramp", "modifier": "right"}}]


def mapbox_answer():
  legs = motorway_with_exit()
  for s in legs[0]["steps"]:
    s["bannerInstructions"] = banner() if s["maneuver"]["type"] != "arrive" else []
    s["distance"], s["duration"] = 1000.0, 40.0
  response = MagicMock(status_code=200)
  response.json.return_value = {"routes": [{"legs": legs, "distance": 5000, "duration": 300}]}
  return response


class Bus:
  """A SubMaster stand-in: GPS, carState and deviceMotion as the test sets them."""

  def __init__(self):
    self.frame = 0
    self.data = {}
    self.valid, self.recv_time, self.logMonoTime = {}, {}, {}

  def set(self, service, msg, now):
    self.data[service] = msg
    self.valid[service] = True
    self.recv_time[service] = now
    self.logMonoTime[service] = int(now * 1e9)

  def __getitem__(self, key):
    return self.data[key]

  def update(self, timeout=0):
    self.frame += 1


@pytest.fixture
def engine(monkeypatch, tmp_path):
  monkeypatch.setattr(m, "get_mapbox_token", lambda params: "test-token")
  monkeypatch.setattr(m, "write_status", lambda *a, **k: None)
  values = {"NavDestination": {"latitude": ll(2150, 3150)[1], "longitude": ll(2150, 3150)[0]}}
  params = MagicMock()
  params.get.side_effect = lambda k, *a, **kw: values.get(k)
  params.remove.side_effect = lambda k: values.pop(k, None)
  params.put.side_effect = values.__setitem__
  bus, pm = Bus(), MagicMock()
  e = m.RouteEngineSP(bus, pm, params=params)
  e.values = values
  return e


def drive_step(e, now, x, y, v=25.0, acc=5.0, gps=True, bearing=0.0):
  lon, lat = ll(x, y)
  if gps:
    e.sm.set("gpsLocationExternal", NS(hasFix=True, latitude=lat, longitude=lon, bearingDeg=bearing, speed=v, horizontalAccuracy=acc,
                                         satelliteCount=10), now)
  e.sm.set("carState", NS(vEgo=v, steeringAngleDeg=0.0), now)
  with patch.object(m.time, "monotonic", return_value=now), patch("requests.get", return_value=mapbox_answer()) as get:
    e.update()
  return get


def sent(e, service):
  return [c.args[1] for c in e.pm.send.call_args_list if c.args[0] == service]


def test_drift_and_a_tunnel_neither_reroute_nor_stall_the_instruction(engine):
  e, now = engine, 1000.0
  gets = 0
  for t in range(100):
    y = 25.0 * t
    if 40 <= t < 70:  # a 750 m tunnel: no fix at all
      g = drive_step(e, now + t, 0, y, gps=False)
    elif 20 <= t < 35:  # the GPS puts the car on the road 55 m beside the motorway
      g = drive_step(e, now + t, 55, y, acc=15.0)
    else:
      g = drive_step(e, now + t, 0, y)
    if t == 0:
      e.route_model.tunnels = [(1000.0, 1750.0)]  # Mapbox marks the tunnel on the route: guidance carries on through it
    gets += g.call_count
  assert gets == 1  # the first route only: no re-route
  instructions = [msg.navInstruction.maneuverDistance for msg in sent(e, "navInstruction") if msg.valid]
  in_tunnel = instructions[41:69]
  assert all(a > b for a, b in zip(in_tunnel, in_tunnel[1:], strict=False))  # still counting down in the tunnel
  route_sp = sent(e, "navRouteSP")[-1].navRouteSP
  assert route_sp.active and route_sp.onRoute and route_sp.motorway
  assert route_sp.speedLimit == pytest.approx(100 / 3.6)
  assert route_sp.speedLimitAhead == pytest.approx(50 / 3.6) and route_sp.speedLimitAheadDistance == pytest.approx(3000 - 25 * 99, abs=40)
  assert route_sp.maneuverType == "off ramp" and route_sp.maneuverDistance == pytest.approx(3000 - 25 * 99, abs=40)
  assert len(route_sp.curveDistances) == len(route_sp.curveSpeeds) > 0  # the ramp ahead
  tunnel_sp = sent(e, "navRouteSP")[55].navRouteSP
  assert tunnel_sp.deadReckoning and tunnel_sp.onRoute


def test_missing_the_exit_reroutes_once_the_car_has_really_left(engine):
  e, now = engine, 1000.0
  for t in range(121):
    drive_step(e, now + t, 0, 25.0 * t)
  gets = 0
  for t in range(1, 30):  # straight on past the exit the route takes: the ramp curves away east, the car keeps north
    g = drive_step(e, now + 121 + t, 0, 3000 + 25 * t)
    gets += g.call_count
  assert gets >= 1  # re-routed
  assert sent(e, "navRouteSP")[-1].navRouteSP.routeId >= 2


def test_no_route_publishes_an_inactive_message(engine):
  e = engine
  e.values.pop("NavDestination")
  drive_step(e, 1000.0, 0, 0)
  msg = sent(e, "navRouteSP")[-1].navRouteSP
  assert not msg.active and len(msg.curveSpeeds) == 0


def test_the_route_matcher_failing_falls_back_to_upstream_following(engine, monkeypatch):
  monkeypatch.setattr(m.RouteModel, "from_legs", classmethod(lambda cls, legs: (_ for _ in ()).throw(ValueError("bad"))))
  e = engine
  for t in range(5):
    drive_step(e, 1000.0 + t, 0, 25.0 * t)
  assert e.matcher is None and e.step_idx == 0
  assert sent(e, "navInstruction")[-1].valid
  assert not sent(e, "navRouteSP")[-1].navRouteSP.active
  assert time.monotonic() > 0


def test_banner_lanes_become_navinstruction_lanes():
  banners = [{"distanceAlongGeometry": 500, "primary": {"text": "Exit", "type": "off ramp", "modifier": "right"},
              "sub": {"components": [{"type": "lane", "directions": ["straight"], "active": False},
                                     {"type": "lane", "directions": ["straight", "slight right"], "active": True,
                                      "active_direction": "slight right"},
                                     {"type": "lane", "directions": ["sharp right"], "active": True},
                                     {"type": "text", "text": "ignored"}]}}]
  lanes = m.banner_lanes(banners, 300.0)
  assert lanes == [{"directions": ["straight"], "active": False, "activeDirection": "none"},
                   {"directions": ["straight", "slightRight"], "active": True, "activeDirection": "slightRight"},
                   {"directions": ["right"], "active": True, "activeDirection": "right"}]
  assert m.banner_lanes([], 100.0) == [] and m.banner_lanes([{"distanceAlongGeometry": 10, "primary": {}}], 5.0) == []
  from openpilot.cereal import log
  msg = log.Event.new_message().init("navInstruction")
  msg.lanes = lanes  # the schema takes them as they are
  assert str(msg.lanes[1].activeDirection) == "slightRight"


def test_the_route_message_carries_junctions_and_exits(engine):
  e, now = engine, 1000.0
  for t in range(110):
    drive_step(e, now + t, 0, 25.0 * t)
  sp = sent(e, "navRouteSP")[-1].navRouteSP
  assert sp.exitModifier == "slight right" and 0 < sp.exitDistance < 400  # the exit ramp ahead
  assert sp.branchLeftDistance == 10000.0 and sp.branchRightDistance == 10000.0  # a 20 degree exit ramp is not a side road to turn into
  assert sp.signalDistance == 10000.0 and sp.stopSignDistance == 10000.0  # none on this motorway



def test_the_exit_is_reported_far_ahead_for_the_turn_signal_assist(engine):
  """Dec 11 drive: exitDistance was never set (only within 600 m): the assist's 3 km window could not start."""
  e, now = engine, 1000.0
  for t in range(20):
    drive_step(e, now + t, 0, 25.0 * t)
  sp = sent(e, "navRouteSP")[-1].navRouteSP
  assert sp.exitModifier == "slight right" and 1000 < sp.exitDistance <= 3500


def test_the_curve_lists_of_the_route_message_take_numpy_numbers():
  """Dec 10 drive: navRouteSP was never published: a route with a traffic light round a bend gave numpy numbers for the curve targets
  and capnp refuses them (the test stand-in for the message accepted anything): the real struct here."""
  import numpy as np
  from openpilot.cereal import custom
  out = custom.NavRouteSP.new_message()
  m.set_curve_targets(out, [(np.float64(120.5), np.float64(15.0)), (200.0, np.float32(20.0))])
  assert list(out.curveDistances) == pytest.approx([120.5, 200.0]) and list(out.curveSpeeds) == pytest.approx([15.0, 20.0])


def test_curve_targets_are_plain_floats_also_for_a_light_round_a_bend():
  from openpilot.sunnypilot.navd import route_matcher as rm
  from openpilot.sunnypilot.navd.tests.test_route_matcher import corner_then_light
  model = rm.RouteModel.from_legs(corner_then_light())
  found = False
  for s in (0, 100, 300, 500):
    for d, v in model.curve_targets(s, horizon=2000):
      found = True
      assert type(d) is float and type(v) is float
  assert found


def test_the_whole_route_message_fills_with_numpy_numbers_everywhere():
  """Every number that goes into navRouteSP is a plain number, even when the matcher and the model hand over numpy ones."""
  import numpy as np
  from openpilot.cereal import custom
  from openpilot.sunnypilot.navd import route_matcher as rm
  from openpilot.sunnypilot.navd.tests.test_route_matcher import corner_then_light
  model = rm.RouteModel.from_legs(corner_then_light())
  match = NS(on_route=np.bool_(True), dead_reckoning=np.bool_(False), progress=np.float64(100.0), latitude=np.float64(1.0),
             longitude=np.float64(2.0), bearing=np.float64(3.0), lateral=np.float32(0.5), off_confidence=np.float64(0.1),
             motorway=np.bool_(False), tunnel=np.bool_(False))
  out = NS(navRouteSP=custom.NavRouteSP.new_message(), valid=True)
  engine = NS(route=object(), route_id=np.uint32(3), match=match, route_model=model, step_idx=0, pm=MagicMock(),
              curve_a_lat=lambda: 2.0, curve_ramp_factor=lambda: 0.9)
  with patch.object(m.messaging, "new_message", lambda *a, **k: out):
    m.RouteEngineSP.send_route_sp(engine)
  sp = engine.pm.send.call_args.args[1].navRouteSP
  assert sp.active and sp.onRoute and sp.progress == 100.0 and len(sp.curveDistances) == len(sp.curveSpeeds) > 0


def test_a_quick_second_fork_is_reported_while_the_first_is_passed():
  from types import SimpleNamespace as NS
  steps = [NS(maneuver_type="off ramp", modifier="slight right", start=1000.0),
           NS(maneuver_type="fork", modifier="slight left", start=1150.0),
           NS(maneuver_type="fork", modifier="slight right", start=3000.0)]
  model = _fake_model(steps)
  assert model.nearest_exit(400.0) == (600.0, "slight right")      # the first, still ahead
  assert model.nearest_exit(1060.0, ahead=600.0) == (90.0, "slight left")  # 60 m past the first: the second one
  assert model.nearest_exit(1300.0) == (-150.0, "slight left")     # past both: the last one passed
  assert model.nearest_exit(1700.0, ahead=3000.0) == (1300.0, "slight right")


def test_the_next_turn_is_reported_far_ahead_and_a_quick_second_turn_takes_over_from_the_passed_one():
  import math
  from types import SimpleNamespace as NS

  def turn(start, modifier):
    return NS(maneuver_type="turn", modifier=modifier, start=start, bearing_before=math.nan, bearing_after=math.nan)
  model = _fake_model([turn(1000.0, "right"), turn(1060.0, "left"), turn(2000.0, "right")])
  assert model.nearest_turn(700.0)[:2] == (300.0, "right")      # 300 m ahead: reported (80 m before)
  assert model.nearest_turn(995.0)[:2] == (5.0, "right")
  assert model.nearest_turn(1005.0)[:2] == (-5.0, "right")       # 5 m past the first: still its turn
  assert model.nearest_turn(1016.0)[:2] == (44.0, "left")        # 16 m past it: the second, 44 m on
  assert model.nearest_turn(1035.0)[:2] == (25.0, "left")
  far = _fake_model([turn(1000.0, "right"), turn(1100.0, "left")])
  assert far.nearest_turn(1008.0)[:2] == (-8.0, "right")         # 8 m past the first: its turn, the second is 92 m on
  assert far.nearest_turn(1020.0)[:2] == (80.0, "left")          # 20 m past it: the second
  near = _fake_model([turn(1000.0, "right"), turn(1025.0, "left")])
  assert near.nearest_turn(1008.0)[:2] == (17.0, "left")          # 25 m on: the second is within 30 m, it takes over
  assert near.nearest_turn(1000.0)[:2] == (0.0, "right")
  assert near.nearest_turn(995.0)[:2] == (5.0, "right")
  assert near.nearest_turn(1012.0)[:2] == (13.0, "left")         # the second is within 30 m: it takes over from the first


def test_the_maneuver_after_the_next_one_is_found():
  import math
  from types import SimpleNamespace as NS

  def turn(start, modifier):
    return NS(maneuver_type="turn", modifier=modifier, start=start, bearing_before=math.nan, bearing_after=math.nan)

  def ramp(start, modifier, kind="fork"):
    return NS(maneuver_type=kind, modifier=modifier, start=start, bearing_before=math.nan, bearing_after=math.nan)
  model = _fake_model([turn(1000.0, "right"), turn(1060.0, "left"), turn(1400.0, "right"), ramp(2000.0, "slight right", "off ramp"),
                       ramp(2100.0, "slight left")])
  first = model.nearest_turn(900.0)
  assert first[:2] == (100.0, "right")
  assert model.following_turn(900.0, first[0])[:2] == (160.0, "left")
  assert model.following_turn(1500.0, 0.0) is None
  exit_ = model.nearest_exit(1500.0, ahead=3000.0)
  assert exit_ == (500.0, "slight right")
  assert model.following_exit(1500.0, exit_[0]) == (600.0, "slight left")


def test_the_route_message_has_a_slot_for_the_next_maneuver():
  from openpilot.cereal import custom
  out = custom.NavRouteSP.new_message()
  out.nextTurnDistance, out.nextTurnModifier = 60.0, "left"
  out.nextExitDistance, out.nextExitModifier = 90.0, "slight left"
  assert out.nextTurnModifier == "left" and out.nextExitDistance == 90.0


def _fake_model(steps):
  """A route model with only the steps (the turn / exit lookups need nothing else)."""
  from openpilot.sunnypilot.navd import route_matcher as rm

  class FakeModel(rm.RouteModel):
    def __init__(self, steps):
      self.steps = steps
  return FakeModel(steps)


def test_a_merge_is_found_and_an_on_ramp_counts_as_an_exit():
  import math
  from types import SimpleNamespace as NS

  def step(kind, modifier, start):
    return NS(maneuver_type=kind, modifier=modifier, start=start, bearing_before=math.nan, bearing_after=math.nan)
  model = _fake_model([step("on ramp", "slight right", 1000.0), step("merge", "slight left", 1800.0), step("merge", "straight", 2500.0)])
  assert model.nearest_exit(500.0, ahead=1000.0) == (500.0, "slight right")      # taking the on-ramp is like leaving by an exit
  assert model.nearest_merge(1500.0) == (300.0, "slight left")
  assert model.nearest_merge(1830.0) == (-30.0, "slight left")                    # just passed
  assert model.nearest_merge(2300.0) is None                                      # "straight" has no side
  assert model.nearest_merge(900.0) is None                                       # more than 600 m away


def test_no_fix_outside_a_known_tunnel_pauses_the_guidance_and_a_fix_resumes_it(engine):
  e, now = engine, 1000.0
  for t in range(12):
    drive_step(e, now + t, 0, 25.0 * t, gps=not (3 <= t < 10))  # an underpass the route doesn't know: 7 s without a fix
    if t == 9:
      assert e.paused
      before = len(sent(e, "navRouteSP"))
  assert not e.paused
  assert len(sent(e, "navRouteSP")) > before  # the route message (and the guidance) is back with the fix
  assert e.route is not None  # the route was kept


def test_a_known_tunnel_carries_on_for_two_minutes_only(engine):
  e, now = engine, 1000.0
  drive_step(e, now, 0, 0, v=5.0)
  drive_step(e, now + 1, 0, 5, v=5.0)
  e.route_model.tunnels = [(0.0, 3000.0)]
  e.match = e.matcher.update(1.0, 5.0, 0.0, None)
  assert e.match.tunnel and e.match.on_route
  assert not e.guidance_paused(now + 60)
  assert e.guidance_paused(now + 1 + m.TUNNEL_CARRY_S + 1)


def test_without_internet_the_kept_route_guides_on(engine):
  import requests
  e, now = engine, 1000.0
  drive_step(e, now, 0, 0)
  route = e.route
  e.recompute_hold = 0
  with patch.object(m.time, "monotonic", return_value=now + 1), patch("requests.get", side_effect=requests.exceptions.ConnectionError):
    e.calculate_route(e.nav_destination, e.nav_waypoints)  # a re-route attempt with no internet
  assert e.route is route and e.offline
  assert e.offline_tries == 1


def test_a_restarted_navd_takes_the_route_from_the_cache_and_arrival_forgets_it(engine, monkeypatch):
  e, now = engine, 1000.0
  drive_step(e, now, 0, 0)
  assert e.route_cache.exists()
  again = m.RouteEngineSP(e.sm, MagicMock(), params=e.params)
  get = drive_step(again, now + 1, 0, 25)
  assert get.call_count == 0 and again.route is not None  # no request: the kept route
  e.values.pop("NavDestination")
  again.clear_route()
  assert not again.route_cache.exists()


def test_the_first_start_of_a_boot_forgets_the_last_destination(tmp_path):
  params = MagicMock()
  values = {"NavDestination": {"latitude": 1.0, "longitude": 2.0}}
  params.get.side_effect = values.get
  params.remove.side_effect = lambda k: values.pop(k, None)
  marker = str(tmp_path / "boot")
  assert m.forget_last_boot_destination(params, marker) is True and "NavDestination" not in values
  values["NavDestination"] = {"latitude": 1.0, "longitude": 2.0}
  assert m.forget_last_boot_destination(params, marker) is False and "NavDestination" in values  # navd restarted: kept
