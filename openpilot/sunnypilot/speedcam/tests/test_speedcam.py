# ruff: noqa: TID251  (stored timestamps and file dates are wall-clock times)
"""snjvirtual/sp: speed-camera parsing, applicability and warning logic."""
import math

import pytest

from openpilot.sunnypilot.speedcam import data
from openpilot.sunnypilot.speedcam.detector import SpeedCamDetector, applies

CAM = {"lat": 25.0, "lon": 121.5, "limit_kmh": 50.0, "headings": [180.0], "kind": "fixed", "address": "test"}
M_PER_DEG = 111_195.0


def north_of(cam, metres, east=0.0):
  return cam["lat"] + metres / M_PER_DEG, cam["lon"] + east / (M_PER_DEG * math.cos(math.radians(cam["lat"])))


@pytest.mark.parametrize("text,expected,kind", [
  ("北向南", [180.0], "fixed"), ("南向北", [0.0], "fixed"), ("東向西", [270.0], "fixed"), ("西往東", [90.0], "fixed"),
  ("西南向東北", [45.0], "fixed"), ("往南", [180.0], "fixed"), ("南下車道", [180.0], "fixed"), ("北上方向", [0.0], "fixed"),
  ("南向", [180.0], "fixed"), ("北向", [0.0], "fixed"), ("南北雙向", [0.0, 180.0], "fixed"), ("東西雙向", [90.0, 270.0], "fixed"),
  ("南北雙向(區間測速)", [0.0, 180.0], "average"), ("雙向", list(data.ANY_DIRECTION), "fixed"),
  ("往大溪方向", None, "fixed"), ("單向", None, "fixed"), ("", None, "fixed"),
])
def test_parse_direction(text, expected, kind):
  assert data.parse_direction(text) == (expected, kind)


def test_parse_csv_skips_chinese_header_row_and_validates():
  head = ("﻿CityName,RegionName,Address,DeptNm,BranchNm,Longitude,Latitude,direct,limit\n" +
          "設置縣市,設置市區鄉鎮,設置地址,管轄警局,管轄分局,經度,緯度,拍攝方向,速限\n")
  rows = "".join(f"臺北市,大安區,路{i},局,分局,121.5{i % 10},25.0{i % 10},北向南,50\n" for i in range(600))
  cams = data.parse_csv(head + rows)
  assert len(cams) == 600 and cams[0]["headings"] == [180.0] and data.validate(cams) == ""
  assert "only" in data.validate(cams[:10])
  assert data.validate(cams[:400], previous_count=600) != ""


def test_applies_ahead_same_direction_only():
  lat, lon = north_of(CAM, 300)                 # 300 m north of a southbound camera
  assert applies(lat, lon, 180.0, CAM)[0]       # driving south towards it
  assert not applies(lat, lon, 0.0, CAM)[0]     # driving north, away from it
  lat2, lon2 = north_of(CAM, -300)
  assert not applies(lat2, lon2, 0.0, CAM)[0]   # northbound towards it: wrong direction for the camera


def test_parallel_road_rejected():
  lat, lon = north_of(CAM, 300, east=60)
  assert not applies(lat, lon, 180.0, CAM)[0]
  lat, lon = north_of(CAM, 300, east=10)
  assert applies(lat, lon, 180.0, CAM)[0]


def test_two_way_any_heading():
  cam = dict(CAM, headings=list(data.ANY_DIRECTION))
  lat, lon = north_of(cam, -300)
  assert applies(lat, lon, 0.0, cam)[0]


def drive(det, cam, speed_kmh, start_m=700, step_m=5.0):
  """Drive south past the camera at a constant speed; return beep times (s)."""
  v = speed_kmh / 3.6
  beeps, t, d = [], 0.0, start_m
  while d > -200:
    lat, lon = north_of(cam, d)
    det.update(t, lat, lon, 180.0, v, v)
    if det.beep:
      beeps.append((t, d))
    t += step_m / v
    d -= step_m
  return beeps


def test_warns_only_over_margin_and_near():
  index = data.CameraIndex([CAM])
  assert drive(SpeedCamDetector(index), CAM, 58) == []          # 8 over: under the 9 km/h margin
  beeps = drive(SpeedCamDetector(index), CAM, 70)               # 20 over
  assert beeps and beeps[0][1] <= 200.0 and beeps[0][1] > 0     # first beep within max(200 m, 8 s)
  assert all(d > -30 for _, d in beeps)                         # nothing after passing it


def test_repeat_every_5s_while_over():
  beeps = drive(SpeedCamDetector(data.CameraIndex([CAM])), CAM, 70, step_m=1.0)
  times = [t for t, _ in beeps]
  assert len(times) >= 2 and all(b - a >= 5.0 - 1e-6 for a, b in zip(times, times[1:], strict=False))


def test_no_warning_when_slow_gps():
  det = SpeedCamDetector(data.CameraIndex([CAM]))
  lat, lon = north_of(CAM, 100)
  det.update(0, lat, lon, 180.0, 0.5, 30.0)
  assert det.camera is None and not det.beep


def test_updater_downloads_right_after_boot_and_retries():
  import time as _time
  from openpilot.sunnypilot.speedcam import updater
  boot = 30.0  # monotonic seconds right after a boot
  assert updater.due(boot, float("-inf"), None, False)                       # no list: at once, not after an hour
  assert not updater.due(boot + 300, boot, None, False)                       # failed: wait...
  assert updater.due(boot + 601, boot, None, False)                           # ...10 minutes
  fresh = {"fetched": _time.time(), "cameras": []}
  assert not updater.due(boot, float("-inf"), fresh, False)                   # a fresh list: nothing to do
  old = {"fetched": _time.time() - 40 * 86400, "cameras": []}
  assert updater.due(boot, float("-inf"), old, False)                         # older than 30 days
  assert not updater.due(boot + 600, boot, old, False) and updater.due(boot + 3601, boot, old, False)
  assert updater.due(boot, boot, fresh, True)                                 # "update now"
