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
# c3xl-nav-stable: the brake-pause builds of Mr-One's firmware (installed from Settings on later builds) are run as they are: same
# health and CAN layout, and this build never asks for a brake pause or a turn signal, so the panda behaves as Mr-One's own
BRAKE_BUILD_SIGNATURES = (
  # cc48db91
  bytes.fromhex("05b890a1d2b1ab319b61d52618195e06900e705a2e31ad24d40de86536015f4a92c1d613ea741c1a7acc41" +
                "7b1104b21076a1170387a10c4c52d29a85a72a9860646820136d09c59ca34a62a3464422d9b65b028e9836" +
                "dd78b0501a95bd06d6094d647b29b32e731196cde4b78ab04d06d3aef93d4592913ded530e0aa5dcea09"),
  # c01a0e3e
  bytes.fromhex("3058577eb57ae9aaa0f30a66dc402c829127dc4f03df5c7c05d0963c33e0105ac2e12216a3a5b5e0c62b09" +
                "0d3dc76baa9cb1477e83e5c91d9d62a8ee5deba0eb9e689abd4d89e198cb3a7bb1d2d14d794a0bc5b36c67" +
                "1dfd54dd3c19eaa3ad85be399be2bb0269d70bc81627ab8767d1a19d0d1749db68f511abc08274ea8cc4"),
  # 4708e99c
  bytes.fromhex("ad3b9e08c8c1b05db5388aa629d2285788e4efc76d470a8264019ffbd871f83f7cb711e6a8a36ac87ab576" +
                "09cde1fa382a413858a5f4a1d198744aee5af41ceb5b9b5b6b8af86c5efbab9c8a0adc9d107c1d1bda9e5c" +
                "4a53ff9a92f5c877d4140a835de7725b06ec110df5cca2e65a02eb7c5e9c561f12e1b79feca65d14d19c"),
  # 65fe23ae
  bytes.fromhex("0a333c2a700758a0a362485d6e0f2938f7df61e3a70ca8ccab0b94533add3aea574aea85d1af943a37f233" +
                "70202e84b8a4dee8749994da7a60e8a3ca032c5f92970702d1019a18d5368deefee543d2b9bbc1b7b44b85" +
                "c40c6d7212c8b317c9f916b1dec567615ea30dd4fb30766ff4cb3ea22795b146c547a9a376811e69a967"),
  # 167a0bbc
  bytes.fromhex("68850c85ea04474128fdec17a5dbeb8cd60cfd085120a0147c34628364814ae8e8edf295f2be80a130488e" +
                "a4e90495a9ad87c3c8167190f349f7917e9efba0e62f6fb7829434bc0a1ad559a833dbf87e6b24fbd679a4" +
                "de3388d90edde6908be575d76ae91b092a39a77fd1af36b0e589df99a7a9dc175221b3648ad6b719fbdb"),
)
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
    if signature and signature in BRAKE_BUILD_SIGNATURES:
      write_status("mrone_brake_firmware", **info, note="running Mr-One's panda firmware with the brake pause (run as Mr-One's)")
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
