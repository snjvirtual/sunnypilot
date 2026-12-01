#!/usr/bin/env python3
import subprocess
import time
import threading

import openpilot.cereal.messaging as messaging
from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.selfdrive.selfdrived import beep_settings

# AudibleAlert ordinals (opendbc car.capnp), so the raw value maps to a name whatever the enum's Python type
ALERT_ORDER = ["none", "engage", "disengage", "refuse", "warningSoft", "warningImmediate", "prompt", "promptRepeat",
               "promptDistracted"]
SETTINGS_REFRESH_S = 2.0

AudibleAlert = car.CarControl.HUDControl.AudibleAlert

class Beepd:
  def __init__(self):
    self.current_alert = AudibleAlert.none
    self.params = Params()
    self._settings = beep_settings.load()
    self._settings_read_at = time.monotonic()
    self._speedcam_counter = None
    self.enable_gpio()
    #self.startup_beep()

  def enable_gpio(self):
    # 尝试 export，忽略已 export 的错误
    try:
      subprocess.run("echo 42 | sudo tee /sys/class/gpio/export",
                     shell=True,
                     stderr=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL,
                     encoding='utf8')
    except Exception:
      pass
    subprocess.run("echo \"out\" | sudo tee /sys/class/gpio/gpio42/direction",
                   shell=True,
                   stderr=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,
                   encoding='utf8')

  def _beep(self, on, force=False):
    if on and not force and not self.params.get_bool("BeepEnabled"):
      return
    val = "1" if on else "0"
    subprocess.run(f"echo \"{val}\" | sudo tee /sys/class/gpio/gpio42/value",
                   shell=True,
                   stderr=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL,
                   encoding='utf8')




  #def startup_beep(self):
    #self._beep(True)
    #time.sleep(0.1)
    #self._beep(False)

  def dispatch_beep(self, func):
    threading.Thread(target=func, daemon=True).start()

  def update_alert(self, new_alert):
    # snjvirtual/sp: per-alert selection (Settings > Visuals > Alert Beeper), see beep_settings.py
    if new_alert != self.current_alert:
      self.current_alert = new_alert
      name = ALERT_ORDER[int(new_alert)] if 0 <= int(new_alert) < len(ALERT_ORDER) else "none"
      print(f"[BEEP] New alert: {name}")
      if name in beep_settings.ALERTS and self._alert_enabled(name):
        self.dispatch_beep(lambda: self.play(name))

  def _alert_enabled(self, name):
    now = time.monotonic()
    if now - self._settings_read_at > SETTINGS_REFRESH_S:
      self._settings_read_at = now
      self._settings = beep_settings.load()
    return self._settings.get(name, False)

  def play(self, name, force=False):
    for on_s, off_s in beep_settings.ALERTS[name][3]:
      self._beep(True, force=force)
      time.sleep(on_s)
      self._beep(False)
      time.sleep(off_s)

  def check_test_request(self):
    name = beep_settings.take_test_request()
    if name:
      self.dispatch_beep(lambda: self.play(name, force=True))

  def check_speed_camera(self, sm):
    """snjvirtual/sp: speedcamd raises speedCameraSP.beepCounter when the speed-camera tune should play."""
    if sm.updated['speedCameraSP']:
      counter = sm['speedCameraSP'].beepCounter
      if self._speedcam_counter is not None and counter > self._speedcam_counter and self._alert_enabled("speedCamera"):
        self.dispatch_beep(lambda: self.play("speedCamera"))
      self._speedcam_counter = counter

  def get_audible_alert(self, sm):
    if sm.updated['selfdriveState']:
      new_alert = sm['selfdriveState'].alertSound.raw
      self.update_alert(new_alert)

  def test_beepd_thread(self):
    frame = 0
    rk = Ratekeeper(20)
    pm = messaging.PubMaster(['selfdriveState'])
    while True:
      cs = messaging.new_message('selfdriveState')
      if frame == 20:
        cs.selfdriveState.alertSound = AudibleAlert.engage
      if frame == 40:
        cs.selfdriveState.alertSound = AudibleAlert.disengage
      if frame == 60:
        cs.selfdriveState.alertSound = AudibleAlert.prompt
      if frame == 80:
        cs.selfdriveState.alertSound = AudibleAlert.disengage
      if frame == 85:
        cs.selfdriveState.alertSound = AudibleAlert.prompt

      pm.send("selfdriveState", cs)
      frame += 1
      rk.keep_time()

  def beepd_thread(self, test=False):
    if test:
      threading.Thread(target=self.test_beepd_thread, daemon=True).start()

    sm = messaging.SubMaster(['selfdriveState', 'speedCameraSP'])
    rk = Ratekeeper(20)

    while True:
      sm.update(0)
      self.get_audible_alert(sm)
      self.check_test_request()
      self.check_speed_camera(sm)
      rk.keep_time()

def main():
  s = Beepd()
  s.beepd_thread(test=False)  # 改成 True 可启用模拟测试数据

if __name__ == "__main__":
  main()
