#!/usr/bin/env python3
import datetime
import subprocess
import threading
import time
from typing import NoReturn

import openpilot.cereal.messaging as messaging
from openpilot.common.time_helpers import min_date, MAX_DATE, system_time_valid, system_time_trusted, GPS_TIME_FLAG, \
  LAST_TIME_FILE
from openpilot.common.swaglog import cloudlog
from openpilot.common.params import Params
from openpilot.common import http_time
from openpilot.common.gps import get_gps_location_service


def set_time(new_time):
  diff = datetime.datetime.now(datetime.UTC).replace(tzinfo=None) - new_time
  if abs(diff) < datetime.timedelta(seconds=10):
    cloudlog.debug(f"Time diff too small: {diff}")
    return

  cloudlog.debug(f"Setting time to {new_time}")
  try:
    subprocess.run(f"TZ=UTC date -s '{new_time}'", shell=True, check=True)
  except subprocess.CalledProcessError:
    cloudlog.exception("timed.failed_setting_time")


def save_last_time() -> None:
  """snjvirtual/sunnypilot: the last trusted time, restored by launch_env.sh at the next boot (no battery clock)."""
  try:
    LAST_TIME_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = LAST_TIME_FILE.with_suffix(".tmp")
    tmp.write_text(str(int(time.time())))  # noqa: TID251 (wall clock, kept across reboots)
    tmp.replace(LAST_TIME_FILE)
  except OSError:
    cloudlog.exception("timed.failed_saving_time")


def main() -> NoReturn:
  """
    timed has two responsibilities:
    - getting the current time from GPS
    - publishing the time in the logs

    AGNOS will also use NTP to update the time; when it can't (hotspot), http_time_loop asks web servers.
  """

  params = Params()
  gps_location_service = get_gps_location_service(params)

  threading.Thread(target=http_time.http_time_loop, args=(set_time,), daemon=True).start()
  pm = messaging.PubMaster(['clocks'])
  sm = messaging.SubMaster([gps_location_service])
  last_save = float('-inf')
  while True:
    sm.update(1000)
    if system_time_trusted() and time.monotonic() - last_save > 600:
      save_last_time()
      last_save = time.monotonic()

    msg = messaging.new_message('clocks')
    msg.valid = system_time_valid()
    msg.clocks.wallTimeNanos = time.time_ns()
    pm.send('clocks', msg)

    gps = sm[gps_location_service]
    gps_time = datetime.datetime.fromtimestamp(gps.unixTimestampMillis / 1000., datetime.UTC).replace(tzinfo=None)
    if not sm.updated[gps_location_service] or (time.monotonic() - sm.logMonoTime[gps_location_service] / 1e9) > 2.0:
      continue
    if not gps.hasFix:
      continue
    if gps_time < min_date() or gps_time > MAX_DATE:
      continue

    set_time(gps_time)
    try:
      GPS_TIME_FLAG.touch()  # snjvirtual/sunnypilot: the clock is now trustworthy (pigeond may send it to the u-blox)
    except OSError:
      pass
    time.sleep(10)

if __name__ == "__main__":
  main()
