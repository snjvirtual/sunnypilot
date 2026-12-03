#!/usr/bin/env python3
"""
snjvirtual C3XL: Mr-One's buzzer (his selfdrive/selfdrived/beep.py). The C3XL has no speaker; a buzzer on GPIO 42 gives
1 beep on engage, 2 on disengage, 3 on refuse / prompt / soft warning.

On by default; off when /data/params_extra/BeepDisabled exists (Mr-One's BeepEnabled param isn't in upstream's
prebuilt params list).
"""
import os
import subprocess
import threading
import time
from pathlib import Path

from opendbc.car.structs import car

AudibleAlert = car.CarControl.HUDControl.AudibleAlert
GPIO = "42"
GPIO_DIR = Path(f"/sys/class/gpio/gpio{GPIO}")
DISABLED_FILE = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "BeepDisabled"
WARNINGS = (AudibleAlert.refuse, AudibleAlert.prompt, AudibleAlert.warningSoft)


def sudo_write(path: str, value: str) -> None:
  subprocess.run(["sudo", "tee", path], input=value, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 check=False)


class Beeper:
  def __init__(self, write=sudo_write, sleep=time.sleep):
    self.write, self.sleep = write, sleep
    self.current = AudibleAlert.none

  def enable_gpio(self) -> None:
    if not GPIO_DIR.exists():
      self.write("/sys/class/gpio/export", GPIO)  # fails harmlessly when already exported
    self.write(f"{GPIO_DIR}/direction", "out")

  def set(self, on: bool) -> None:
    if on and DISABLED_FILE.exists():
      return
    self.write(f"{GPIO_DIR}/value", "1" if on else "0")

  def pattern(self, count: int, on_s: float, off_s: float) -> None:
    for _ in range(count):
      self.set(True)
      self.sleep(on_s)
      self.set(False)
      self.sleep(off_s)

  def pattern_for(self, alert):
    """(count, on, off) as Mr-One's timings, or None."""
    if alert == AudibleAlert.engage:
      return (1, 0.05, 0.0)
    if alert == AudibleAlert.disengage:
      return (2, 0.01, 0.01)
    if alert in WARNINGS:
      return (3, 0.01, 0.01)
    return None

  def update(self, alert) -> None:
    if alert == self.current:
      return
    self.current = alert
    p = self.pattern_for(alert)
    if p is not None:
      threading.Thread(target=self.pattern, args=p, daemon=True).start()


def main():
  import openpilot.cereal.messaging as messaging
  from openpilot.common.realtime import Ratekeeper
  b = Beeper()
  b.enable_gpio()
  sm = messaging.SubMaster(["selfdriveState"])
  rk = Ratekeeper(20, print_delay_threshold=None)
  while True:
    sm.update(0)
    if sm.updated["selfdriveState"]:
      b.update(sm["selfdriveState"].alertSound.raw)
    rk.keep_time()


if __name__ == "__main__":
  main()
