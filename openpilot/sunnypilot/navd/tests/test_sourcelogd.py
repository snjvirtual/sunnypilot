# ruff: noqa: TID251  (stored timestamps and file dates are wall-clock times)
"""snjvirtual/sunnypilot: the per-segment speed-source record (sourcelogd) and its summary (tools/speed_sources_report)."""
import csv
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

from openpilot.sunnypilot.navd import sourcelogd as sl

KPH = 1 / 3.6


class SM:
  def __init__(self, now, **msgs):
    self.data = dict(msgs)
    self.valid = dict.fromkeys(msgs, True)
    self.recv_time = dict.fromkeys(msgs, now - 0.5)
    self.logMonoTime = dict.fromkeys(msgs, int((now - 0.5) * 1e9))

  def __getitem__(self, k):
    return self.data[k]


def msgs(lon, lat, osm=None, mapbox=None, online_source="map"):
  return {
    "gpsLocationExternal": NS(latitude=lat, longitude=lon, speed=15.0, hasFix=True),
    "carState": NS(vEgo=15.0),
    "deviceState": NS(networkType="wifi"),
    "liveMapDataSP": NS(speedLimit=(osm or 0) * KPH, speedLimitValid=osm is not None, speedLimitAhead=0.0,
                     speedLimitAheadValid=False, roadName="台1線"),
    "mapboxSpeedLimitSP": NS(speedLimit=(mapbox or 0) * KPH, valid=mapbox is not None, status="ok", requests=3),
    "longitudinalPlanSP": NS(speedLimit=NS(resolver=NS(speedLimit=((osm or mapbox) or 0) * KPH, source=online_source))),
  }


def test_recording_segment_is_the_newest_written_folder(tmp_path):
  for name in ("00000176--a16915ac07--9", "00000176--a16915ac07--10", "00000175--0000000000--99", "boot", "crash"):
    (tmp_path / name).mkdir()
  assert sl.recording_segment(tmp_path).name == "00000176--a16915ac07--10"
  old = time.time() - 600
  os.utime(tmp_path / "00000176--a16915ac07--10", (old, old))
  assert sl.recording_segment(tmp_path) is None  # not recording (offroad)


def test_row_contents():
  now = 1000.0
  online = sl.OnlineCheck(connect=lambda *a, **k: NS(close=lambda: None))
  online.check_once()
  online.at = now
  row = sl.build_row(SM(now, **msgs(121.5, 25.0, osm=None, mapbox=50)), online, 1.79e9, now)
  assert row["online"] == 1 and row["network_type"] == "wifi" and row["osm_valid"] == 0 and row["osm_kph"] == ""
  assert row["mapbox_kph"] == "50" and row["map_source"] == "mapbox" and row["resolver_kph"] == "50"
  assert row["latitude"] == "25.000000" and row["osm_road"] == "台1線"

  def offline(*a, **k):
    raise OSError()
  online = sl.OnlineCheck(connect=offline)
  online.check_once()
  row = sl.build_row(SM(now, **msgs(121.5, 25.0, osm=60, mapbox=50)), online, 1.79e9, now)
  assert row["online"] == 0 and row["osm_kph"] == "60" and row["map_source"] == "osm"


def test_end_to_end_logger_then_report(tmp_path):
  root = tmp_path / "realdata"
  root.mkdir()
  writer = sl.SegmentWriter(root)
  online = sl.OnlineCheck(connect=lambda *a, **k: NS(close=lambda: None))
  online.check_once()
  t0 = 1.79e9
  for seg in range(2):  # two 60 s segments; ~15 m/s eastwards
    (root / f"00000180--0123456789--{seg}").mkdir()
    writer.scanned_at = -1e9
    for k in range(60):
      i = seg * 60 + k
      osm = 60 if i < 60 else None        # OSM for the first km or so, then nothing
      mapbox = 50 if i >= 30 else None    # Mapbox from 30 s on
      if 90 <= i < 100:
        online.online = False             # 10 s offline
      else:
        online.online = True
      row = sl.build_row(SM(1000.0, **msgs(121.5 + 0.00015 * i, 25.0, osm=osm, mapbox=mapbox)), online, t0 + i, 1000.0)
      writer.write(row, 1000.0 + i)
  writer.close()
  files = sorted(root.glob("*/speed_sources.csv"))
  assert len(files) == 2 and len(list(csv.DictReader(open(files[0])))) == 60

  sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tools"))
  import speed_sources_report as rep
  summary, gaps = rep.summarise(rep.read_rows(root)["00000180--0123456789"])
  assert 1.7 < summary["km"] < 1.9
  assert abs(summary["osm_share"] - 0.5) < 0.03 and abs(summary["mapbox_share"] - 0.75) < 0.03
  assert summary["either_share"] > 0.97 and abs(summary["both_share"] - 0.25) < 0.03
  assert summary["osm_mapbox_agree_share"] == 0.0  # 60 vs 50: they disagree
  assert abs(summary["online_share"] - 110 / 119) < 0.02
