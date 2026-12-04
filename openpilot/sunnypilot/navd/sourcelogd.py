#!/usr/bin/env python3
# ruff: noqa: TID251  (stored timestamps and file dates are wall-clock times)
"""
snjvirtual/sunnypilot: per-second record of internet and speed-limit sources while driving, for later evaluation.

Writes speed_sources.csv into the segment folder loggerd is recording (/data/media/0/realdata/<route>--<n>/), so it is
copied and deleted together with the drive. Our own file because the prebuilt loggerd only logs the services it was
built with (not mapboxSpeedLimitSP, speedVisionSP or speedCameraSP). Summarise with tools/speed_sources_report.py.

Columns: time and position, the car's speed, the network (deviceState) and a real internet check (TCP connect to
Mapbox every 10 s), OSM (liveMapDataSP), Mapbox (mapboxSpeedLimitSP), the camera reading (speedVisionSP), the limit the
resolver uses and its source (longitudinalPlanSP), and the speed camera ahead (speedCameraSP).
"""
import csv
import os
import re
import socket
import threading
import time
from pathlib import Path

KPH = 3.6
FILE_NAME = "speed_sources.csv"
SEGMENT_RE = re.compile(r"^([0-9a-f]{8})--([0-9a-f]{10})--(\d+)$")
RECORDING_S = 120.0       # a segment folder written to within this long is the one being recorded
RESCAN_S = 5.0
CHECK_HOST, CHECK_PORT, CHECK_EVERY_S, CHECK_TIMEOUT_S = "api.mapbox.com", 443, 10.0, 3.0
GPS_SERVICES = ("gpsLocationSP", "gpsLocationExternal", "gpsLocation")
COLUMNS = ["unix_time", "gps_service", "latitude", "longitude", "gps_speed_kph", "has_fix", "v_ego_kph",
           "network_type", "online", "online_ms", "online_age_s",
           "osm_valid", "osm_kph", "osm_ahead_kph", "osm_road",
           "mapbox_valid", "mapbox_kph", "mapbox_status", "mapbox_requests",
           "vision_kph", "resolver_kph", "resolver_source", "map_source",
           "camera_active", "camera_kph", "camera_distance_m"]


def recording_segment(root: Path, now: float | None = None) -> Path | None:
  """The newest <route>--<n> folder, if loggerd wrote to it in the last RECORDING_S."""
  now = time.time() if now is None else now
  best, best_key = None, None
  try:
    entries = list(os.scandir(root))
  except OSError:
    return None
  for entry in entries:
    m = SEGMENT_RE.match(entry.name)
    if not m or not entry.is_dir():
      continue
    key = (int(m.group(1), 16), int(m.group(3)))
    if best_key is None or key > best_key:
      best, best_key = entry, key
  if best is None:
    return None
  try:
    if now - best.stat().st_mtime > RECORDING_S:
      return None
  except OSError:
    return None
  return Path(best.path)


class OnlineCheck:
  """Real internet reachability (not just a Wi-Fi link): a TCP connect to Mapbox every CHECK_EVERY_S, in a thread."""
  def __init__(self, connect=socket.create_connection):
    self.connect = connect
    self.online, self.ms, self.at = None, 0.0, 0.0

  def check_once(self) -> None:
    start = time.monotonic()
    try:
      self.connect((CHECK_HOST, CHECK_PORT), timeout=CHECK_TIMEOUT_S).close()
      self.online, self.ms = True, (time.monotonic() - start) * 1000
    except OSError:
      self.online, self.ms = False, 0.0
    self.at = time.monotonic()

  def run(self) -> None:
    while True:
      self.check_once()
      time.sleep(CHECK_EVERY_S)


def _get(obj, path: str, default=None):
  for part in path.split("."):
    try:
      obj = getattr(obj, part)
    except Exception:
      return default
  return obj


