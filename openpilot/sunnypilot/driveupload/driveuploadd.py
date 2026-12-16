#!/usr/bin/env python3
"""snjvirtual/sunnypilot: drive and log upload to the PC over Tailscale (the process the manager runs).

Runs while parked, and also while driving when "Onroad Uploads" is on (then at low priority and with a speed cap).
Config files in /data/params_extra (plain files: the prebuilt libparams can't take new keys):
  DriveUploadHost   the PC receiver's Tailscale address:port (tools/c3xl_receiver), or several receivers, one per line
                    (commas work too), each optionally named:
                      windows=100.x.y.z:8765
                      linux=100.a.b.c:8765
                    Drives go to whichever answers and can take them (see HostPicker); a line starting with # is ignored.
  DriveUploadKey    optional pairing key, the same text as every PC's key.txt (never logged or shown)
Status for the UI: /data/params_extra/DriveUpload.json. Nothing is deleted here; the device's deleter works as before.
"""
import os
import re
import time
from collections.abc import Callable
from functools import partial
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
GOOD = ("idle", "uploaded", "stopped")  # the PC took everything it was offered (or we stopped for the drive)
MIN_WAIT_S = 20.0


def read_text(path: Path) -> str:
  try:
    return path.read_text().strip()
  except OSError:
    return ""


def valid_host(host: str) -> bool:
  name, _, port = host.rpartition(":")
  return bool(name) and port.isdigit() and 0 < int(port) < 65536 and all(c.isalnum() or c in ".-" for c in name)


def valid_name(name: str) -> bool:
  return 0 < len(name) <= 24 and all(c.isalnum() or c in "-_" for c in name)


def parse_hosts(text: str) -> list[tuple[str, str]]:
  """DriveUploadHost -> [(name, "host:port"), ...] in the order written. One bare address (the old form) still works.
  Entries are separated by newlines, commas or spaces; "name=host:port" gives a receiver a name for the UI ("" if none).
  Anything after # on a line is a comment. Invalid entries and repeats are skipped."""
  out: list[tuple[str, str]] = []
  seen = set()
  for line in text.splitlines():
    for item in re.split(r"[\s,;]+", line.split("#", 1)[0]):
      if not item:
        continue
      name, sep, host = item.partition("=")
      if not sep:
        name, host = "", item
      if not valid_host(host) or (sep and not valid_name(name)) or host in seen:
        continue
      seen.add(host)
      out.append((name, host))
  return out


class HostPicker:
  """Several receivers, e.g. Windows and Linux: each pass sends to the first one that answers and can take files.

  - The one that took files last is tried first, so a drive's files stay together on one PC while it stays in reach;
    the others are tried in the order they are written.
  - A file is marked sent (xattr) once ANY receiver verified it, so it is never sent twice: drives end up on whichever
    PC was in reach at the time.
  - A receiver that answered but can't take files now (paused, at its size limit, out of space, wrong key) is left out
    for that state's wait and the others are tried meanwhile. One that doesn't answer is simply tried again next pass.
  - When none can take files, the status shown is the most useful one (a PC that answered beats "waiting").
  """
  def __init__(self, clock: Callable[[], float] = time.monotonic):
    self.clock = clock
    self.last_good = ""
    self.skip_until: dict[str, float] = {}

  def order(self, hosts: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return sorted(hosts, key=lambda nh: nh[1] != self.last_good)  # stable: the rest keep the written order

  def run(self, hosts: list[tuple[str, str]], make: Callable[[str, str], DriveUploader]) -> tuple[str, str, float]:
    """One pass. Returns (state, name of the receiver it concerns, seconds to wait before the next pass)."""
    now = self.clock()
    live = {h for _, h in hosts}
    self.skip_until = {h: t for h, t in self.skip_until.items() if h in live and t > now}
    tried: list[tuple[str, str, DriveUploader]] = []
    for name, host in self.order(hosts):
      if host in self.skip_until:
        continue
      up = make(name, host)
      state = up.step()
      if state in GOOD:
        self.last_good = host
        return state, name, WAIT_S.get(state, 60)
      if state != "waiting_pc":
        self.skip_until[host] = now + WAIT_S.get(state, 60)
      tried.append((state, name, up))
    answered = [t for t in tried if t[0] != "waiting_pc"]
    if answered or tried:
      state, name, up = (answered or tried)[0]
      if up is not tried[-1][2]:
        up.rewrite_status()  # the last receiver tried wrote its own state over the more useful one: put it back
    else:  # every receiver is still being left out: nothing was contacted, the status file keeps the last state
      state, name = "skipped", ""
    if any(t[0] == "waiting_pc" for t in tried):
      wait = WAIT_S["waiting_pc"]
    else:
      wait = min(self.skip_until.values(), default=now + WAIT_S["waiting_pc"]) - now
    return state, name, max(MIN_WAIT_S, wait)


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


def make_uploader(params: Params, key: str, stats: dict, pcs: int, name: str, host: str) -> DriveUploader:
  up = DriveUploader(Client(f"http://{host}", key, proxy=f"http://{OUTBOUND_PROXY}"), Paths.log_root(), STATUS_FILE,
                     allowed=lambda: uploads_allowed(params),
                     rate=lambda: ONROAD_RATE_BPS if is_onroad(params) else None,
                     log=cloudlog.warning, pc=name, pcs=pcs)
  up.stats = stats
  return up


def main() -> None:
  params = Params()
  init_onroad_uploads(params)
  try:
    os.nice(10)  # never compete with the driving processes
  except OSError:
    pass
  picker = HostPicker()
  last_state = ""
  while True:
    hosts = parse_hosts(read_text(HOST_FILE))
    if not hosts:
      DriveUploader(Client("http://invalid"), Paths.log_root(), STATUS_FILE).write_status(
        "not_configured", note="set /data/params_extra/DriveUploadHost to the PC's Tailscale address:port (one per line for several PCs)")
      time.sleep(60)
      continue
    onroad = is_onroad(params)
    stats = {"files_uploaded": 0, "bytes_uploaded": 0}  # one pass, all receivers together
    make = partial(make_uploader, params, read_text(KEY_FILE), stats, len(hosts))
    name = ""
    try:
      if uploads_allowed(params):
        state, name, wait = picker.run(hosts, make)
      else:
        state, wait = "stopped", WAIT_S["stopped"]
    except Exception:
      cloudlog.exception("driveuploadd: unexpected error")
      state, wait = "waiting_pc", WAIT_S["waiting_pc"]
    if state != last_state:
      cloudlog.warning(f"driveuploadd: {state} via {name or 'the PC'} (onroad={onroad}) files sent {stats['files_uploaded']}")
      last_state = state
    time.sleep(wait)


if __name__ == "__main__":
  main()
