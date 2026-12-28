#!/usr/bin/env python3
"""snjvirtual/sunnypilot: drive and log upload to the PC over Tailscale (the process the manager runs).

Runs while parked, and also while driving when "Onroad Uploads" is on (then at low priority and with a speed cap).
Config files in /data/params_extra (plain files: the prebuilt libparams can't take new keys):
  DriveUploadHost   "100.x.y.z:8765"  the PC receiver's Tailscale address (tools/c3xl_receiver)
  DriveUploadKey    optional pairing key, the same text as the PC's key.txt (never logged or shown)
Status for the UI: /data/params_extra/DriveUpload.json. Nothing is deleted here; the device's deleter works as before.
"""
import os
import time
from pathlib import Path

from openpilot.common.hardware.hw import Paths
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.driveupload.client import Client
from openpilot.sunnypilot.driveupload.uploader import DriveUploader
from openpilot.sunnypilot.tailscale_manager import OUTBOUND_PROXY

EXTRA = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
HOST_FILE = EXTRA / "DriveUploadHost"
KEY_FILE = EXTRA / "DriveUploadKey"
STATUS_FILE = EXTRA / "DriveUpload.json"
ONROAD_RATE_BPS = 400_000.0  # while driving: about 3 Mbit/s at most, the rest of the link stays free

WAIT_S = {"idle": 60, "uploaded": 20, "waiting_pc": 60, "paused": 120, "pc_full": 600, "pc_limit": 300, "auth_error": 600, "stopped": 30}


def read_text(path: Path) -> str:
  try:
    return path.read_text().strip()
  except OSError:
    return ""


def valid_host(host: str) -> bool:
  name, _, port = host.rpartition(":")
  return bool(name) and port.isdigit() and 0 < int(port) < 65536 and all(c.isalnum() or c in ".-" for c in name)


def is_onroad(params: Params) -> bool:
  return not params.get_bool("IsOffroad")


def init_onroad_uploads(params: Params, marker: Path | None = None) -> bool:
  """Onroad Uploads defaults to ON in the params table (made for comma's uploader). Here it means "also upload while
  driving", which must be a choice: the first time, switch it off. The user's own setting is kept after that."""
  marker = marker or EXTRA / "DriveUploadOnroadInit"
  if marker.exists():
    return False
  try:
    params.put_bool("OnroadUploads", False)
    EXTRA.mkdir(parents=True, exist_ok=True)
    marker.write_text("1")
  except OSError:
    return False
  return True


def uploads_allowed(params: Params | None = None) -> bool:
  """Parked: yes. Driving: only when Onroad Uploads is switched on."""
  params = params or Params()
  return (not is_onroad(params)) or params.get_bool("OnroadUploads")


def main() -> None:
  params = Params()
  init_onroad_uploads(params)
  try:
    os.nice(10)  # never compete with the driving processes
  except OSError:
    pass
  last_state = ""
  while True:
    host = read_text(HOST_FILE)
    if not valid_host(host):
      DriveUploader(Client("http://invalid"), Paths.log_root(), STATUS_FILE).write_status(
        "not_configured", note="set /data/params_extra/DriveUploadHost to the PC's Tailscale address:port")
      time.sleep(60)
      continue
    onroad = is_onroad(params)
    client = Client(f"http://{host}", read_text(KEY_FILE), proxy=f"http://{OUTBOUND_PROXY}")
    up = DriveUploader(client, Paths.log_root(), STATUS_FILE, allowed=lambda: uploads_allowed(params),
                       rate=lambda: ONROAD_RATE_BPS if is_onroad(params) else None,
                       log=cloudlog.warning)
    try:
      state = up.step() if uploads_allowed(params) else "stopped"
    except Exception:
      cloudlog.exception("driveuploadd: unexpected error")
      state = "waiting_pc"
    if state != last_state:
      cloudlog.warning(f"driveuploadd: {state} (onroad={onroad}) files sent {up.stats['files_uploaded']}")
      last_state = state
    time.sleep(WAIT_S.get(state, 60))


if __name__ == "__main__":
  main()
