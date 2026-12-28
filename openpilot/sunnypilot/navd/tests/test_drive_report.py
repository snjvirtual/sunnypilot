"""tools/c3xl_drive_report: the drive analysis, on synthetic log events (the real logs are only on the device and the PC)."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
import c3xl_drive_report as rep


class Ev:
  def __init__(self, which, t, **fields):
    self._which, self.logMonoTime = which, int(t * 1e9)
    # logMessage is plain text in the real events, everything else a struct
    setattr(self, which, fields["logMessage"] if which == "logMessage" else NS(**fields))

  def which(self):
    return self._which


def coords(*pts):
  return [NS(latitude=a, longitude=b) for a, b in pts]


def lead(present, d=30.0, y=0.0, v=5.0, radar=True):
  return NS(present=present, dRel=d, yRel=y, vLead=v, radar=radar)  # this build's field is `present`


def drive():
  """100 s: 10 m/s, GPS along a line; a route that is 5 km long; a stop behind a lead with the wheel turned left."""
  evs = []
  for i in range(100):
    t = float(i)
    v = 10.0 if i < 60 or i > 80 else 1.0
    steer = 20.0 if 62 <= i <= 70 else 0.0
    evs.append(Ev("carState", t, vEgo=v, steeringAngleDeg=steer, leftBlinker=False, rightBlinker=False, brakePressed=False))
    evs.append(Ev("gpsLocationExternal", t, latitude=25.0 + i * 1e-4, longitude=121.5, speed=v, hasFix=True, horizontalAccuracy=3.0))
    evs.append(Ev("radarState", t, leadOne=lead(40 <= i <= 90, 12), leadTwo=lead(50 <= i <= 55, 40.0 if i != 52 else 12.5)))
    evs.append(Ev("navInstruction", t, distanceRemaining=5000.0 - i * 10, timeRemaining=600.0 - i, maneuverDistance=30.0 if 62 <= i <= 70 else 500.0,
                  maneuverModifier="left", maneuverPrimaryText="Turn left"))
  evs.append(Ev("navRoute", 0.5, coordinates=coords((25.0, 121.5), (25.02, 121.5), (25.04, 121.5))))
  evs.append(Ev("navRoute", 50.0, coordinates=coords((25.005, 121.5), (25.02, 121.5), (25.04, 121.5))))
  for i, pid in enumerate((100, 100, 100, 200, 200, 300)):  # mapbox_map restarts twice
    evs.append(Ev("managerState", 10.0 * i, processes=[NS(name="mapbox_map", pid=pid, running=pid != 200, shouldBeRunning=True),
                                                       NS(name="ui", pid=7, running=True, shouldBeRunning=True)]))
  for _ in range(5):
    evs.append(Ev("logMessage", 20.0, logMessage=json.dumps({"level": 30, "msg": "mapbox_map: HTTP 429", "ctx": {"daemon": "mapbox_map"}})))
  evs.append(Ev("logMessage", 21.0, logMessage=json.dumps({"level": 20, "msg": "just info"})))
  evs.append(Ev("logMessage", 23.0, logMessage=json.dumps({"levelnum": 40, "msg": "navd: route failed", "name": "navd"})))
  evs.append(Ev("logMessage", 24.0, logMessage=json.dumps({"level": "WARNING", "msg": "string level", "ctx": {"daemon": "ui"}})))
  evs.append(Ev("logMessage", 22.0, logMessage="not json"))
  lines = [NS(y=[-1.8]), NS(y=[-1.7]), NS(y=[1.9]), NS(y=[3.4])]
  for i in range(0, 100, 2):
    evs.append(Ev("modelV2", float(i), laneLines=[NS(y=[-3.5]), *lines[1:3], NS(y=[5.0])], laneLineProbs=[0.1, 0.2, 0.9, 0.1]))
  return evs


def analysis():
  a = rep.Analysis()
  for e in drive():
    a.add(e)
  return a


def test_overview_and_gps():
  o = analysis().overview()
  assert o["max_kph"] == 36 and o["gps_fix_pct"] == 100 and 0.5 < o["odometer_km"] < 1.0 and o["stopped_pct"] == 0


def test_navigation_numbers_and_the_route_start_is_compared_with_the_car():
  n = analysis().navigation()
  assert n["distinct_routes"] == 2 and n["route_messages"] == 2
  assert n["route_km_first"] == 4.45 and n["route_km_last"] == 3.89 or n["route_km_first"] > n["route_km_last"]
  assert n["first_distance_remaining_km"] == 5.0 and n["last_distance_remaining_km"] == 4.01 and n["distance_remaining_jumps_up"] == 0
  assert n["destination"] == [25.04, 121.5]
  assert "driven_km_while_routing" in n and "remaining_fell_km" in n


def test_a_restarting_process_and_the_repeated_warning_are_found():
  a = analysis()
  p = a.processes()
  assert p["mapbox_map"]["restarts"] == 2 and p["mapbox_map"]["not_running_samples"] >= 1 and "ui" not in p
  assert {x["message"] for x in a.log_problems()} == {"mapbox_map: HTTP 429", "navd: route failed", "string level"}
  top = a.log_problems()[0]
  assert top["count"] == 5 and "HTTP 429" in top["message"] and top["daemon"] == "mapbox_map"
  assert all("just info" not in x["message"] for x in a.log_problems())  # only warnings and worse


def test_two_leads_are_told_apart_from_one_car_seen_twice():
  s = analysis().leads_summary()
  assert s["lead_one_pct"] == 51 and s["lead_two_pct"] == 6 and s["both_pct"] == 6
  assert s["both_but_look_like_one_car_pct"] == 1  # frame 52: both within 3 m and 1.5 m sideways
  assert s["both_for_over_2s"] == 1 and s["examples"][0]["lat"] is not None


def test_creeping_behind_a_lead_with_the_wheel_turned_is_reported_with_what_navigation_said():
  ev = analysis().low_speed_steering()
  assert len(ev) == 1 and ev[0]["toward"] == "left" and ev[0]["nav_next"] == "left in 30 m" and ev[0]["lead_dRel_m"] == 12.0
  assert ev[0]["lane_at_start"]["left_line_prob"] == 0.2


def test_lane_summary_and_a_broken_section_does_not_stop_the_report():
  a = analysis()
  lane = a.lane_summary()
  assert lane["lane_width_median_m"] == 3.6 and lane["left_line_weak_pct"] == 100
  a.leads = [("bad",)]  # corrupt one section
  out = a.report()
  assert "section_failed" in out["leads"] and out["navigation"]["route_messages"] == 2


def test_odd_messages_are_counted_not_fatal():
  a = rep.Analysis()
  a.add(NS(logMonoTime=1_000_000_000, which=lambda: (_ for _ in ()).throw(RuntimeError("boom"))))
  a.add(Ev("carState", 2.0, vEgo=1.0))  # missing fields are tolerated by g()
  assert a.report()["unreadable_messages"] >= 1


def test_route_discovery(tmp_path):
  for name in ("00000001--aaaaaaaaaa--0", "00000001--aaaaaaaaaa--1", "00000002--bbbbbbbbbb--0"):
    (tmp_path / name).mkdir()
    (tmp_path / name / "rlog.zst").write_bytes(b"x")
  assert rep.latest_route(tmp_path) in ("00000001--aaaaaaaaaa", "00000002--bbbbbbbbbb")
  assert [p.name for p in rep.segments_of("00000001--aaaaaaaaaa", tmp_path)] == ["00000001--aaaaaaaaaa--0", "00000001--aaaaaaaaaa--1"]


def test_older_builds_with_status_instead_of_present_still_read():
  a = rep.Analysis()
  a.add(Ev("radarState", 1.0, leadOne=NS(status=True, dRel=20.0, yRel=0.0, vLead=3.0), leadTwo=NS(status=False, dRel=0.0, yRel=0.0, vLead=0.0)))
  assert a.leads[0][1][0] is True and a.leads[0][2][0] is False
  assert a.report()["unreadable_messages"] == 0


def test_reroutes_tell_gps_noise_from_a_real_detour():
  a = rep.Analysis()
  base = [(25.0 + i * 1e-3, 121.5) for i in range(11)]  # a straight 1.1 km route north
  a.add(Ev("navRoute", 0.0, coordinates=coords(*base)))
  # car 10 m east of the route, new route from there (GPS noise: still on the road)
  a.add(Ev("navRoute", 40.0, coordinates=coords((25.003, 121.50010), *base[4:])))
  # car 300 m east: a real detour
  a.add(Ev("navRoute", 100.0, coordinates=coords((25.006, 121.5030), (25.007, 121.5030), (25.008, 121.5030))))
  r = a.reroutes()
  assert r["routes"] == 3 and r["reroutes"] == 2
  assert r["first"][0]["car_off_previous_route_m"] < 15 and r["first"][1]["car_off_previous_route_m"] > 250
  assert r["over_25m"] == 1 and r["over_100m"] == 1 and r["first"][0]["since_previous_s"] == 40


def test_timeline_shows_what_the_screen_said():
  tl = analysis().timeline(every=30.0)
  assert len(tl) >= 3 and tl[0]["remaining_km"] == 5.0 and tl[1]["remaining_km"] < tl[0]["remaining_km"]
  assert tl[0]["kph"] == 36 and "left" in tl[0]["next"]


def test_waiting_behind_a_lead_close_to_the_left_line_is_found_with_what_navigation_said():
  a = rep.Analysis()
  for i in range(40):
    t = float(i)
    waiting = 10 <= i <= 20
    a.add(Ev("carState", t, vEgo=1.0 if waiting else 12.0, steeringAngleDeg=4.0, leftBlinker=False, rightBlinker=False, brakePressed=False))
    a.add(Ev("gpsLocationExternal", t, latitude=25.0, longitude=121.5 + i * 1e-5, speed=1.0, hasFix=True, horizontalAccuracy=3.0))
    a.add(Ev("radarState", t, leadOne=lead(True, 9.0), leadTwo=lead(False)))
    a.add(Ev("navInstruction", t, distanceRemaining=3000.0, timeRemaining=300.0, maneuverDistance=25.0, maneuverModifier="left",
             maneuverPrimaryText="Turn left"))
    left_y = -0.7 if waiting else -1.8  # while waiting the car drifts to 0.7 m from the left line
    a.add(Ev("modelV2", t, laneLines=[NS(y=[-3.5]), NS(y=[left_y]), NS(y=[1.7]), NS(y=[5.0])], laneLineProbs=[0.1, 0.9, 0.9, 0.1]))
  r = a.near_line_events()
  assert len(r["events"]) == 1
  e = r["events"][0]
  assert e["toward"] == "left" and e["closest_to_line_m"] == 0.7 and e["lead_dRel_m"] == 9.0 and e["nav_next"] == "left in 25 m"
  assert e["seconds"] >= 9 and r["moving_close_to_left_line_pct"] == 0.0