def build_row(sm, online: OnlineCheck, now_unix: float, now_mono: float) -> dict:
  """One CSV row from a SubMaster-like object (data, valid, recv_time, logMonoTime)."""
  row = dict.fromkeys(COLUMNS, "")
  row["unix_time"] = f"{now_unix:.1f}"
  fresh = [s for s in GPS_SERVICES if s in sm.data and sm.valid[s] and 0 <= now_mono - sm.recv_time[s] < 2]
  if fresh:
    service = max(fresh, key=lambda s: sm.logMonoTime[s])
    g = sm[service]
    row.update(gps_service=service, latitude=f"{g.latitude:.6f}", longitude=f"{g.longitude:.6f}",
               gps_speed_kph=f"{g.speed * KPH:.1f}", has_fix=int(bool(g.hasFix)))
  row["v_ego_kph"] = f"{_get(sm['carState'], 'vEgo', 0.0) * KPH:.1f}" if "carState" in sm.data else ""
  if "deviceState" in sm.data:
    row["network_type"] = str(_get(sm["deviceState"], "networkType", ""))
  if online.online is not None:
    row.update(online=int(online.online), online_ms=f"{online.ms:.0f}", online_age_s=f"{now_mono - online.at:.0f}")

  osm = sm["liveMapDataSP"] if "liveMapDataSP" in sm.data else None
  osm_ok = osm is not None and 0 <= now_mono - sm.recv_time["liveMapDataSP"] < 5 and bool(osm.speedLimitValid)
  if osm is not None:
    row.update(osm_valid=int(osm_ok), osm_kph=f"{osm.speedLimit * KPH:.0f}" if osm_ok else "",
               osm_ahead_kph=f"{osm.speedLimitAhead * KPH:.0f}" if osm.speedLimitAheadValid else "",
               osm_road=str(osm.roadName or "")[:60])
  mb = sm["mapboxSpeedLimitSP"] if "mapboxSpeedLimitSP" in sm.data else None
  if mb is not None and 0 <= now_mono - sm.recv_time["mapboxSpeedLimitSP"] < 5:
    row.update(mapbox_valid=int(bool(mb.valid)), mapbox_kph=f"{mb.speedLimit * KPH:.0f}" if mb.valid else "",
               mapbox_status=str(mb.status)[:60], mapbox_requests=mb.requests)
  vision = sm["speedVisionSP"] if "speedVisionSP" in sm.data else None
  if vision is not None and 0 <= now_mono - sm.recv_time["speedVisionSP"] < 5 and vision.speedLimit > 0:
    row["vision_kph"] = f"{vision.speedLimit * KPH:.0f}"
  if "longitudinalPlanSP" in sm.data:
    resolver = _get(sm["longitudinalPlanSP"], "speedLimit.resolver")
    if resolver is not None:
      row["resolver_kph"] = f"{resolver.speedLimit * KPH:.0f}" if resolver.speedLimit > 0 else ""
      row["resolver_source"] = str(resolver.source)
  # the map source's own pick (speed_limit_resolver: OSM first, else Mapbox)
  row["map_source"] = "osm" if osm_ok else ("mapbox" if row["mapbox_kph"] else "")
  cam = sm["speedCameraSP"] if "speedCameraSP" in sm.data else None
  if cam is not None and 0 <= now_mono - sm.recv_time["speedCameraSP"] < 5 and cam.active:
    row.update(camera_active=1, camera_kph=f"{cam.limitKmh:.0f}", camera_distance_m=f"{cam.distance:.0f}")
  return row


class SegmentWriter:
  """Appends rows to speed_sources.csv of the segment being recorded, switching files with the segment."""
  def __init__(self, root: Path):
    self.root = root
    self.segment, self.scanned_at, self.file, self.writer = None, -1e9, None, None

  def write(self, row: dict, now_mono: float) -> None:
    if now_mono - self.scanned_at > RESCAN_S:
      self.scanned_at = now_mono
      segment = recording_segment(self.root)
      if segment != self.segment:
        self.close()
        self.segment = segment
        if segment is not None:
          path = segment / FILE_NAME
          new = not path.exists()
          self.file = open(path, "a", newline="", encoding="utf-8")
          self.writer = csv.DictWriter(self.file, COLUMNS)
          if new:
            self.writer.writeheader()
    if self.writer is not None:
      self.writer.writerow(row)
      self.file.flush()

  def close(self) -> None:
    if self.file is not None:
      self.file.close()
    self.file = self.writer = None


def main():
  import openpilot.cereal.messaging as messaging
  from openpilot.common.hardware.hw import Paths
  from openpilot.common.realtime import Ratekeeper

  sm = messaging.SubMaster(list(GPS_SERVICES) + ["carState", "deviceState", "liveMapDataSP", "mapboxSpeedLimitSP",
                                                 "longitudinalPlanSP", "speedCameraSP"])
  online = OnlineCheck()
  threading.Thread(target=online.run, daemon=True).start()
  writer = SegmentWriter(Path(Paths.log_root()))
  rk = Ratekeeper(1.0)
  while True:
    sm.update(0)
    try:
      writer.write(build_row(sm, online, time.time(), time.monotonic()), time.monotonic())
    except OSError:
      writer.close()
    rk.keep_time()


if __name__ == "__main__":
  main()
