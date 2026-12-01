#!/usr/bin/env python3
"""snjvirtual/sp: keeps the Taiwan speed-camera list fresh (offroad). Downloads when the stored copy is older than 30 days,
missing, or "update now" was pressed; on failure keeps the old copy and retries in an hour."""
import time

from openpilot.sunnypilot.speedcam import data, settings

CHECK_PERIOD_S = 60.0
RETRY_S = 3600.0


def main():
  from openpilot.common.swaglog import cloudlog
  last_attempt = 0.0
  while True:
    now = time.monotonic()
    forced = settings.UPDATE_NOW_FILE.exists()
    if forced or (data.is_stale(data.load()) and now - last_attempt > RETRY_S):
      last_attempt = now
      settings.UPDATE_NOW_FILE.unlink(missing_ok=True)
      ok, message = data.download_and_store()
      (cloudlog.warning if ok else cloudlog.error)(f"speedcam_updater: {message}")
    time.sleep(CHECK_PERIOD_S)


if __name__ == "__main__":
  main()
