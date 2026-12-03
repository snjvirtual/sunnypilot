#!/usr/bin/env python3
"""
snjvirtual C3XL: trial install of this branch (tools/c3xl_trial.sh install).

While /data/c3xl/trial/active exists, launch_chffrplus.sh puts the previous install back (and reboots) when this
branch doesn't come up: after 3 boots without success, or 10 minutes into a boot without success. This process
writes the success mark: the UI and the panda daemon running together for 2 minutes. Then the trial is over and
the install stays (going back is still `bash /data/c3xl/revert_to_backup.sh`).
"""
import os
import time
from pathlib import Path

TRIAL = Path(os.environ.get("C3XL_TRIAL_DIR", "/data/c3xl/trial"))
NEEDED = ("ui", "pandad")
HOLD_S = 120.0


def healthy(running: set[str]) -> bool:
  return all(n in running for n in NEEDED)


def step(running: set[str], now: float, since: float | None) -> tuple[float | None, bool]:
  """(time healthy since, done)"""
  if not healthy(running):
    return None, False
  since = now if since is None else since
  return since, now - since >= HOLD_S


def mark_ok() -> None:
  (TRIAL / "ok").write_text(str(int(time.time())))
  (TRIAL / "active").unlink(missing_ok=True)


def main():
  if not (TRIAL / "active").exists():
    while True:
      time.sleep(3600)
  import openpilot.cereal.messaging as messaging
  sm = messaging.SubMaster(["managerState"])
  since = None
  while True:
    sm.update(1000)
    running = {p.name for p in sm["managerState"].processes if p.running}
    since, done = step(running, time.monotonic(), since)
    if done:
      mark_ok()
      while True:
        time.sleep(3600)


if __name__ == "__main__":
  main()
