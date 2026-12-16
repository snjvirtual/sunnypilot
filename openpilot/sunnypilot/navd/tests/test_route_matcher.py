"""The route matcher on simulated drives: GPS drift beside a motorway, an exit taken or missed, a tunnel, a city turn, the wrong way;
and what the route says ahead (limits, the exit ramp, curves)."""
import math
import random

import numpy as np
import pytest

from openpilot.sunnypilot.navd import route_matcher as rm

LAT0, LON0 = 25.0, 121.5
M_LAT = 111_195.0
M_LON = M_LAT * math.cos(math.radians(LAT0))


def ll(x: float, y: float) -> list[float]:
  """(longitude, latitude) of a point x m east and y m north of the origin."""
  return [LON0 + x / M_LON, LAT0 + y / M_LAT]


def xy(lon: float, lat: float) -> tuple[float, float]:
  return (lon - LON0) * M_LON, (lat - LAT0) * M_LAT


def line(x0, y0, x1, y1, step=50.0):
  n = max(1, int(math.hypot(x1 - x0, y1 - y0) // step))
  return [ll(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(n + 1)]


def step(coords, mtype, modifier="", motorway=False, intersections=None, name="", duration=60.0):
  inters = intersections if intersections is not None else [{"location": coords[0], "bearings": [0, 180], "entry": [True, False],
                                                             "classes": ["motorway"] if motorway else []}]
  return {"geometry": {"coordinates": coords}, "maneuver": {"type": mtype, "modifier": modifier}, "intersections": inters,
          "name": name, "duration": duration, "distance": 0.0}


def limits_for(coords_count, kph):
  return [{"speed": kph, "unit": "km/h"} if kph else {"unknown": True}] * (coords_count - 1)


def motorway_with_exit():
  """North on a motorway for 3 km (100 km/h), an exit ramp bending east for ~400 m (no limit known), then a 50 km/h road east."""
  a = line(0, 0, 0, 3000)
  ramp = [ll(0, 3000)] + [ll(150 * (1 - math.cos(t)), 3000 + 150 * math.sin(t)) for t in np.linspace(0.1, math.pi / 2, 12)]
  road = line(150, 3150, 2150, 3150)
  exit_junction = {"location": ll(0, 3000), "bearings": [0, 20, 180], "entry": [True, True, False], "in": 2, "out": 1,
                   "classes": ["motorway"]}
  steps = [step(a, "depart", motorway=True),
           step(ramp, "off ramp", "slight right", motorway=True, intersections=[exit_junction]),
           step(road, "turn", "right", name="Road"),
           step([road[-1], road[-1]], "arrive", intersections=[])]
  points = len(a) + len(ramp) - 1 + len(road) - 1
  annotation = limits_for(len(a), 100) + limits_for(len(ramp), 0) + limits_for(len(road), 50)
  assert len(annotation) == points - 1
  return [{"steps": steps, "annotation": {"maxspeed": annotation}}]


def city_route():
  """North 1 km on a street, right turn, east 1 km (40 km/h)."""
  a = line(0, 0, 0, 1000, step=20)
  b = line(0, 1000, 1000, 1000, step=20)
  cross = {"location": ll(0, 500), "bearings": [0, 90, 180, 270], "entry": [True, True, False, True], "classes": []}
  steps = [step(a, "depart", intersections=[{"location": a[0], "bearings": [0], "entry": [True]}, cross]),
           step(b, "turn", "right", intersections=[{"location": b[0], "bearings": [0, 90, 180, 270], "entry": [True] * 3 + [False]}]),
           step([b[-1], b[-1]], "arrive", intersections=[])]
  annotation = limits_for(len(a) + len(b) - 1, 40)
  return [{"steps": steps, "annotation": {"maxspeed": annotation}}]


def fix(x, y, acc=5.0, bearing=0.0, speed=25.0, age=0.1):
  lon, lat = ll(x, y)
  return rm.GpsFix(lat, lon, acc, bearing, speed, age)


def drive(matcher, positions, v=25.0, acc=5.0, noise=0.0, bearing_of=None, gps_ok=lambda i: True, seed=1):
  """positions: true (x, y) each second. Returns the results."""
  rng = random.Random(seed)
  results = []
  for i, (x, y) in enumerate(positions):
    if i:
      px, py = positions[i - 1]
      bearing = math.degrees(math.atan2(x - px, y - py)) % 360
    else:
      bearing = bearing_of if bearing_of is not None else 0.0
    gps = fix(x + rng.gauss(0, noise), y + rng.gauss(0, noise), acc, bearing, v) if gps_ok(i) else None
    results.append(matcher.update(1.0, v, None, gps))
  return results


# ---------------------------------------------------------------------------------------------------- the model


def test_the_model_follows_navds_steps_and_maps_the_limits():
  legs = motorway_with_exit()
  model = rm.RouteModel.from_legs(legs)
  assert [s.maneuver_type for s in model.steps] == ["depart", "off ramp", "turn", "arrive"]
  assert model.steps[0].motorway and not model.steps[2].motorway
  assert model.steps[0].end == pytest.approx(3000, abs=5) and model.steps[1].start == model.steps[0].end
  assert model.limit_at(1000) == pytest.approx(100 / 3.6)
  assert model.limit_at(model.steps[1].start + 100) == pytest.approx(50 / 3.6)  # the ramp: the road it leads to
  assert model.limit_at(model.steps[2].start + 500) == pytest.approx(50 / 3.6)
  assert model.junction_near(3000) and not model.junction_near(1000)


def test_a_wrong_annotation_count_means_no_limits_not_wrong_ones():
  legs = motorway_with_exit()
  legs[0]["annotation"]["maxspeed"] = legs[0]["annotation"]["maxspeed"][:-3]
  model = rm.RouteModel.from_legs(legs)
  assert model.limit_at(1000) == 0.0


def test_two_legs_drop_the_middle_arrive_like_navd():
  a, b = line(0, 0, 0, 1000), line(0, 1000, 0, 2000)
  legs = [{"steps": [step(a, "depart"), step([a[-1], a[-1]], "arrive", intersections=[])], "annotation": {"maxspeed": limits_for(len(a), 60)}},
          {"steps": [step(b, "depart"), step([b[-1], b[-1]], "arrive", intersections=[])], "annotation": {"maxspeed": limits_for(len(b), 80)}}]
  model = rm.RouteModel.from_legs(legs)
  assert [s.maneuver_type for s in model.steps] == [s["maneuver"]["type"] for s in rm.leg_steps(legs)] == ["depart", "depart", "arrive"]
  assert model.limit_at(500) == pytest.approx(60 / 3.6) and model.limit_at(1500) == pytest.approx(80 / 3.6)
  assert model.length == pytest.approx(2000, abs=5)


def test_maxspeed_units():
  assert rm.maxspeed_ms({"speed": 100, "unit": "km/h"}) == pytest.approx(27.78, abs=0.01)
  assert rm.maxspeed_ms({"speed": 65, "unit": "mph"}) == pytest.approx(29.06, abs=0.01)
  assert math.isnan(rm.maxspeed_ms({"unknown": True})) and math.isnan(rm.maxspeed_ms({"none": True}))


def test_the_next_limit_and_where_it_starts():
  model = rm.RouteModel.from_legs(motorway_with_exit())
  v, d = model.next_limit(2500)
  assert v == pytest.approx(50 / 3.6) and d == pytest.approx(500, abs=10)  # the exit ramp: the road ahead's limit
  assert model.next_limit(model.steps[2].start + 100) == (0.0, 0.0)


def test_curve_targets_slow_for_the_ramp_and_the_corner_not_the_straight():
  model = rm.RouteModel.from_legs(motorway_with_exit())
  assert model.curve_targets(100, horizon=2000) == []  # 2 km of straight motorway
  targets = model.curve_targets(2200, horizon=2000)
  assert targets and targets[0][0] == pytest.approx(800, abs=20) and targets[0][1] <= rm.RAMP_ENTRY_V  # the ramp entry
  ramp_curve = [v for d, v in targets if 800 < d < 1300]
  assert ramp_curve and min(ramp_curve) < 60 / 3.6  # the 150 m radius bend: ~17 m/s at 2 m/s^2
  city = rm.RouteModel.from_legs(city_route())
  corner = city.curve_targets(700, horizon=600)
  assert len(corner) == 1 and corner[0][0] == pytest.approx(300, abs=30) and corner[0][1] < 35 / 3.6  # the corner, once


# ---------------------------------------------------------------------------------------------------- matching


def test_gps_drift_beside_the_motorway_is_not_leaving_it():
  model = rm.RouteModel.from_legs(motorway_with_exit())
  m = rm.RouteMatcher(model)
  # 25 m/s north; from 600 m to 1600 m the GPS puts the car on a road 60 m to the east (a frontage road), accuracy 15 m
  positions = [(0, 25 * t) for t in range(80)]
  fixes = [(60 if 600 < y < 1600 else 0, y) for x, y in positions]
  results = []
  for x, y in fixes:
    results.append(m.update(1.0, 25.0, None, fix(x, y, acc=15.0, bearing=0.0)))
  assert all(r.on_route for r in results)
  assert results[-1].progress == pytest.approx(25 * 79, abs=40)
  assert results[40].motorway and model.limit_at(results[40].progress) == pytest.approx(100 / 3.6)  # never the 50 of the road beside


def test_taking_an_exit_the_route_does_not_take_is_seen_within_seconds():
  # the route goes straight on: a motorway 6 km north with an exit (a junction) at 3 km
  a = line(0, 0, 0, 6000)
  junction = {"location": ll(0, 3000), "bearings": [0, 20, 180], "entry": [True, True, False], "classes": ["motorway"]}
  legs = [{"steps": [step(a, "depart", motorway=True, intersections=[
    {"location": a[0], "bearings": [0], "entry": [True], "classes": ["motorway"]}, junction]),
    step([a[-1], a[-1]], "arrive", intersections=[])], "annotation": {"maxspeed": limits_for(len(a), 100)}}]
  m = rm.RouteMatcher(rm.RouteModel.from_legs(legs))
  positions = [(0, 25 * t) for t in range(121)]  # to 3000 m
  positions += [(15 * t, 3000 + 20 * t) for t in range(1, 30)]  # the car takes the exit, veering north-east
  results = drive(m, positions, acc=8.0)
  off = [i for i, r in enumerate(results) if not r.on_route]
  assert off and off[0] - 120 <= 8  # seen within 8 s of the exit
  assert all(r.on_route for r in results[:121])


def test_a_long_tunnel_is_dead_reckoned_and_not_rerouted():
  model = rm.RouteModel.from_legs(motorway_with_exit())
  m = rm.RouteMatcher(model)
  positions = [(0, 25 * t) for t in range(100)]
  in_tunnel = lambda i: not (20 <= i < 80)  # noqa: E731  60 s, 1.5 km without GPS
  results = drive(m, positions, gps_ok=in_tunnel, acc=5.0)
  assert all(r.on_route for r in results)
  assert all(r.dead_reckoning for r in results[20:80]) and not results[85].dead_reckoning
  assert results[79].progress == pytest.approx(25 * 79, abs=30)  # carried by the wheel speed


def test_a_poor_fix_out_of_a_tunnel_does_not_reroute():
  model = rm.RouteModel.from_legs(city_route())
  m = rm.RouteMatcher(model)
  positions = [(0, 10 * t) for t in range(60)]
  results = []
  for i, (x, y) in enumerate(positions):
    if 10 <= i < 30:
      gps = None
    elif 30 <= i < 34:
      gps = fix(x + 45, y, acc=20.0, bearing=60.0, speed=10.0)  # the first fixes after the tunnel: way off, wrong bearing
    else:
      gps = fix(x, y, acc=5.0, bearing=0.0, speed=10.0)
    results.append(m.update(1.0, 10.0, None, gps))
  assert all(r.on_route for r in results)


def test_city_gps_noise_never_reroutes():
  model = rm.RouteModel.from_legs(city_route())
  m = rm.RouteMatcher(model)
  positions = [(0, 10 * t) for t in range(100)] + [(10 * t, 1000) for t in range(1, 90)]
  results = drive(m, positions, v=10.0, acc=12.0, noise=12.0)
  assert all(r.on_route for r in results)
  assert results[-1].progress == pytest.approx(1000 + 890, abs=40)


def test_turning_off_where_the_route_goes_straight_is_seen():
  model = rm.RouteModel.from_legs(city_route())
  m = rm.RouteMatcher(model)
  positions = [(0, 10 * t) for t in range(51)] + [(-10 * t, 500) for t in range(1, 20)]  # turns left at 500 m
  results = drive(m, positions, v=10.0, acc=6.0)
  off = [i for i, r in enumerate(results) if not r.on_route]
  assert off and off[0] - 50 <= 8


def test_the_heading_from_the_gyro_shows_the_turn_before_the_gps_does():
  model = rm.RouteModel.from_legs(city_route())
  m = rm.RouteMatcher(model)
  for t in range(30):
    m.update(1.0, 10.0, 0.0, fix(0, 10 * t, acc=5, bearing=0.0, speed=10.0))
  assert m.heading == pytest.approx(0.0, abs=1)
  m.update(1.0, 10.0, math.radians(-90), None)  # a left turn, GPS lost
  assert m.heading == pytest.approx(270.0, abs=1)


def test_driving_the_wrong_way_is_off_the_route():
  model = rm.RouteModel.from_legs(city_route())
  m = rm.RouteMatcher(model)
  for t in range(20):
    m.update(1.0, 10.0, None, fix(0, 10 * t, acc=5, bearing=0.0, speed=10.0))
  results = [m.update(1.0, 10.0, None, fix(0, 200 - 10 * t, acc=5, bearing=180.0, speed=10.0)) for t in range(1, 10)]
  assert not results[-1].on_route


def test_bearing_rate_estimate():
  assert rm.bearing_rate_estimate(0.1, 30.0, 10.0) == 0.1  # the gyro wins
  assert rm.bearing_rate_estimate(None, 90.0, 10.0) < 0  # steering left (positive in openpilot) = the bearing falls
  assert rm.bearing_rate_estimate(None, None, 10.0) is None
  assert rm.bearing_rate_estimate(None, 30.0, 0.0) is None


def test_fixes_inside_a_tunnel_the_route_marks_are_ignored():
  a = line(0, 0, 0, 3000)
  inters = [{"location": a[0], "bearings": [0], "entry": [True], "classes": []},
            {"location": ll(0, 1000), "bearings": [0, 180], "entry": [True, False], "classes": ["tunnel"]},
            {"location": ll(0, 2000), "bearings": [0, 180], "entry": [True, False], "classes": []}]
  legs = [{"steps": [step(a, "depart", intersections=inters), step([a[-1], a[-1]], "arrive", intersections=[])],
           "annotation": {"maxspeed": limits_for(len(a), 80)}}]
  model = rm.RouteModel.from_legs(legs)
  assert model.tunnels and model.tunnels[0][0] == pytest.approx(1000, abs=60) and model.tunnels[0][1] == pytest.approx(2000, abs=60)
  m = rm.RouteMatcher(model)
  results = []
  for t in range(110):
    y = 20.0 * t
    x = 80.0 if 1050 < y < 1950 else 0.0  # in the tunnel the receiver reports a "good" fix 80 m off, heading away
    bearing = 45.0 if 1050 < y < 1950 else 0.0
    results.append(m.update(1.0, 20.0, None, fix(x, y, acc=8.0, bearing=bearing, speed=20.0)))
  assert all(r.on_route for r in results)
  assert any(r.dead_reckoning and r.tunnel for r in results)
  assert results[-1].progress == pytest.approx(20.0 * 109, abs=30)


# ---------------------------------------------------------------------------------------------------- junctions, lights, blind corners

def corner_then_light():
  """North 600 m, a right-angle corner east (radius ~30 m), a traffic light 40 m after the corner, then east 600 m to a T-junction
  where the route turns left (end of road). A straight-ahead light at 300 m on the first street, with a side road to the right."""
  a = line(0, 0, 0, 600, step=10)
  corner = [ll(30 - 30 * math.cos(t), 600 + 30 * math.sin(t)) for t in np.linspace(0.1, math.pi / 2, 8)]
  b = line(30, 630, 630, 630, step=10)
  c = line(630, 630, 630, 1000, step=10)
  straight_light = {"location": ll(0, 300), "bearings": [0, 90, 180], "entry": [True, True, False], "in": 2, "out": 0,
                    "traffic_signal": True}
  blind_light = {"location": ll(70, 630), "bearings": [90, 180, 270], "entry": [True, True, False], "in": 2, "out": 0,
                 "traffic_signal": True}
  steps = [step(a + corner[1:], "depart", intersections=[{"location": a[0], "bearings": [0], "entry": [True], "out": 0}, straight_light]),
           step(b, "turn", "right", intersections=[{"location": b[0], "bearings": [90, 180], "entry": [True, False], "in": 1, "out": 0},
                                                   blind_light]),
           step(c, "end of road", "left", intersections=[{"location": c[0], "bearings": [0, 180, 270], "entry": [True, True, False],
                                                          "in": 2, "out": 0}]),
           step([c[-1], c[-1]], "arrive", intersections=[])]
  for st, (before, after) in zip(steps, [(0, 0), (0, 90), (90, 0), (0, 0)], strict=True):
    st["maneuver"]["bearing_before"], st["maneuver"]["bearing_after"] = before, after
  return [{"steps": steps}]


def test_branch_sides_relative_to_the_way_the_route_arrives():
  assert rm.branch_sides({"bearings": [0, 90, 180], "entry": [True, True, False], "in": 2}) == (False, True)  # northbound: east = right
  assert rm.branch_sides({"bearings": [0, 270, 180], "entry": [True, True, False], "in": 2}) == (True, False)
  assert rm.branch_sides({"bearings": [0, 90, 180], "entry": [True, False, False], "in": 2}) == (False, False)  # one-way: not enterable
  assert rm.branch_sides({"bearings": [0], "entry": [True]}) == (False, False)  # the departure point


def test_lights_branches_and_turns_along_the_route():
  model = rm.RouteModel.from_legs(corner_then_light())
  assert len(model.signals) == 2
  assert model.signal_distance(100) == pytest.approx(200, abs=15)
  assert model.branch_distance(250, "right") == pytest.approx(50, abs=15) and model.branch_distance(250, "left") == rm.NONE_DISTANCE
  turn = model.nearest_turn(model.steps[1].start - 30)
  assert turn is not None and turn[1] == "right" and turn[2] == pytest.approx(90) and turn[0] == pytest.approx(30, abs=1)
  t_junction = model.nearest_turn(model.steps[2].start + 10)
  assert t_junction[1] == "left" and t_junction[2] == pytest.approx(-90)
  assert model.nearest_turn(100) is None


def test_a_light_round_a_corner_slows_the_approach_a_straight_one_does_not():
  model = rm.RouteModel.from_legs(corner_then_light())
  blind_at = model.signals[1]
  assert model.sight_distance(model.signals[0]) >= rm.SIGHT_MAX  # 300 m up a straight street: in view
  assert model.sight_distance(blind_at) < 80  # 40 m past a right-angle corner: hidden until the corner
  sight = model.sight_distance(blind_at)
  targets = model.curve_targets(blind_at - 400, horizon=600)
  v_sight = math.sqrt(2 * rm.SIGHT_DECEL * sight)
  assert any(v == pytest.approx(v_sight) and d == pytest.approx(400 - sight, abs=1) for d, v in targets)  # stoppable from where it shows
  straight = model.curve_targets(20, horizon=400)
  assert all(d > 400 for d, _ in straight) or straight == []  # no slowdown for the light in plain view


def test_a_t_junction_on_the_route_is_a_slow_point():
  model = rm.RouteModel.from_legs(corner_then_light())
  end_of_road = model.steps[2].start
  targets = model.curve_targets(end_of_road - 300, horizon=400)
  assert any(abs(d - 300) < 5 and v == pytest.approx(rm.END_OF_ROAD_V) for d, v in targets)


def test_spiral_ramps_get_a_gentler_curve_speed():
  model = rm.RouteModel.from_legs(motorway_with_exit())
  ramp = model.steps[1]
  targets = model.curve_targets(ramp.start - 100, horizon=600)
  ramp_curve = [v for d, v in targets if 100 < d < 100 + (ramp.end - ramp.start)]
  assert min(ramp_curve) <= math.sqrt(rm.RAMP_A_LAT * 150) + 0.5  # 150 m radius at 1.6 m/s^2 instead of 2.0


def test_the_ramp_share_of_the_curve_limit_is_a_setting():
  model = rm.RouteModel.from_legs(motorway_with_exit())
  ramp = model.steps[1]

  def ramp_min(**kwargs):
    targets = model.curve_targets(ramp.start - 100, horizon=600, **kwargs)
    return min(v for d, v in targets if 100 < d < 100 + (ramp.end - ramp.start))

  gentle = ramp_min()  # defaults: 2.0 and 0.8, as before
  same = ramp_min(ramp_factor=1.0)
  assert same > gentle and abs(same / gentle - (1.0 / 0.8) ** 0.5) < 0.02
  faster = ramp_min(a_lat=2.8, ramp_factor=0.9)  # the new default settings
  assert faster > gentle and abs(faster / gentle - (2.8 * 0.9 / 1.6) ** 0.5) < 0.02


def test_back_on_the_route_after_leaving_it_counts_as_on_it_again():
  # without internet there is no new route: a detour that comes back onto the route further on picks the guidance up again
  m = rm.RouteMatcher(rm.RouteModel.from_legs(city_route()))
  out = [(0.0, 10.0 * i) for i in range(20)]  # north on the route to 190 m
  detour = [(15.0 * i, 190.0) for i in range(1, 15)]  # east, away from it, 210 m
  back = [(210.0, 190.0 + 15.0 * i) for i in range(1, 20)]  # a parallel street north
  join = [(210.0 - 15.0 * i, 475.0) for i in range(1, 15)]  # west, back to the route
  north = [(0.0, 475.0 + 10.0 * i) for i in range(1, 15)]  # north on the route again
  results = drive(m, out + detour + back + join + north, v=10.0)
  assert any(not r.on_route for r in results)
  assert results[-1].on_route and results[-1].progress == pytest.approx(615, abs=30)
