#!/usr/bin/env python3
"""
snjvirtual/sunnypilot C3XL: the internal panda's firmware.

The C3XL's panda (a custom SPI board with an STM32H725) runs Mr-One's firmware build. Upstream's firmware must replace
it: openpilot and the panda share the safety code and the health/CAN packet layout, so new openpilot with old firmware
is both refused (protocol mismatch) and unsafe. But upstream's firmware identifies the board from ID pins and the MCU
package, and halts on a board it doesn't recognise (Mr-One's build doesn't). Until that's checked on this board,
flashing is not automatic on a C3XL:

- until the user allows the flash (/data/c3xl/allow_panda_flash), a panda running Mr-One's firmware (the bundled
  build, matched by signature) is used as it is: its health/CAN structs, SPI commands and safety params are the ones
  this branch's native pandad uses (checked against his source), so the UI sees the panda. Any other firmware is
  not run
- allowed only when the board reports a type upstream's firmware knows (red panda or tres pins)
- going back: `panda_gate.py rollback` flashes Mr-One's firmware (bundled here) and withdraws the permission

    python -m openpilot.sunnypilot.c3xl.panda_gate status
    python -m openpilot.sunnypilot.c3xl.panda_gate allow
    python -m openpilot.sunnypilot.c3xl.panda_gate rollback     # with openpilot stopped (tmux kill-server)
Status: /data/params_extra/C3XLPanda.json
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from openpilot.sunnypilot.c3xl import IS_C3XL

C3XL_DIR = Path(os.environ.get("C3XL_DIR", "/data/c3xl"))
ALLOW_FILE = C3XL_DIR / "allow_panda_flash"
EXTRA = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
STATUS_FILE = EXTRA / "C3XLPanda.json"
MRONE_FIRMWARE = Path(__file__).resolve().parent / "firmware" / "panda_h7_mrone.bin.signed"
FLASHABLE_TYPES = (b'\x07', b'\x09')  # red panda, tres: boards upstream's detect_board_type accepts


class FlashNotAllowed(Exception):
  pass


def flash_allowed() -> bool:
  return (not IS_C3XL) or ALLOW_FILE.exists()


def write_status(state: str, **extra) -> None:
  try:
    EXTRA.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "time": time.time(), **extra}))
    os.replace(tmp, STATUS_FILE)
  except OSError:
    pass


def read_status() -> dict:
  try:
    return json.loads(STATUS_FILE.read_text())
  except (OSError, ValueError):
    return {}


def mrone_signature() -> bytes:
  from panda import Panda
  return Panda.get_signature_from_firmware(str(MRONE_FIRMWARE))


def check_flash(hw_type: bytes, version: str, signature: bytes, expected: bytes) -> bool:
  """Called by pandad before it flashes. True: flash. False: keep and run the current (Mr-One's) firmware.
  Raises FlashNotAllowed when a C3XL panda must not be flashed and its firmware can't be run either."""
  if not IS_C3XL:
    return True
  info = {"hw_type": hw_type.hex(), "version": version, "signature": signature.hex()[:16], "expected": expected.hex()[:16]}
  if hw_type not in FLASHABLE_TYPES:
    write_status("unknown_board", **info, note="upstream firmware would not recognise this board: not flashed")
    raise FlashNotAllowed(f"board type {hw_type!r} not known to upstream firmware")
  if not ALLOW_FILE.exists():
    if signature and signature == mrone_signature():
      write_status("mrone_firmware", **info, note="running Mr-One's panda firmware; upstream's not flashed yet")
      return False
    write_status("flash_needed", **info, note="unknown panda firmware: not run, allow the flash to replace it")
    raise FlashNotAllowed("panda flash not allowed yet")
  write_status("flashing", **info)
  return True


def flashed_ok(version: str) -> None:
  if IS_C3XL:
    write_status("ok", version=version)


# ---------------------------------------------------------------- command line

def _panda():
  from panda import Panda
  serials = Panda.spi_list() or Panda.list()
  if not serials:
    raise SystemExit("no panda found (in DFU mode? see rollback())")
  return Panda(serials[0])


def status() -> None:
  print(json.dumps(read_status(), indent=2) or "{}")
  print(f"flash allowed: {flash_allowed()}  (C3XL={IS_C3XL})")
  try:
    with _panda() as p:
      print(f"panda: type {p.get_type().hex()}, version {p.get_version()}, signature {p.get_signature().hex()[:16]}")
  except Exception as e:  # pandad may be holding the panda
    print(f"panda not read: {type(e).__name__}: {e}")


def allow() -> None:
  C3XL_DIR.mkdir(parents=True, exist_ok=True)
  ALLOW_FILE.touch()
  print("allowed: pandad flashes upstream's firmware at its next start (reboot)")


def rollback() -> None:
  if subprocess.run(["pgrep", "-f", "selfdrive.pandad|./pandad"], capture_output=True).returncode == 0:
    raise SystemExit("pandad is running: stop openpilot first (tmux kill-server)")
  ALLOW_FILE.unlink(missing_ok=True)
  code = MRONE_FIRMWARE.read_bytes()
  # a panda stuck in DFU: `python -c "from panda import PandaDFU; PandaDFU(PandaDFU.list()[0]).recover()"` first
  # (writes a bootstub that boots), then run this again
  with _panda() as p:
    p.flash(code=code)
  write_status("rolled_back", note="Mr-One firmware back: this branch runs it until the flash is allowed again")
  print("Mr-One's panda firmware flashed and the flash permission withdrawn: this branch runs it as is")


if __name__ == "__main__":
  cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
  if cmd == "status":
    status()
  elif cmd == "allow":
    allow()
  elif cmd == "rollback":
    rollback()
  else:
    raise SystemExit(__doc__)
