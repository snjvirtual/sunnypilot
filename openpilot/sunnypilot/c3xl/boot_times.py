"""
snjvirtual C3XL: how long each boot step takes. Every step adds one line to /data/c3xl/boot_times.log:

  <boot id> <AGNOS version> <step> <seconds since the kernel started>

Steps, in order: launch (launch_chffrplus.sh starts), manager (its code is loaded), processes (the first processes start), then
panda (found, its program starts) and ui (first frame drawn). The bootloader's time before the kernel is not in it, and the
drive logs hold the rest (first carState, first modelV2). Compare two AGNOS versions with `cat /data/c3xl/boot_times.log`.
"""
import os
import time
from pathlib import Path

LOG = Path(os.environ.get("C3XL_BOOT_TIMES", "/data/c3xl/boot_times.log"))
_marked: set[str] = set()


def mark(step: str) -> None:
  """Once per process and step; never raises and never waits for the disk (no fsync)."""
  if os.environ.get("C3XL") != "1" or step in _marked:
    return
  _marked.add(step)
  try:
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text()[:8]
    version = Path("/VERSION").read_text().strip()
    with LOG.open("a") as f:
      f.write(f"{boot_id} {version} {step} {time.clock_gettime(time.CLOCK_BOOTTIME):.2f}\n")
  except OSError:
    pass
