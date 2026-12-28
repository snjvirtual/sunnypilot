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
    python -m openpilot.sunnypilot.c3xl.panda_gate flash-brake  # Mr-One's build + the brake pause of long and the Turn Signal Assist request

The brake build (firmware/panda_h7_mrone_brake.bin.signed, built from the Mr-One tree branch c3xl-fw-brake-blinker) is Mr-One's
firmware with two safety changes for the Hyundai CAN-FD long mode: a brake press pauses control and the release gives it back while
openpilot is engaged;
SPAS2 (the Turn Signal Assist request) may be sent while openpilot controls the car. It also forwards the camera's AEB status, and does
not set up a siren: this board has no audio chip, and the attempt cost 10 s per start or left the panda reporting registerDivergent.
Both builds are run as they are (same health and CAN layout).
Source: commit a6f82682 of that branch + firmware/panda_h7_mrone_brake.patch.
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
REQUEST_FILE = C3XL_DIR / "panda_flash_request"  # 'brake' or 'mrone': written by Settings, acted on by pandad at its next start
EXTRA = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
STATUS_FILE = EXTRA / "C3XLPanda.json"
MRONE_FIRMWARE = Path(__file__).resolve().parent / "firmware" / "panda_h7_mrone.bin.signed"
BRAKE_FIRMWARE = Path(__file__).resolve().parent / "firmware" / "panda_h7_mrone_brake.bin.signed"
# earlier brake builds still on pandas: run as the brake build (same health and CAN layout), so an update never strands a panda.
# 65fe23ae (Dec 11, also allowed a turn signal request while stopped and not engaged, for the Turn Signal Test that is gone now)
PREVIOUS_BRAKE_SIGNATURES = (
  bytes.fromhex("0a333c2a700758a0a362485d6e0f2938f7df61e3a70ca8ccab0b94533add3aea574aea85d1af943a37f23370202e84b8a4dee8749994da7a60e8a3ca" +
                "032c5f92970702d1019a18d5368deefee543d2b9bbc1b7b44b85c40c6d7212c8b317c9f916b1dec567615ea30dd4fb30766ff4cb3ea22795b146c547a9a376811e69a967"),
  # 167a0bbc (Dec 16, turn signal only while controlled; still blocks the camera's AEB status message)
  bytes.fromhex("68850c85ea04474128fdec17a5dbeb8cd60cfd085120a0147c34628364814ae8e8edf295f2be80a130488ea4e90495a9ad87c3c8167190f349f7917e" +
                "9efba0e62f6fb7829434bc0a1ad559a833dbf87e6b24fbd679a4de3388d90edde6908be575d76ae91b092a39a77fd1af36b0e589df99a7a9dc175221b3648ad6b719fbdb"),
  # a6f82682 (Dec 17, forwards the camera's AEB status; still sets up a siren this board doesn't have)
  bytes.fromhex("905bb7f64177da2101c186785308320c1b29b0d74b1c7c086185ce4773a30e60ab8fb51ea9924811e8daa3fe4cf6ccbdd8a51d9395932a489e145d11" +
                "0d6fa1993f56833f9a544f8134ed605285ef8b5dcc18f576cc19ab32ce5202b7657b91f4381341345ed063ae609261d90c78534860f7d3c9d3a76300c0daaa9bd32c061f"),
)
AEB_PASSTHROUGH_SIGNATURES = PREVIOUS_BRAKE_SIGNATURES[2:]  # the earlier builds that forward the camera's AEB status, as the bundled one does
SIGNATURE_LEN = 128  # at the end of a signed firmware file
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


def brake_signature() -> bytes:
  from panda import Panda
  return Panda.get_signature_from_firmware(str(BRAKE_FIRMWARE))


def known_signatures() -> tuple[bytes, ...]:
  """The signatures of the Mr-One builds this branch runs as they are: his, and his with the brake pause."""
  sigs = [mrone_signature()]
  try:
    sigs.append(brake_signature())
  except Exception:  # the bundled file or the panda library is missing: only Mr-One's own build is known
    pass
  return tuple(sigs) + PREVIOUS_BRAKE_SIGNATURES


def aeb_passthrough_firmware() -> bool:
  """The panda runs a brake build from a6f82682 on: it forwards the camera's ADRV_0x160 (AEB status) on camera SCC long, so
  openpilot must not send its own. From what pandad found at its start (C3XLPanda.json); any doubt: False (openpilot keeps sending
  its 0x160, as with every earlier firmware)."""
  st = read_status()
  if st.get("state") != "mrone_brake_firmware" or not st.get("signature"):
    return False
  if st["signature"] in [sig.hex()[:16] for sig in AEB_PASSTHROUGH_SIGNATURES]:
    return True
  try:
    return st["signature"] == brake_signature().hex()[:16]
  except Exception:
    return False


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
    known = known_signatures()
    if signature and signature in known:
      brake = signature != known[0]
      write_status("mrone_brake_firmware" if brake else "mrone_firmware", **info,
                   note="running Mr-One's panda firmware" + (" with the brake pause" if brake else "") + "; upstream's not flashed yet")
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


