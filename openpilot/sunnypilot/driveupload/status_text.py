# ruff: noqa: TID251  (wall-clock: the status file's time)
"""snjvirtual/sunnypilot: what the UI shows about the PC upload (sidebar metric, Settings row). No UI imports: testable."""
import json
import os
import time
from pathlib import Path

STATUS_FILE = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "DriveUpload.json"
STALE_S = 15 * 60  # the daemon rewrites it at least every few minutes while it runs

# state -> (sidebar word, colour name, sentence for Settings)
STATES = {
  "not_configured": ("SETUP", "disabled", "Not set up: no PC address yet"),
  "idle": ("SYNCED", "good", "Everything is on the PC"),
  "uploaded": ("SYNCED", "good", "Everything is on the PC"),
  "uploading": ("SENDING", "progress", "Sending to the PC"),
  "waiting_pc": ("WAITING", "warning", "Waiting for the PC (off or out of reach)"),
  "paused": ("PAUSED", "warning", "Paused on the PC"),
  "pc_full": ("PC FULL", "danger", "The PC is out of disk space"),
  "pc_limit": ("LIMIT", "warning", "The PC's drives folder reached its size limit"),
  "auth_error": ("KEY", "danger", "The PC refused the pairing key"),
  "stopped": ("HOLD", "disabled", "On hold while driving (Onroad Uploads is off)"),
}
OFF = ("OFF", "disabled", "Upload is not running")


def read_status(path: Path | None = None) -> dict:
  try:
    return json.loads((path or STATUS_FILE).read_text())
  except (OSError, ValueError):
    return {}


def classify(status: dict, now: float | None = None) -> tuple[str, str, str]:
  now = time.time() if now is None else now
  state = status.get("state")
  if state not in STATES or now - float(status.get("time", 0)) > STALE_S:
    return OFF
  return STATES[state]


def sidebar(status: dict, now: float | None = None) -> tuple[str, str]:
  word, color, _ = classify(status, now)
  return word, color


def describe(status: dict, now: float | None = None) -> str:
  """The Settings sentence. With several receivers (DriveUploadHost lists more than one PC) it names the one concerned."""
  _, _, sentence = classify(status, now)
  if classify(status, now) is OFF:
    return sentence
  state = status.get("state")
  pc = str(status.get("pc") or "")
  try:
    pcs = int(status.get("pcs", 1) or 1)
  except (TypeError, ValueError):
    pcs = 1
  if state == "waiting_pc" and pcs > 1:
    sentence = f"Waiting for a PC (none of the {pcs} in reach)"
  elif state in ("idle", "uploaded") and pcs > 1:
    sentence = "Everything is on the PCs" + (f", last to {pc}" if pc else "")
  elif pc and state != "not_configured":
    named = sentence.replace("The PC", pc, 1).replace("the PC", pc, 1)
    sentence = named if named != sentence else f"{sentence} ({pc})"
  if state == "uploading":
    files, left = int(status.get("pending_files", 0)), int(status.get("pending_bytes", 0))
    return f"{sentence}: {files} files, {left / 1e6:.0f} MB left"
  if state in ("idle", "uploaded"):
    total = int(status.get("files_uploaded", 0))
    return sentence if not total else f"{sentence} ({total} files sent since start)"
  return sentence
