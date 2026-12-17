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
# snjvirtual C3XL: the exit / turn chime is off; it plays again only while this file exists (touch it to opt back in)
NAV_BEEP_FILE = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra")) / "NavBeepEnabled"
WARNINGS = (AudibleAlert.refuse, AudibleAlert.prompt, AudibleAlert.warningSoft)
# snjvirtual C3XL: the speed-camera tune of c3xl-dev-vision: three short beeps and a long one, (on, off) seconds
SPEED_CAMERA_TUNE = ((0.12, 0.12), (0.12, 0.12), (0.12, 0.35), (0.8, 0.0))
# snjvirtual C3XL: an exit or turn is coming (nav_prompts.py): two medium beeps, unlike the engage, disengage and warning patterns
NAV_PROMPT_TUNE = ((0.25, 0.2), (0.25, 0.0))


def sudo_write(path: str, value: str) -> None:
  subprocess.run(["sudo", "tee", path], input=value, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 check=False)


class Beeper:
  def __init__(self, write=sudo_write, sleep=time.sleep):
    self.write, self.sleep = write, sleep
    self.current = AudibleAlert.none
    # snjvirtual C3XL: one pattern at a time. Each pattern ran in its own thread and every on/off is a separate `sudo tee` (tens of
    # ms), so two overlapping patterns (a warning during the engage beep, the speed-camera tune) could finish their writes out of
    # order and leave the buzzer on until the next beep (the "stuck beeper" that re-engaging cleared).
    self._lock = threading.Lock()
    self._on = False

  def enable_gpio(self) -> None:
    if not GPIO_DIR.exists():
      self.write("/sys/class/gpio/export", GPIO)  # fails harmlessly when already exported
    self.write(f"{GPIO_DIR}/direction", "out")

  def set(self, on: bool) -> None:
    if on and DISABLED_FILE.exists():
      return
    self._on = on
    self.write(f"{GPIO_DIR}/value", "1" if on else "0")

  def pattern(self, count: int, on_s: float, off_s: float) -> None:
    self.tune([(on_s, off_s)] * count)

  def tune(self, steps) -> None:
    with self._lock:
      try:
        for on_s, off_s in steps:
          self.set(True)
          self.sleep(on_s)
          self.set(False)
          self.sleep(off_s)
      finally:
        self.set(False)  # whatever happened, the buzzer ends off

  def idle_check(self) -> None:
    """Called by the loop: nothing playing but the buzzer was left on (a lost write): switch it off."""
    if self._on and not self._lock.locked():
      self.set(False)

  def pattern_for(self, alert):
    """(count, on, off) as Mr-One's timings, or None."""
    if alert == AudibleAlert.engage:
      return (1, 0.05, 0.0)
    if alert == AudibleAlert.disengage:
      return (2, 0.01, 0.01)
    if alert in WARNINGS:
      return (3, 0.01, 0.01)
    return None

  speedcam_counter = None

  def update_speed_camera(self, counter: int) -> None:
    """snjvirtual C3XL: speedcamd raises speedCameraSP.beepCounter when the speed-camera tune should play."""
    if self.speedcam_counter is not None and counter > self.speedcam_counter:
      threading.Thread(target=self.tune, args=(SPEED_CAMERA_TUNE,), daemon=True).start()
    self.speedcam_counter = counter

  def nav_prompt(self) -> None:
    """snjvirtual C3XL: the exit or turn chime (Alert Beeper off = silent, like every other beep)."""
    threading.Thread(target=self.tune, args=(NAV_PROMPT_TUNE,), daemon=True).start()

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
  from openpilot.sunnypilot.c3xl.nav_prompts import NavPrompter
  b = Beeper()
  b.enable_gpio()
  prompter = NavPrompter()
  sm = messaging.SubMaster(["selfdriveState", "speedCameraSP", "navInstruction", "carState"])
  rk = Ratekeeper(20, print_delay_threshold=None)
  while True:
    sm.update(0)
    b.idle_check()
    if sm.updated["selfdriveState"]:
      b.update(sm["selfdriveState"].alertSound.raw)
    if sm.updated["speedCameraSP"]:
      b.update_speed_camera(sm["speedCameraSP"].beepCounter)
    # snjvirtual C3XL: navigation events no longer beep (the driver asked for silence); NavBeepEnabled brings it back
    if sm.updated["navInstruction"] and NAV_BEEP_FILE.exists():
      instruction = sm["navInstruction"]
      v_ego = sm["carState"].vEgo if sm.alive["carState"] else 0.0
      if prompter.update(sm.valid["navInstruction"], instruction.maneuverDistance, instruction.maneuverType,
                         instruction.maneuverModifier, instruction.maneuverPrimaryText, v_ego, instruction.speedLimit):
        b.nav_prompt()
    rk.keep_time()


if __name__ == "__main__":
  main()