def request_flash(which: str) -> None:
  """Settings button: flash Mr-One's firmware ('mrone') or his with the brake pause ('brake') when pandad next starts (a reboot).
  Withdraws a permission for upstream's firmware: pandad would flash that over the build asked for here."""
  if which not in ("brake", "mrone"):
    raise ValueError(which)
  ALLOW_FILE.unlink(missing_ok=True)
  C3XL_DIR.mkdir(parents=True, exist_ok=True)
  REQUEST_FILE.write_text(which)


def flash_request() -> str | None:
  try:
    which = REQUEST_FILE.read_text().strip()
  except OSError:
    return None
  return which if which in ("brake", "mrone") else None


def flash_requested(panda) -> bool:
  """Called by pandad with the panda open, before anything uses it. Flashes the requested bundled firmware (the request is removed
  first, so a failure cannot repeat at every boot). True when it flashed. Also from the bootstub, where an interrupted flash leaves
  the panda: asking for it again is the way out."""
  which = flash_request()
  if which is None:
    return False
  REQUEST_FILE.unlink(missing_ok=True)
  ALLOW_FILE.unlink(missing_ok=True)  # upstream's firmware must not follow
  path, state = (BRAKE_FIRMWARE, "brake_flashed") if which == "brake" else (MRONE_FIRMWARE, "rolled_back")
  write_status("flashing_" + which)
  try:
    panda.flash(fn=str(path))  # not code=: that compares the panda with upstream's file, and skips the flash when they match
    if panda.bootstub or panda.get_signature() != path.read_bytes()[-SIGNATURE_LEN:]:
      raise RuntimeError("the panda does not run the firmware that was asked for")
  except Exception as e:
    write_status("flash_failed", error=f"{type(e).__name__}: {e}", wanted=which)
    raise
  write_status(state, note=f"{which} firmware flashed from Settings")
  return True


def current_firmware() -> str:
  """For Settings, from what pandad last found or flashed: 'brake' (the bundled build), 'brake_old' (an earlier one), 'mrone', 'failed'
  (none that this version runs, or an install that did not finish) or 'unknown'."""
  st = read_status()
  state = st.get("state", "")
  if state == "brake_flashed":
    return "brake"
  if state == "mrone_brake_firmware":
    return "brake_old" if st.get("signature") in [sig.hex()[:16] for sig in PREVIOUS_BRAKE_SIGNATURES] else "brake"
  if state in ("mrone_firmware", "rolled_back"):
    return "mrone"
  if state in ("flash_failed", "flash_needed") or state.startswith("flashing_"):
    return "failed"
  return "unknown"


def flash_bundled(path: Path, state: str, note: str) -> None:
  if subprocess.run(["pgrep", "-f", "selfdrive.pandad|./pandad"], capture_output=True).returncode == 0:
    raise SystemExit("pandad is running: stop openpilot first (tmux kill-server)")
  ALLOW_FILE.unlink(missing_ok=True)
  # a panda stuck in DFU: `python -c "from panda import PandaDFU; PandaDFU(PandaDFU.list()[0]).recover()"` first
  with _panda() as p:
    p.flash(fn=str(path))
  write_status(state, note=note)


def flash_brake() -> None:
  flash_bundled(BRAKE_FIRMWARE, "brake_flashed", "Mr-One's firmware with the brake pause flashed: this branch runs it as it is")
  print("Mr-One's firmware with the brake pause flashed. Reboot. Back: `rollback`. Setting off: file /data/params_extra/BrakePauseLongOff.")


def allow() -> None:
  C3XL_DIR.mkdir(parents=True, exist_ok=True)
  ALLOW_FILE.touch()
  print("allowed: pandad flashes upstream's firmware at its next start (reboot)")


def rollback() -> None:
  flash_bundled(MRONE_FIRMWARE, "rolled_back", "Mr-One firmware back: this branch runs it until the flash is allowed again")
  print("Mr-One's panda firmware flashed and the flash permission withdrawn: this branch runs it as is")


if __name__ == "__main__":
  cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
  if cmd == "status":
    status()
  elif cmd == "allow":
    allow()
  elif cmd == "rollback":
    rollback()
  elif cmd == "flash-brake":
    flash_brake()
  else:
    raise SystemExit(__doc__)
