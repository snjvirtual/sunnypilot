"""
snjvirtual C3XL: Mr-One's start-up flow for the C3XL's internal SPI panda (his pandad.py), used by pandad on a C3XL in
place of upstream's reset/recover alternation.

- reset the panda and wait for it (internal SPI panda first, so an external USB panda can't hide a missing internal one):
  15 s normally, 60 s more when a bootstub was written before (a slow first boot after a cold boot)
- no panda at all: the board may be blank (boards ship that way). Enter the STM32's ROM bootloader (built into the chip,
  can't be overwritten), write the bootstub, and ask for a full power cycle before the app is flashed. Writing a
  bootstub is a flash, so on a C3XL it only happens when the panda flash is allowed (panda_gate)
- state in /data/panda_bootstub_provisioned and /data/panda_cold_boot_required (Mr-One's fallback files; upstream's
  prebuilt params don't have his keys)
"""
import os
import time
from pathlib import Path

APP_BOOT_TIMEOUT = 15.0
POST_COLD_BOOT_TIMEOUT = 60.0
DFU_TIMEOUT = 5.0
COLD_BOOT_REQUIRED_FN = Path(os.environ.get("PANDA_COLD_BOOT_FN", "/data/panda_cold_boot_required"))
BOOTSTUB_PROVISIONED_FN = Path(os.environ.get("PANDA_BOOTSTUB_FN", "/data/panda_bootstub_provisioned"))


def _get(fn: Path) -> bool:
  try:
    return fn.read_text(encoding="utf-8").strip() == "1"
  except OSError:
    return False


def _set(fn: Path, value: bool) -> None:
  try:
    fn.parent.mkdir(parents=True, exist_ok=True)
    fn.write_text("1" if value else "0", encoding="utf-8")
  except OSError:
    pass


def bootstub_provisioned() -> bool:
  return _get(BOOTSTUB_PROVISIONED_FN)


def set_bootstub_provisioned(v: bool) -> None:
  _set(BOOTSTUB_PROVISIONED_FN, v)


def cold_boot_required() -> bool:
  return _get(COLD_BOOT_REQUIRED_FN)


def set_cold_boot_required(v: bool) -> None:
  _set(COLD_BOOT_REQUIRED_FN, v)


def wait_for_panda(Panda, timeout: float, sleep=time.sleep, clock=time.monotonic) -> list[str]:
  deadline = clock() + timeout
  while clock() < deadline:
    try:
      spi = Panda.spi_list()
    except Exception:
      spi = []
    if spi:
      return spi
    for serial in Panda.usb_list():
      try:
        with Panda(serial) as p:
          if p.is_internal():
            return [serial]
      except Exception:
        pass
    sleep(0.2)
  return []


def wait_for_internal_dfu(PandaDFU, timeout: float, sleep=time.sleep, clock=time.monotonic) -> list[str]:
  deadline = clock() + timeout
  while clock() < deadline:
    serials = PandaDFU.spi_list()
    if serials:
      return serials
    sleep(0.2)
  return []


def prepare_internal_bootstub(HARDWARE, PandaDFU, fw_path: str, cloudlog, flash_allowed: bool) -> bool:
  """ROM bootloader -> bootstub. True when the panda now needs a full power cycle before the app is flashed."""
  if not flash_allowed:
    cloudlog.error("C3XL: internal panda not found; writing a bootstub is a flash, which isn't allowed yet")
    return False
  HARDWARE.recover_internal_panda()
  serials = wait_for_internal_dfu(PandaDFU, DFU_TIMEOUT)
  if not serials:
    # a power cycle can't create a bootstub that was never written: no cold-boot prompt, retried next time
    cloudlog.error("Internal panda ROM bootloader did not appear; hardware bootstub recovery required")
    set_cold_boot_required(False)
    return False
  cloudlog.info(f"Internal panda ROM bootloader found: {serials[0]}")
  try:
    with PandaDFU(serials[0]) as dfu:
      with open(os.path.join(fw_path, dfu.get_mcu_type().config.bootstub_fn), "rb") as f:
        bootstub = f.read()
      cloudlog.info(f"Flashing internal panda bootstub ({len(bootstub)} bytes)")
      dfu.program_bootstub(bootstub)
  except Exception:
    set_cold_boot_required(False)
    raise
  cloudlog.warning("Bootstub flashed; a full power cycle is required before the app is flashed")
  set_bootstub_provisioned(True)
  set_cold_boot_required(True)
  return True


def find_panda(HARDWARE, Panda, PandaDFU, fw_path: str, cloudlog, flash_allowed: bool, wait_forever,
               first_attempt: bool = False) -> list[str]:
  """One attempt of Mr-One's flow. Returns the panda serials, or [] to try again.
  first_attempt: a panda that already answers is used as it is. The reset costs ~10 s on this board (the panda takes 10.3 s to
  enumerate again: Dec 16 boot logs) and buys nothing at boot: the device's reboot already cost the panda its heartbeat, so it is
  in its no-output mode until pandad sets it up. Every retry still goes through the reset and the recovery steps below."""
  if first_attempt:
    try:
      serials = Panda.spi_list()
    except Exception:
      serials = []
    if serials:
      cloudlog.info("Panda already running: connecting without a reset")
      return serials
  provisioned = bootstub_provisioned()
  set_cold_boot_required(False)  # a stale prompt is cleared at every new attempt
  HARDWARE.reset_internal_panda()
  serials = wait_for_panda(Panda, APP_BOOT_TIMEOUT)
  if serials:
    return serials
  if provisioned:
    cloudlog.info("Waiting for previously provisioned bootstub after cold boot")
    serials = wait_for_panda(Panda, POST_COLD_BOOT_TIMEOUT)
    if not serials:
      cloudlog.error("Provisioned bootstub did not enumerate after cold boot; hardware bootstub recovery required")
    return serials
  cloudlog.info("Panda did not enumerate after reset, checking internal ROM bootloader")
  if prepare_internal_bootstub(HARDWARE, PandaDFU, fw_path, cloudlog, flash_allowed):
    wait_forever()  # until the power cycle: don't let the manager retry app flashing right away
    return []
  serials = wait_for_panda(Panda, APP_BOOT_TIMEOUT)
  if not serials:
    cloudlog.warning("Panda still missing after ROM bootloader recovery, retrying")
  return serials


def flashed(version: str) -> None:
  """After a successful app flash: the bootstub stays marked provisioned for the device's lifetime."""
  set_bootstub_provisioned(True)
  set_cold_boot_required(False)
