#!/usr/bin/env python3
"""snjvirtual/sunnypilot: keeps the Taiwan speed-camera list fresh. Downloads when the stored copy is missing, older than
30 days, or "update now" was pressed; on failure keeps the old copy. Runs whenever the device is on (offroad or while
driving on the phone's hotspot): the list is ~0.5 MB, normally fetched once a month."""
import time

from openpilot.sunnypilot.speedcam import data, settings

CHECK_PERIOD_S = 60.0
RETRY_MISSING_S = 600.0   # no list at all: try again every 10 minutes
RETRY_STALE_S = 3600.0    # a list older than 30 days still warns: try again hourly


def due(now: float, last_attempt: float, stored, forced: bool) -> bool:
  """now/last_attempt on the monotonic clock; last_attempt -inf before the first try (it used to start at 0.0, which
  on the monotonic clock is "just now" after a boot: no download for the first hour, so a car driven off within an hour
  of starting never got the list)."""
  if forced:
    return True
  if stored is None:
    return now - last_attempt > RETRY_MISSING_S
  return data.is_stale(stored) and now - last_attempt > RETRY_STALE_S


def main():
  from openpilot.common.swaglog import cloudlog
  last_attempt = float("-inf")
  while True:
    now = time.monotonic()
    forced = settings.UPDATE_NOW_FILE.exists()
    if due(now, last_attempt, data.load(), forced):
      last_attempt = now
      settings.UPDATE_NOW_FILE.unlink(missing_ok=True)
      ok, message = data.download_and_store()
      (cloudlog.warning if ok else cloudlog.error)(f"speedcam_updater: {message}")
    time.sleep(CHECK_PERIOD_S)


if __name__ == "__main__":
  main()
