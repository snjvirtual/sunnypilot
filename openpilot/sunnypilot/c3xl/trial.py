#!/usr/bin/env python3
"""
snjvirtual C3XL: trial install of this branch (tools/c3xl_trial.sh install, or install-agnos with a new AGNOS).

While /data/c3xl/trial/active exists, launch_chffrplus.sh puts the previous install back (and reboots) when this
branch doesn't come up: after 3 boots without success, 10 minutes into a boot without success, or at once when its new AGNOS
didn't boot and the bootloader went back to the old slot. This process
writes the success mark: the UI and the panda daemon running together for 2 minutes, and, when Tailscale was
connected before the install (trial/require_tailscale), Tailscale connected again: remote sessions reach the device
over it, so an install that loses it is reverted. Then the trial is over and
the install stays (going back is still `bash /data/c3xl/revert_to_backup.sh`).
"""
import json
import os
import time
from pathlib import Path

TRIAL = Path(os.environ.get("C3XL_TRIAL_DIR", "/data/c3xl/trial"))
NEEDED = ("ui", "pandad")
HOLD_S = 120.0
TAILSCALE_STATUS = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "TailscaleStatus.json"


def tailscale_ok(now_wall: float | None = None) -> bool:
  """Tailscale connected, per a status tailscale_manager wrote in the last 2 minutes (it writes every 30 s)."""
  if not (TRIAL / "require_tailscale").exists():
    return True
  try:
    st = json.loads(TAILSCALE_STATUS.read_text())
  except (OSError, ValueError):
    return False
  now_wall = time.time() if now_wall is None else now_wall
  return st.get("state") == "connected" and now_wall - float(st.get("time", 0)) < 120


def healthy(running: set[str], ts_ok: bool = True) -> bool:
  return all(n in running for n in NEEDED) and ts_ok


def step(running: set[str], now: float, since: float | None, ts_ok: bool = True) -> tuple[float | None, bool]:
  """(time healthy since, done)"""
  if not healthy(running, ts_ok):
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
    since, done = step(running, time.monotonic(), since, tailscale_ok())
    if done:
      mark_ok()
      while True:
        time.sleep(3600)


if __name__ == "__main__":
  main()
