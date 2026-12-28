"""
snjvirtual C3XL: Mr-One's start-up flow for the C3XL's internal SPI panda (his pandad.py), used by pandad on a C3XL in
place of upstream's reset/recover alternation.

- reset the panda and wait up to 30 s for it (internal SPI panda first, so an external USB panda can't hide a missing internal one)
- no panda at all: the board may be blank (boards ship that way). Enter the STM32's ROM bootloader (built into the chip,
  can't be overwritten), write the bootstub and jump into it, then the app is flashed. Only if the jump fails is a full power
  cycle asked for. Writing a bootstub is a flash, so on a C3XL it only happens when the panda flash is allowed (panda_gate)
- state in /data/panda_cold_boot_required (Mr-One's fallback file; upstream's prebuilt params don't have his key). His "bootstub
  provisioned" marker is gone (Mr-One 9767bfe, a54fd43): it was set on every healthy board, cost a missing panda 60 s more and
  then kept it out of the recovery above
"""
import os
import time
from pathlib import Path

APP_BOOT_TIMEOUT = 15.0
# After a reset. This board's panda answers after 10.3 s; what follows this wait rewrites the bootstub, so a healthy panda that is only
# slow must not get there (Mr-One: 15 s)
RESET_TIMEOUT = 30.0
FIRST_ANSWER_TIMEOUT = 6.0  # the first attempt waits this long for a panda that is still starting before it resets it
DFU_TIMEOUT = 5.0
COLD_BOOT_REQUIRED_FN = Path(os.environ.get("PANDA_COLD_BOOT_FN", "/data/panda_cold_boot_required"))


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


def wait_for_running_panda(Panda, timeout: float, sleep=time.sleep, clock=time.monotonic) -> list[str]:
  """The internal SPI panda, asked at least once."""
  deadline = clock() + timeout
  while True:
    try:
      serials = Panda.spi_list()
    except Exception:
      serials = []
    if serials or clock() >= deadline:
      return serials
    sleep(0.2)


def wait_for_internal_dfu(PandaDFU, timeout: float, sleep=time.sleep, clock=time.monotonic) -> list[str]:
  deadline = clock() + timeout
  while clock() < deadline:
    serials = PandaDFU.spi_list()
    if serials:
      return serials
    sleep(0.2)
  return []


def prepare_internal_bootstub(HARDWARE, Panda, PandaDFU, fw_path: str, cloudlog, flash_allowed: bool) -> bool:
  """ROM bootloader -> bootstub -> jump into it. True only when the bootstub was written but doesn't come up: the panda then needs a
  full power cycle before the app is flashed."""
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
      dfu.reset()  # jump into it: the chip would stay in the ROM bootloader until a power cycle otherwise
  except Exception:
    set_cold_boot_required(False)
    raise
  if wait_for_panda(Panda, APP_BOOT_TIMEOUT):
    cloudlog.info("Bootstub enumerated after the jump; continuing with app flashing")
    set_cold_boot_required(False)
    return False
  cloudlog.warning("Bootstub flashed but it did not enumerate after the jump; a full power cycle is required")
  set_cold_boot_required(True)
  return True


def find_panda(HARDWARE, Panda, PandaDFU, fw_path: str, cloudlog, flash_allowed: bool, wait_forever,
               first_attempt: bool = False) -> list[str]:
  """One attempt of Mr-One's flow. Returns the panda serials, or [] to try again.
  first_attempt: a panda that already answers is used as it is. The reset costs ~10 s on this board (the panda takes 10.3 s to
  enumerate again: Dec 16 boot logs) and buys nothing at boot: the device's reboot already cost the panda its heartbeat, so it is
  in its no-output mode until pandad sets it up. One that is still starting gets FIRST_ANSWER_TIMEOUT: a faster boot can reach this
  before the panda does, and a reset would start its 10 s again. Every retry goes through the reset and the recovery steps below."""
  if first_attempt:
    serials = wait_for_running_panda(Panda, FIRST_ANSWER_TIMEOUT)
    if serials:
      cloudlog.info("Panda already running: connecting without a reset")
      return serials
  set_cold_boot_required(False)  # a stale prompt is cleared at every new attempt
  HARDWARE.reset_internal_panda()
  serials = wait_for_panda(Panda, RESET_TIMEOUT)
  if serials:
    return serials
  cloudlog.info("Panda did not enumerate after reset, checking internal ROM bootloader")
  if prepare_internal_bootstub(HARDWARE, Panda, PandaDFU, fw_path, cloudlog, flash_allowed):
    wait_forever()  # until the power cycle: don't let the manager retry app flashing right away
    return []
  serials = wait_for_panda(Panda, APP_BOOT_TIMEOUT)
  if not serials:
    cloudlog.warning("Panda still missing after ROM bootloader recovery, retrying")
  return serials


def flashed(version: str) -> None:
  """After a successful app flash: any power cycle prompt is stale."""
  set_cold_boot_required(False)
