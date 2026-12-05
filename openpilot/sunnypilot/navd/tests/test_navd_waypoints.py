"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Waypoints on top of comma's navd: setNavRoute, the Mapbox request, multi-leg routes and passed waypoints.
"""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from openpilot.selfdrive.navigation.navd import RECOMPUTE_HOLD
from openpilot.sunnypilot.navd.navd import RouteEngineSP, leg_steps
from openpilot.sunnypilot.navd.waypoints import MAX_WAYPOINTS, param_with_waypoints, parse_waypoints, waypoints_from_param

DISTANCE = 111.195  # Mapbox's length of 0.001 degrees at the equator


def step(start, end, maneuver='turn'):
  return {'geometry': {'coordinates': [start, end]}, 'distance': DISTANCE, 'duration': 10, 'maneuver': {'type': maneuver},
          'bannerInstructions': [{'distanceAlongGeometry': 100, 'primary': {'text': 'Go', 'type': maneuver, 'modifier': 'straight'}}]}


def arrive(point):
  return {'geometry': {'coordinates': [point, point]}, 'distance': 0, 'duration': 0, 'maneuver': {'type': 'arrive'}, 'bannerInstructions': []}


def mapbox_response(legs):
  response = MagicMock(status_code=200)
  response.json.return_value = {'routes': [{'legs': [{'steps': steps} for steps in legs]}]}
  return response


# ego (0, 0) -> stop (0.002, 0) -> destination (0.004, 0), along the equator
TWO_LEGS = [
  [step([0, 0], [0.001, 0], 'depart'), step([0.001, 0], [0.002, 0]), arrive([0.002, 0])],
  [step([0.002, 0], [0.003, 0], 'depart'), step([0.003, 0], [0.004, 0]), arrive([0.004, 0])],
]
ONE_LEG = [[step([0, 0], [0.002, 0], 'depart'), step([0.002, 0], [0.004, 0]), arrive([0.004, 0])]]


def route_engine(values):
  params = MagicMock()
  params.get.side_effect = values.get
  params.remove.side_effect = lambda key: values.pop(key, None)
  params.put.side_effect = values.__setitem__
  sm = MagicMock()
  sm.valid = dict.fromkeys(('gpsLocation', 'gpsLocationExternal'), True)
  sm.logMonoTime = dict.fromkeys(sm.valid, time.monotonic_ns())
  sm.recv_time = dict.fromkeys(sm.valid, time.monotonic())
  sm.__getitem__.return_value = SimpleNamespace(hasFix=True, latitude=0, longitude=0, bearingDeg=90)
  with patch('openpilot.selfdrive.navigation.navd.Api') as api:
    api.return_value.get_token.return_value = 'test-token'
    engine = RouteEngineSP(sm, MagicMock(), params=params)
  engine.last_position, engine.last_bearing = (0, 0), 90
  return engine


class TestWaypointParam(unittest.TestCase):
  def test_parse(self):
    self.assertEqual(parse_waypoints(None), [])
    self.assertEqual(parse_waypoints([{'latitude': 1, 'longitude': 2}]), [{'latitude': 1.0, 'longitude': 2.0, 'via': False}])
    self.assertEqual(parse_waypoints([{'latitude': 1, 'longitude': 2, 'via': True}])[0]['via'], True)
    for invalid in ('x', [1], [{'latitude': 91, 'longitude': 0}], [{'latitude': True, 'longitude': 0}],
                    [{'latitude': float('nan'), 'longitude': 0}], [{'latitude': 0, 'longitude': 0, 'via': 'yes'}],
                    [{'latitude': 0, 'longitude': 0}] * (MAX_WAYPOINTS + 1)):
      self.assertIsNone(parse_waypoints(invalid), invalid)

  def test_round_trip(self):
    destination = {'latitude': 0, 'longitude': 0.004, 'waypoints': [{'latitude': 0, 'longitude': 0.002, 'via': True}]}
    waypoints = waypoints_from_param(destination)
    self.assertEqual(waypoints, ((0.002, 0.0, True),))
    self.assertEqual(param_with_waypoints(destination, waypoints), destination)
    self.assertEqual(param_with_waypoints(destination, ()), {'latitude': 0, 'longitude': 0.004})
    self.assertEqual(waypoints_from_param({'latitude': 0, 'longitude': 0}), ())
    self.assertEqual(waypoints_from_param(None), ())

  def test_leg_steps_drop_intermediate_arrivals(self):
    steps = leg_steps([{'steps': legs} for legs in TWO_LEGS])
    self.assertEqual([s['maneuver']['type'] for s in steps], ['depart', 'turn', 'depart', 'turn', 'arrive'])


class TestRouteEngineWaypoints(unittest.TestCase):
  def test_without_waypoints_the_request_is_upstreams(self):
    values = {'NavDestination': {'latitude': 0, 'longitude': 0.004}}
    engine = route_engine(values)
    with patch('requests.get', return_value=mapbox_response(ONE_LEG)) as get:
      engine.recompute_route(gps_ok=True)
    self.assertTrue(get.call_args.args[0].endswith('/driving-traffic/0,0;0.004,0'))
    self.assertEqual(get.call_args.kwargs['params']['waypoints'], '0;1')  # start and destination are the legs' ends

  def test_request_with_a_stop_and_a_via_point(self):
    values = {'NavDestination': {'latitude': 0, 'longitude': 0.004, 'waypoints': [
      {'latitude': 0, 'longitude': 0.001, 'via': True}, {'latitude': 0, 'longitude': 0.002, 'via': False}]}}
    engine = route_engine(values)
    with patch('requests.get', return_value=mapbox_response(TWO_LEGS)) as get:
      engine.recompute_route(gps_ok=True)

    self.assertTrue(get.call_args.args[0].endswith('/driving-traffic/0,0;0.001,0.0;0.002,0.0;0.004,0'))
    options = get.call_args.kwargs['params']
    self.assertEqual(options['waypoints'], '0;2;3')  # the via point (index 1) is not a leg boundary
    self.assertEqual(len(engine.route), 5)

  def test_follows_both_legs_through_the_stop(self):
    values = {'NavDestination': {'latitude': 0, 'longitude': 0.004, 'waypoints': [{'latitude': 0, 'longitude': 0.002}]}}
    engine = route_engine(values)
    with patch('requests.get', return_value=mapbox_response(TWO_LEGS)):
      engine.recompute_route(gps_ok=True)

    for position, expected_step in [((0.0012, 0), 1), ((0.0022, 0), 2), ((0.0032, 0), 3)]:
      engine.last_position = position
      engine.send_instruction()
      self.assertEqual(engine.step_idx, expected_step, position)
    instruction = engine.pm.send.call_args.args[1].navInstruction
    self.assertAlmostEqual(instruction.distanceRemaining, DISTANCE * 0.8, delta=1)

  def test_passed_waypoint_is_dropped_without_a_new_request(self):
    values = {'NavDestination': {'latitude': 0, 'longitude': 0.004, 'waypoints': [{'latitude': 0, 'longitude': 0.002}]}}
    engine = route_engine(values)
    with patch('requests.get', return_value=mapbox_response(TWO_LEGS)):
      engine.recompute_route(gps_ok=True)

    engine.last_position = (0.0021, 0)  # 11 m past the stop
    engine.recompute_hold = 0
    with patch('requests.get') as get:
      engine.recompute_route(gps_ok=True)
      get.assert_not_called()
    self.assertEqual(values['NavDestination'], {'latitude': 0, 'longitude': 0.004})
    self.assertEqual(engine.nav_waypoints, ())

  def test_reroute_skips_passed_waypoints(self):
    values = {'NavDestination': {'latitude': 0, 'longitude': 0.004, 'waypoints': [
      {'latitude': 0, 'longitude': 0.001, 'via': True}, {'latitude': 0, 'longitude': 0.003, 'via': True}]}}
    engine = route_engine(values)
    with patch('requests.get', return_value=mapbox_response(ONE_LEG)):
      engine.recompute_route(gps_ok=True)

    engine.last_position = (0.001, 0)  # at the first via point: passed
    engine.recompute_route(gps_ok=True)
    engine.last_position = (0.0015, 0.001)  # then 111 m off route: reroute through the second via point only
    engine.recompute_hold = 0
    engine.reroute_counter = 10
    with patch('requests.get', return_value=mapbox_response(ONE_LEG)) as get:
      engine.recompute_route(gps_ok=True)
    self.assertTrue(get.call_args.args[0].endswith('/driving-traffic/0.0015,0.001;0.003,0.0;0.004,0'))

  def test_new_waypoints_for_the_same_destination_recompute(self):
    values = {'NavDestination': {'latitude': 0, 'longitude': 0.004}}
    engine = route_engine(values)
    with patch('requests.get', return_value=mapbox_response(ONE_LEG)):
      engine.recompute_route(gps_ok=True)

    values['NavDestination'] = {'latitude': 0, 'longitude': 0.004, 'waypoints': [{'latitude': 0.001, 'longitude': 0.002}]}
    engine.recompute_hold = 0
    with patch('requests.get', return_value=mapbox_response(TWO_LEGS)) as get:
      engine.recompute_route(gps_ok=True)
    get.assert_called_once()
    self.assertEqual(engine.recompute_hold, RECOMPUTE_HOLD)

    values['NavDestination'] = {'latitude': 0, 'longitude': 0.004}  # and back without them (comma's setNavDestination)
    engine.recompute_hold = 0
    with patch('requests.get', return_value=mapbox_response(ONE_LEG)) as get:
      engine.recompute_route(gps_ok=True)
    get.assert_called_once()
    self.assertEqual(engine.nav_waypoints, ())

  def test_cleared_destination_clears_waypoints(self):
    values = {'NavDestination': {'latitude': 0, 'longitude': 0.004, 'waypoints': [{'latitude': 0.001, 'longitude': 0.002}]}}
    engine = route_engine(values)
    with patch('requests.get', return_value=mapbox_response(TWO_LEGS)):
      engine.recompute_route(gps_ok=True)
    values.pop('NavDestination')
    engine.recompute_route(gps_ok=True)
    self.assertIsNone(engine.route)
    self.assertEqual(engine.nav_waypoints, ())




def test_off_route_distance_scales_with_the_gps_accuracy():
  """A fix with 94 m accuracy made every position look 25 m off the route: reroutes every ~15 s on the first minutes of a drive."""
  import numpy as np

  from openpilot.sunnypilot.navd import navd as m

  def engine(accuracy, offset_m):
    e = m.RouteEngineSP.__new__(m.RouteEngineSP)
    e.route = [object(), object()]
    e.step_idx = 0
    e.route_geometry = [np.array([[121.0, 25.0], [121.0, 25.01]]), np.array([[121.0, 25.01], [121.0, 25.02]])]
    e.last_position = (121.0 + offset_m / 100_900.0, 25.005)  # east of the route by offset_m metres
    e.last_accuracy = accuracy
    e.reroute_counter = 0
    return e

  def seconds_until_reroute(e, limit=10):
    for n in range(1, limit + 1):
      if e.should_recompute():
        return n
    return None

  assert seconds_until_reroute(engine(accuracy=3.0, offset_m=40)) == 4  # good GPS, really off: as upstream (after > 3 s)
  assert seconds_until_reroute(engine(accuracy=94.0, offset_m=60)) is None  # poor fix: 60 m is within its error
  assert seconds_until_reroute(engine(accuracy=94.0, offset_m=200)) == 4  # but a real detour still counts
  assert engine(accuracy=0.0, offset_m=0).reroute_distance() == m.REROUTE_DISTANCE  # unknown accuracy: upstream's 25 m
  assert engine(accuracy=1000.0, offset_m=0).reroute_distance() == m.REROUTE_MAX_DISTANCE  # capped
  e = engine(accuracy=3.0, offset_m=10)
  e.reroute_counter = 2
  e.should_recompute()
  assert e.reroute_counter == 0  # back on the route: the count restarts
  e = engine(accuracy=3.0, offset_m=0)
  e.step_idx = 1
  assert e.should_recompute() is False  # last segment
  e.step_idx = None
  assert e.should_recompute() is True
