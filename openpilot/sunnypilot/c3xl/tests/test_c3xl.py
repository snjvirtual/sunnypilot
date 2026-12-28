import os
"""snjvirtual C3XL layer: driver monitoring off, panda flash gate, process list. Runs off-device (no native libs)."""
import ast
import importlib
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from openpilot.cereal import log

BASEDIR = Path(__file__).resolve().parents[4]


# ---------------------------------------------------------------- driver monitoring off

def test_monitoring_state_never_alerts():
  from openpilot.sunnypilot.c3xl.dm_stub import fill_monitoring_state
  msg = log.Event.new_message()
  msg.init("driverMonitoringState")
  fill_monitoring_state(msg)
  dm = msg.driverMonitoringState
  assert dm.alertLevel == log.DriverMonitoringState.AlertLevel.none
  assert not dm.lockout and not dm.alwaysOnLockout and not dm.noResponseForceDecel
  assert dm.activePolicy == log.DriverMonitoringState.MonitoringPolicy.wheeltouch
  assert not dm.isRHD  # Taiwan: left-hand drive (modeld reads it)


def test_driver_state_usable_by_ui():
  # onroad/driver_state.py does elementwise math with 3-vectors: empty lists would break it
  from openpilot.sunnypilot.c3xl.dm_stub import fill_no_face
  msg = log.Event.new_message()
  msg.init("driverStateV2")
  fill_no_face(msg, 7)
  ds = msg.driverStateV2
  assert ds.frameId == 7
  for side in (ds.leftDriverData, ds.rightDriverData):
    assert len(side.faceOrientation) == 3 and len(side.facePosition) == 2
    assert side.faceProb == 0.0
  v = np.array(ds.leftDriverData.faceOrientation) * np.ones(3)
  assert v.shape == (3,)


def test_selfdrived_mutes_only_on_c3xl():
  """The user's choice (as Mr-One): these checks raise no event on a C3XL, gated by c3xl_mute; noGps stays."""
  src = (BASEDIR / "openpilot/selfdrive/selfdrived/selfdrived.py").read_text()
  assert "self.camera_packets.remove(\"cabinCameraState\")" in src
  assert 'self.c3xl_mute = os.getenv("C3XL") == "1"' in src
  assert src.count("c3xl_mute") >= 7
  i = src.index("self.events.add(EventName.processNotRunning)")
  assert "if not self.c3xl_mute:" in src[i - 80:i]
  assert "self.events.add(EventName.noGps)" in src and "c3xl_mute" not in src[src.index("EventName.noGps") - 200:src.index("EventName.noGps")]


# ---------------------------------------------------------------- process list

def _procs():
  tree = ast.parse((BASEDIR / "openpilot/system/manager/process_config.py").read_text())
  out = {}
  for node in ast.walk(tree):
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("PythonProcess", "NativeProcess", "DaemonProcess"):
      name = node.args[0].value
      enabled = next((ast.unparse(k.value) for k in node.keywords if k.arg == "enabled"), "True")
      out[name] = enabled
  return out


@pytest.mark.parametrize("name", ["dmonitoringmodeld", "dmonitoringd", "micd", "manage_athenad", "manage_sunnylinkd",
                                  "sunnylink_registration_manager", "statsd_sp", "backup_manager"])
def test_off_on_c3xl(name):
  assert "not C3XL" in _procs()[name]


def test_stub_only_on_c3xl():
  assert _procs()["c3xl_dm_stub"] == "C3XL"


# ---------------------------------------------------------------- panda gate

@pytest.fixture
def gate(tmp_path, monkeypatch):
  monkeypatch.setenv("C3XL_DIR", str(tmp_path / "c3xl"))
  monkeypatch.setenv("PARAMS_EXTRA_DIR", str(tmp_path / "extra"))
  import openpilot.sunnypilot.c3xl.panda_gate as g
  g = importlib.reload(g)
  monkeypatch.setattr(g, "IS_C3XL", True)
  return g


def test_gate_off_device_not_c3xl(gate, monkeypatch):
  monkeypatch.setattr(gate, "IS_C3XL", False)
  assert gate.flash_allowed()
  gate.check_flash(b"\x00", "", b"", b"")  # not a C3XL: upstream behaviour untouched


def test_gate_blocks_until_allowed(gate):
  assert not gate.flash_allowed()
  with pytest.raises(gate.FlashNotAllowed):
    gate.check_flash(b"\x09", "DEV", b"\x01" * 8, b"\x02" * 8)
  assert gate.read_status()["state"] == "flash_needed"
  gate.allow()
  assert gate.flash_allowed()
  assert gate.check_flash(b"\x09", "DEV", b"\x01" * 8, b"\x02" * 8)
  assert gate.read_status()["state"] == "flashing"


def test_gate_runs_mrone_firmware_until_allowed(gate, monkeypatch):
  monkeypatch.setattr(gate, "mrone_signature", lambda: b"mrone")
  assert gate.check_flash(b"\x09", "DEV", b"mrone", b"up") is False  # keep it, pandad runs
  assert gate.read_status()["state"] == "mrone_firmware"
  with pytest.raises(gate.FlashNotAllowed):
    gate.check_flash(b"\x09", "bootstub", b"", b"up")  # a bootstub can't run
  gate.allow()
  assert gate.check_flash(b"\x09", "DEV", b"mrone", b"up") is True


def test_mrone_signature_is_the_device_panda(gate):
  pytest.importorskip("panda")
  assert gate.mrone_signature().hex()[:16] == "647c9b7c943ce0c9"  # read from the C3XL's panda in phase 0


@pytest.mark.parametrize("hw", [b"\x00", b"\x0a", b"\xb1"])
def test_gate_unknown_board_never_flashed(gate, hw):
  gate.allow()  # even when allowed
  with pytest.raises(gate.FlashNotAllowed):
    gate.check_flash(hw, "DEV", b"", b"")
  assert gate.read_status()["state"] == "unknown_board"


def test_gate_also_runs_the_brake_pause_build(gate, monkeypatch):
  monkeypatch.setattr(gate, "mrone_signature", lambda: b"mrone")
  monkeypatch.setattr(gate, "brake_signature", lambda: b"brake")
  assert gate.check_flash(b"\x09", "DEV", b"brake", b"up") is False
  assert gate.read_status()["state"] == "mrone_brake_firmware"
  assert gate.check_flash(b"\x09", "DEV", b"mrone", b"up") is False
  assert gate.read_status()["state"] == "mrone_firmware"
  with pytest.raises(gate.FlashNotAllowed):
    gate.check_flash(b"\x09", "DEV", b"other", b"up")  # any other firmware is still refused


def test_gate_runs_mrone_when_the_brake_file_cannot_be_read(gate, monkeypatch):
  monkeypatch.setattr(gate, "mrone_signature", lambda: b"mrone")

  def broken():
    raise FileNotFoundError

  monkeypatch.setattr(gate, "brake_signature", broken)
  assert gate.known_signatures() == (b"mrone",) + gate.PREVIOUS_BRAKE_SIGNATURES
  assert gate.check_flash(b"\x09", "DEV", b"mrone", b"up") is False


def test_a_panda_still_on_the_previous_brake_build_keeps_running(gate, monkeypatch):
  # an update must never strand a panda: the build of Dec 11 is run as the brake build until the new one is installed
  monkeypatch.setattr(gate, "mrone_signature", lambda: b"mrone")
  monkeypatch.setattr(gate, "brake_signature", lambda: b"brake")
  old = gate.PREVIOUS_BRAKE_SIGNATURES[0]
  assert len(old) == 128
  assert gate.check_flash(b"\x09", "DEV", old, b"up") is False
  assert gate.read_status()["state"] == "mrone_brake_firmware"


def test_bundled_brake_build_is_the_one_without_the_turn_signal_test(gate):
  code = gate.BRAKE_FIRMWARE.read_bytes()
  assert b"DEV-59db747f-DEBUG" in code  # + the camera's AEB status forwarded (camera SCC long), no siren set-up (registerDivergent)
  assert code[-128:] not in gate.PREVIOUS_BRAKE_SIGNATURES
  assert b"59db747f" in gate.BRAKE_FIRMWARE.with_name("panda_h7_mrone_brake.patch").read_bytes()[:20]  # its source is next to it


def test_brake_firmware_bundled_and_different(gate):
  assert len(gate.BRAKE_FIRMWARE.read_bytes()) > 50_000
  assert gate.BRAKE_FIRMWARE.read_bytes() != gate.MRONE_FIRMWARE.read_bytes()
  pytest.importorskip("panda")
  assert gate.brake_signature() != gate.mrone_signature()


def test_flashing_refuses_while_pandad_runs(gate, monkeypatch):
  class Running:
    returncode = 0
  monkeypatch.setattr(gate.subprocess, "run", lambda *a, **k: Running())
  with pytest.raises(SystemExit):
    gate.flash_brake()
  with pytest.raises(SystemExit):
    gate.rollback()


class FlashedPanda:
  """Panda.flash as it is in panda/python: nothing is written when the panda already runs `fn` (upstream's file if not given)."""
  UPSTREAM = b"u" * 128

  def __init__(self, sig=b"", bootstub=False):
    self.sig, self.bootstub, self.flashed = sig, bootstub, []

  def get_signature(self):
    return self.sig

  def flash(self, fn=None, code=None):
    if self.sig == (self.UPSTREAM if fn is None else Path(fn).read_bytes()[-128:]):
      return
    self.flashed.append(code or Path(fn).read_bytes())
    self.sig, self.bootstub = self.flashed[-1][-128:], False


def test_settings_request_flashes_the_bundled_build_once(gate):
  panda = FlashedPanda()
  assert gate.flash_request() is None and not gate.flash_requested(panda)
  gate.request_flash("brake")
  assert gate.flash_request() == "brake"
  assert gate.flash_requested(panda) is True
  assert panda.flashed == [gate.BRAKE_FIRMWARE.read_bytes()]
  assert gate.flash_request() is None  # removed before flashing: no repeat at the next boot
  assert gate.current_firmware() == "brake"
  gate.request_flash("mrone")
  assert gate.flash_requested(panda) is True
  assert panda.flashed[-1] == gate.MRONE_FIRMWARE.read_bytes()
  assert gate.current_firmware() == "mrone"


@pytest.mark.parametrize("panda", [FlashedPanda(FlashedPanda.UPSTREAM), FlashedPanda(bootstub=True)], ids=["upstream", "interrupted flash"])
def test_settings_request_flashes_our_build_over_anything(gate, panda):
  gate.request_flash("brake")
  assert gate.flash_requested(panda) is True
  assert panda.flashed == [gate.BRAKE_FIRMWARE.read_bytes()]


def test_settings_request_withdraws_the_permission_for_upstreams_firmware(gate):
  gate.allow()
  gate.request_flash("brake")
  assert not gate.ALLOW_FILE.exists()
  gate.allow()  # made by hand between the request and the restart
  panda = FlashedPanda()
  gate.flash_requested(panda)
  assert not gate.ALLOW_FILE.exists()
  assert gate.check_flash(b"\x09", "DEV", panda.sig, FlashedPanda.UPSTREAM) is False  # ours runs, nothing is flashed over it
  assert gate.read_status()["state"] == "mrone_brake_firmware"


def test_settings_reports_a_flash_that_did_not_take(gate):
  class Deaf(FlashedPanda):
    def flash(self, fn=None, code=None):
      pass

  gate.request_flash("brake")
  with pytest.raises(RuntimeError):
    gate.flash_requested(Deaf(b"old"))
  assert gate.read_status()["state"] == "flash_failed"
  assert gate.current_firmware() == "failed"


def test_settings_says_which_build_the_panda_runs(gate):
  assert gate.current_firmware() == "unknown"
  pytest.importorskip("panda")
  for sig, name in [(gate.brake_signature(), "brake"), (gate.mrone_signature(), "mrone"), *((s, "brake_old") for s in gate.PREVIOUS_BRAKE_SIGNATURES)]:
    assert gate.check_flash(b"\x09", "DEV", sig, b"up") is False
    assert gate.current_firmware() == name
  with pytest.raises(gate.FlashNotAllowed):
    gate.check_flash(b"\x09", "bootstub", b"", b"up")
  assert gate.current_firmware() == "failed"


def test_a_failed_flash_is_reported_and_not_repeated(gate):
  class Broken:
    def flash(self, fn=None, code=None):
      raise RuntimeError("usb")

  gate.request_flash("brake")
  with pytest.raises(RuntimeError):
    gate.flash_requested(Broken())
  assert gate.flash_request() is None
  assert gate.read_status()["state"] == "flash_failed"


def test_unknown_request_is_refused_and_ignored(gate):
  with pytest.raises(ValueError):
    gate.request_flash("upstream")
  gate.REQUEST_FILE.parent.mkdir(parents=True, exist_ok=True)
  gate.REQUEST_FILE.write_text("junk")
  assert gate.flash_request() is None


def test_rollback_firmware_bundled(gate):
  data = gate.MRONE_FIRMWARE.read_bytes()
  assert len(data) > 50_000


# ---------------------------------------------------------------- pandad with the gate

class FakePanda:
  SUPPORTED_DEVICES = (b"\x07", b"\x09", b"\x0a")
  flashed = 0

  def __init__(self, serial, hw=b"\x09", sig=b"old"):
    self.bootstub, self.hw, self.sig = False, hw, sig

  def get_type(self):
    return self.hw

  def is_internal(self):
    return True

  def get_version(self):
    return "DEV"

  def get_signature(self):
    return self.sig

  def flash(self):
    FakePanda.flashed += 1
    self.sig = b"new"

  def close(self):
    pass


@pytest.fixture
def pandad(monkeypatch, gate):
  params = types.ModuleType("openpilot.common.params")
  params.Params = object
  swaglog = types.ModuleType("openpilot.common.swaglog")
  swaglog.cloudlog = types.SimpleNamespace(info=print, warning=print, error=print, exception=print, event=print)
  monkeypatch.setitem(sys.modules, "openpilot.common.params", params)
  monkeypatch.setitem(sys.modules, "openpilot.common.swaglog", swaglog)
  rivian = types.ModuleType("openpilot.sunnypilot.selfdrive.pandad.rivian_long_flasher")  # needs msgq's native ipc
  rivian.flash_rivian_long = lambda serials: None
  monkeypatch.setitem(sys.modules, rivian.__name__, rivian)
  import openpilot.common.hardware as hw
  if not hasattr(hw, "HARDWARE"):
    monkeypatch.setattr(hw, "HARDWARE", types.SimpleNamespace(), raising=False)
  pytest.importorskip("usb1")
  pytest.importorskip("panda")
  import openpilot.selfdrive.pandad.pandad as p
  p = importlib.reload(p)
  monkeypatch.setattr(p, "panda_gate", gate)
  monkeypatch.setattr(p, "get_expected_signature", lambda: b"new")
  FakePanda.flashed = 0
  return p


def test_pandad_does_not_flash_c3xl_without_permission(pandad, monkeypatch, gate):
  monkeypatch.setattr(pandad, "Panda", FakePanda)
  with pytest.raises(gate.FlashNotAllowed):
    pandad.flash_panda("spi")
  assert FakePanda.flashed == 0


def test_pandad_runs_mrone_firmware_without_flashing(pandad, monkeypatch, gate):
  monkeypatch.setattr(gate, "mrone_signature", lambda: b"old")
  monkeypatch.setattr(pandad, "Panda", FakePanda)
  pandad.flash_panda("spi")  # returns: the real pandad starts with the current firmware
  assert FakePanda.flashed == 0
  assert gate.read_status()["state"] == "mrone_firmware"
  assert os.environ.pop("BOARDD_SKIP_FW_CHECK") == "1"  # native pandad would exit "firmware out of date"


def test_pandad_flashes_the_build_settings_asked_for_and_runs_it(pandad, monkeypatch, gate):
  class AskedPanda(FakePanda):
    fn = None

    def flash(self, fn=None):
      AskedPanda.fn = fn
      self.sig = Path(fn).read_bytes()[-128:]

  monkeypatch.setattr(gate, "mrone_signature", lambda: b"old")
  monkeypatch.setattr(pandad, "Panda", AskedPanda)
  gate.allow()  # a leftover permission: upstream's firmware must not go over the build Settings asked for
  gate.request_flash("brake")
  pandad.flash_panda("spi")
  assert AskedPanda.fn == str(gate.BRAKE_FIRMWARE)
  assert gate.read_status()["state"] == "mrone_brake_firmware"  # found again by the gate after the flash
  assert gate.flash_request() is None
  assert os.environ.pop("BOARDD_SKIP_FW_CHECK") == "1"


def test_pandad_fw_check_skip_only_for_mrone(pandad, monkeypatch, gate):
  monkeypatch.setenv("BOARDD_SKIP_FW_CHECK", "1")
  monkeypatch.setattr(pandad, "Panda", FakePanda)
  gate.allow()
  pandad.flash_panda("spi")
  assert "BOARDD_SKIP_FW_CHECK" not in os.environ


def test_pandad_flashes_when_allowed(pandad, monkeypatch, gate):
  monkeypatch.setattr(pandad, "Panda", FakePanda)
  gate.allow()
  pandad.flash_panda("spi")
  assert FakePanda.flashed == 1
  assert gate.read_status()["state"] == "ok"


def test_pandad_blocks_unknown_board(pandad, monkeypatch, gate):
  monkeypatch.setattr(pandad, "Panda", lambda s: FakePanda(s, hw=b"\x00"))
  gate.allow()
  with pytest.raises(gate.FlashNotAllowed):
    pandad.flash_panda("spi")  # upstream would skip the flash and run pandad with the old firmware
  assert FakePanda.flashed == 0


# ---------------------------------------------------------------- trial install

def test_trial_success_needs_ui_and_pandad_for_two_minutes():
  from openpilot.sunnypilot.c3xl.trial import step
  since, done = step({"ui", "pandad"}, 0.0, None)
  assert since == 0.0 and not done
  assert step({"ui", "pandad"}, 119.0, since) == (0.0, False)
  assert step({"ui"}, 120.0, since) == (None, False)  # pandad gone: start over
  assert step({"ui", "pandad"}, 300.0, 180.0)[1]


def test_tailscale_kept_on_new_branch():
  assert "tailscale" in _procs() and "c3xl_trial" in _procs()


def test_trial_requires_tailscale_when_it_was_connected(tmp_path, monkeypatch):
  import json as _json
  import openpilot.sunnypilot.c3xl.trial as trial
  monkeypatch.setattr(trial, "TRIAL", tmp_path)
  monkeypatch.setattr(trial, "TAILSCALE_STATUS", tmp_path / "ts.json")
  assert trial.tailscale_ok(1000.0)  # not required: not checked
  (tmp_path / "require_tailscale").touch()
  assert not trial.tailscale_ok(1000.0)  # no status yet
  (tmp_path / "ts.json").write_text(_json.dumps({"state": "connected", "time": 990.0}))
  assert trial.tailscale_ok(1000.0)
  assert not trial.tailscale_ok(1200.0)  # stale: tailscale_manager stopped writing
  (tmp_path / "ts.json").write_text(_json.dumps({"state": "needs_login", "time": 995.0}))
  assert not trial.tailscale_ok(1000.0)
  assert trial.step({"ui", "pandad"}, 500.0, 300.0, ts_ok=False) == (None, False)


# ---------------------------------------------------------------- Mr-One ports

class _Log:
  def __getattr__(self, name):
    return lambda *a, **k: None


class _HW:
  def __init__(self):
    self.calls = []

  def reset_internal_panda(self):
    self.calls.append("reset")

  def recover_internal_panda(self):
    self.calls.append("recover")


@pytest.fixture
def prov(tmp_path, monkeypatch):
  monkeypatch.setenv("PANDA_COLD_BOOT_FN", str(tmp_path / "cold"))
  import openpilot.sunnypilot.c3xl.panda_provision as pp
  pp = importlib.reload(pp)
  monkeypatch.setattr(pp, "wait_for_panda", lambda Panda, timeout: Panda.found(timeout))
  monkeypatch.setattr(pp, "FIRST_ANSWER_TIMEOUT", 0.0)
  return pp


class _P:
  def __init__(self, answers):
    self.answers = list(answers)

  def found(self, timeout):
    return self.answers.pop(0) if self.answers else []


def test_provision_panda_present(prov):
  hw = _HW()
  assert prov.find_panda(hw, _P([["spi"]]), None, "", _Log(), False, lambda: None) == ["spi"]
  assert hw.calls == ["reset"]


def test_provision_never_flashes_bootstub_without_permission(prov):
  hw = _HW()
  assert prov.find_panda(hw, _P([[], []]), None, "", _Log(), False, lambda: None) == []
  assert "recover" not in hw.calls  # no ROM bootloader, no bootstub write
  assert not prov.cold_boot_required()


class _DFU:
  def __init__(self, calls):
    self.calls = calls

  def spi_list(self):
    return ["dfu"]

  def __call__(self, serial):
    return self

  def __enter__(self):
    return self

  def __exit__(self, *args):
    pass

  def get_mcu_type(self):
    return types.SimpleNamespace(config=types.SimpleNamespace(bootstub_fn="stub.bin"))

  def program_bootstub(self, code):
    self.calls.append("program")

  def reset(self):
    self.calls.append("jump")


def test_provision_blank_board_jumps_into_the_bootstub_without_a_power_cycle(prov, tmp_path):
  # Mr-One a54fd43, 9767bfe: no 60 s wait and no power cycle; the bootstub answers after the jump and the app can be flashed
  (tmp_path / "stub.bin").write_bytes(b"x")
  hw, forever = _HW(), []
  assert prov.find_panda(hw, _P([[], ["spi"], ["spi"]]), _DFU(hw.calls), str(tmp_path), _Log(), True, lambda: forever.append(1)) == ["spi"]
  assert hw.calls == ["reset", "recover", "program", "jump"] and not forever
  assert not prov.cold_boot_required()


@pytest.mark.parametrize("answers_after", (10.3, 16.0, 29.0))
def test_provision_a_slow_but_healthy_panda_keeps_its_bootstub(prov, answers_after):
  # flashing is allowed on this device, so the step after the wait would write a bootstub
  hw = _HW()
  slow = types.SimpleNamespace(found=lambda timeout: ["spi"] if timeout >= answers_after else [], spi_list=list)
  assert prov.find_panda(hw, slow, _DFU(hw.calls), "", _Log(), True, lambda: None) == ["spi"]
  assert hw.calls == ["reset"]


def test_provision_asks_for_a_power_cycle_only_when_the_jump_fails(prov, tmp_path):
  (tmp_path / "stub.bin").write_bytes(b"x")
  hw, forever = _HW(), []
  assert prov.find_panda(hw, _P([[], []]), _DFU(hw.calls), str(tmp_path), _Log(), True, lambda: forever.append(1)) == []
  assert forever and prov.cold_boot_required()


def test_provision_first_attempt_waits_for_a_panda_that_is_still_starting(prov):
  now, answers = [0.0], [[], [], ["spi"]]
  panda = types.SimpleNamespace(spi_list=lambda: answers.pop(0))
  assert prov.wait_for_running_panda(panda, 6.0, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0]) == ["spi"]
  never = types.SimpleNamespace(spi_list=lambda: [])
  assert prov.wait_for_running_panda(never, 6.0, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0]) == []
  assert 6.0 < now[0] < 7.0


def test_beep_patterns(monkeypatch, tmp_path):
  import openpilot.sunnypilot.c3xl.beep as beep
  monkeypatch.setattr(beep, "DISABLED_FILE", tmp_path / "BeepDisabled")
  writes = []
  b = beep.Beeper(write=lambda path, v: writes.append((path, v)), sleep=lambda s: None)
  A = beep.AudibleAlert
  assert b.pattern_for(A.engage)[0] == 1 and b.pattern_for(A.disengage)[0] == 2 and b.pattern_for(A.prompt)[0] == 3
  assert b.pattern_for(A.none) is None
  b.pattern(*b.pattern_for(A.disengage))
  assert [v for _, v in writes] == ["1", "0", "1", "0", "0"]  # ... and always off at the end
  (tmp_path / "BeepDisabled").touch()
  writes.clear()
  b.pattern(1, 0, 0)
  assert "1" not in [v for _, v in writes]  # switched off: never turned on


def test_overlapping_beeps_never_leave_the_buzzer_on(monkeypatch, tmp_path):
  # the stuck beeper: two patterns at once used to interleave their slow writes and could end with the pin on
  import random
  import threading
  import time
  import openpilot.sunnypilot.c3xl.beep as beep
  monkeypatch.setattr(beep, "DISABLED_FILE", tmp_path / "BeepDisabled")
  state, order = {"pin": "0"}, []

  def slow_write(path, v):
    time.sleep(random.uniform(0, 0.003))  # a sudo tee takes a while
    state["pin"] = v
    order.append(v)
  b = beep.Beeper(write=slow_write, sleep=lambda s: time.sleep(s))
  threads = [threading.Thread(target=b.pattern, args=(3, 0.002, 0.001)) for _ in range(4)]
  threads.append(threading.Thread(target=b.tune, args=(beep.SPEED_CAMERA_TUNE[:2],)))
  for t in threads:
    t.start()
  for t in threads:
    t.join()
  assert state["pin"] == "0"
  ons = "".join(order).replace("00", "0")
  assert "11" not in ons  # never two "on" writes in a row: one pattern at a time


def test_a_lost_off_write_is_repaired_by_the_loop(tmp_path, monkeypatch):
  import openpilot.sunnypilot.c3xl.beep as beep
  monkeypatch.setattr(beep, "DISABLED_FILE", tmp_path / "BeepDisabled")
  writes = []
  b = beep.Beeper(write=lambda p, v: writes.append(v), sleep=lambda s: None)
  b.set(True)  # left on (the off write was lost)
  b.idle_check()
  assert writes[-1] == "0"
  writes.clear()
  b.idle_check()
  assert writes == []  # nothing to do while off


def test_power_never_shuts_down_on_c3xl(monkeypatch):
  src = (BASEDIR / "openpilot/system/hardware/power_monitoring.py").read_text()
  body = src.split("def should_shutdown", 1)[1]
  assert body.index('os.environ.get("C3XL") == "1"') < body.index("low_voltage_shutdown")


def test_process_restart_only_on_c3xl(monkeypatch):
  pytest.importorskip("setproctitle")
  params = types.ModuleType("openpilot.common.params")
  params.Params = object
  monkeypatch.setitem(sys.modules, "openpilot.common.params", params)
  try:
    import openpilot.system.manager.process as proc
  except Exception as e:  # native deps missing off-device
    pytest.skip(f"process.py not importable here: {e}")

  class Dead:
    exitcode = 1

    def is_alive(self):
      return False

    def join(self):
      pass

  class P(proc.ManagerProcess):
    name = "x"

    def start(self):
      pass

  p = P()
  p.proc = Dead()
  monkeypatch.delenv("C3XL", raising=False)
  assert not p.prepare_start()
  monkeypatch.setenv("C3XL", "1")
  assert p.prepare_start() and p.proc is None


def test_camera_view_and_beep_settings(tmp_path, monkeypatch):
  import openpilot.sunnypilot.c3xl.settings as st
  monkeypatch.setattr(st, "EXTRA", tmp_path)
  assert st.road_camera_view_mode() == st.ROAD_CAMERA_VIEW_AUTO
  st.set_road_camera_view_mode(2)
  assert st.road_camera_view_mode() == 2
  st.set_road_camera_view_mode(9)  # ignored
  assert st.road_camera_view_mode() == 2
  st.set_road_camera_view_mode(st.ROAD_CAMERA_VIEW_OFF)  # no camera picture
  assert st.road_camera_view_mode() == 3
  st.set_road_camera_view_mode(2)
  assert st.beep_enabled()
  st.set_beep_enabled(False)
  assert not st.beep_enabled()
  st.set_beep_enabled(True)
  assert st.beep_enabled()
  W, N = "wide", "narrow"
  t = lambda mode, v, op=True, avail=(W, N), cur=N: st.camera_stream_target(mode, cur, v, op, list(avail), W, N, 5.0, 10.0)
  assert t(1, 30) == W and t(2, 1) == N
  assert t(0, 1) == W and t(0, 30) == N and t(0, 7, cur=W) == W  # auto: upstream's switch with hysteresis
  assert t(0, 1, op=False) == N and t(1, 30, avail=(N,)) == N


def test_dashcam_server_paths_whitelisted():
  src = (BASEDIR / "dashcam.py").read_text()
  assert 'def _safe_route(name):' in src and '".." not in name' in src
  assert 'if fname not in ("qcamera.ts", "fcamera.hevc", "ecamera.hevc"):' in src


def test_settings_hides_and_toggles_merge():
  toggles = (BASEDIR / "openpilot/selfdrive/ui/layouts/settings/toggles.py").read_text()
  assert 'for hidden in ("AlwaysOnDM", "RecordFront", "RecordAudio"):' in toggles
  dev = (BASEDIR / "openpilot/selfdrive/ui/layouts/settings/developer.py").read_text()
  assert "for item in (self._joystick_toggle, self._long_maneuver_toggle, self._lat_maneuver_toggle):" in dev
  cruise = (BASEDIR / "openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise.py").read_text()
  assert "self.icbm_toggle.set_visible(False)" in cruise and "merged = list(self._toggles_layout._toggles.values())" in cruise
  settings = (BASEDIR / "openpilot/selfdrive/ui/sunnypilot/layouts/settings/settings.py").read_text()
  assert "**({} if C3XL else {" in settings
  assert "PanelType.OSM: PanelInfo(" in settings  # OSM menu stays (user's choice)
  base = (BASEDIR / "openpilot/selfdrive/ui/layouts/settings/settings.py").read_text()
  assert "if panel_type not in self._panels:" in base
  # upstream re-shows the debug modes every time the panel opens (_update_toggles): the hide must come after that
  body = dev.split("def _update_toggles", 1)[1].split("\n  def ", 1)[0]
  assert body.index('environ.get("C3XL")') > body.index("item.set_visible(not self._is_release)")
  device = (BASEDIR / "openpilot/selfdrive/ui/sunnypilot/layouts/settings/device.py").read_text()
  assert "self._quiet_mode_and_dcam.action_item.right_button.set_visible(False)" in device
  assert "self._reg_and_training.set_visible(False)" in device
  # the PC upload uses Onroad Uploads as its "also while driving" switch: shown on C3XL, plus a status row
  assert "self._onroad_uploads_and_reset_settings.action_item.left_button.set_visible(False)" not in device
  assert "Drive upload to PC" in device and "status_text" in device
  sidebar = (BASEDIR / "openpilot/selfdrive/ui/layouts/sidebar.py").read_text()
  assert 'tr_noop("PC")' in sidebar and "if self._c3xl:\n      self._update_upload_status()" in sidebar
  fh = settings.split("# snjvirtual C3XL: no comma uploads, so no Firehose", 1)[1].split("}),", 1)[0]
  assert "PanelType.FIREHOSE" in fh  # the Firehose panel exists only off C3XL
  home = (BASEDIR / "openpilot/selfdrive/ui/layouts/home.py").read_text()
  assert "elif not C3XL:\n      self._prime_widget.render" in home and "if not C3XL:" in home


def test_install_and_revert_never_delete_tokens():
  """The Mapbox token (/data/params_extra/MapboxToken), the Tailscale key (/data/params_extra/TailscaleAuthKey) and
  login (/data/tailscale) live outside /data/openpilot; nothing the trial does may delete or move them."""
  import re
  script = (BASEDIR / "tools/c3xl_trial.sh").read_text()
  allowed = {'"$NEW"', "/data/openpilot.failed", "$C3XL/trial", '"$C3XL/trial"'}
  targets = re.findall(r"\brm -rf? +([^\s;&|]+)", script)
  assert targets and set(targets) <= allowed | {'"$C3XL/trial/ok"', '"$C3XL/allow_panda_flash"'}, targets
  for line in script.splitlines():
    if re.search(r"\b(rm|mv|unlink)\b", line):
      assert "params_extra" not in line and "/data/tailscale" not in line and "/data/params" not in line, line
  for name in ("panda_gate.py", "panda_provision.py", "trial.py", "settings.py", "beep.py", "pydeps.py", "dm_stub.py"):
    src = (BASEDIR / "openpilot/sunnypilot/c3xl" / name).read_text()
    assert "MapboxToken" not in src and "TailscaleAuthKey" not in src and "/data/tailscale" not in src, name


def test_no_sunnylink_question_on_c3xl():
  src = (BASEDIR / "openpilot/selfdrive/ui/sunnypilot/layouts/onboarding.py").read_text()
  i = src.index('if not self.consent_done and os.environ.get("C3XL") == "1":')
  assert 'ui_state.params.put("CompletedSunnylinkConsentVersion", sunnylink_consent_declined)' in src[i:i + 300]


def test_navigation_is_ours_on_c3xl():
  """Upstream's navd/mapsd need comma's servers; on C3XL our Mapbox-only navigation runs instead, never both."""
  cfg = (BASEDIR / "openpilot/system/manager/process_config.py").read_text()
  assert 'PythonProcess("navd", "openpilot.selfdrive.navigation.navd", navigation, enabled=not C3XL)' in cfg
  assert 'PythonProcess("mapsd", "openpilot.selfdrive.navigation.mapsd", navigation, enabled=not C3XL)' in cfg
  assert 'PythonProcess("navd_c3xl", "openpilot.sunnypilot.navd.navd", c3xl_late(20, navigation_offroad_too), enabled=C3XL)' in cfg
  assert 'PythonProcess("nav_local", "openpilot.sunnypilot.navd.local_server", after_boot(30, navigation_offroad_too), enabled=C3XL)' in cfg
  # the map picture only for the old panel (New UI off), the tiles only for the full-screen map
  assert 'PythonProcess("mapbox_map", "openpilot.sunnypilot.navd.mapbox_map", c3xl_late(30, nav_map_picture), enabled=C3XL)' in cfg
  assert 'PythonProcess("maptiled", "openpilot.sunnypilot.navd.maptiled", c3xl_late(30, nav_full_screen_map), enabled=C3XL)' in cfg
  dev = (BASEDIR / "openpilot/selfdrive/ui/layouts/settings/developer.py").read_text()
  assert "self._navigation_toggle.set_visible(C3XL)" in dev
  # the Mapbox token is only ever removed by the destination page's Remove button
  import re
  callers = [p for p in (BASEDIR / "openpilot").rglob("*.py") if "/tests/" not in str(p)
             and re.search(r"\bremove_mapbox_token\(", p.read_text(errors="ignore"))]
  assert sorted(p.name for p in callers) == ["local_server.py", "mapbox.py"], callers


def test_beeper_plays_the_speed_camera_tune_once_per_count():
  from openpilot.sunnypilot.c3xl import beep
  calls = []
  b = beep.Beeper(write=lambda path, v: calls.append(v), sleep=lambda s: None)
  b.tune = lambda steps: calls.append(("tune", steps))
  import threading
  started = []
  real_thread = threading.Thread
  threading.Thread = lambda target, args=(), daemon=None: type("T", (), {"start": lambda self: started.append(target(*args))})()
  try:
    b.update_speed_camera(3)  # first message: only remembered
    b.update_speed_camera(3)  # same count: nothing
    b.update_speed_camera(4)  # raised: the tune
  finally:
    threading.Thread = real_thread
  assert calls == [("tune", beep.SPEED_CAMERA_TUNE)]


def test_assistnow_is_only_tried_with_a_token_on_c3xl():
  pigeond = (BASEDIR / "openpilot/system/ubloxd/pigeond.py").read_text()
  assert 'bool(Params().get("AssistNowToken"))' in pigeond
  thread = pigeond.split("def download_assistnow", 1)[1].split("threading.Thread", 1)[0]
  assert thread.index("assistnow_configured()") < thread.index("get_assistnow_messages()")  # checked before any download


def test_aeb_passthrough_only_with_the_bundled_firmware(gate, monkeypatch):
  monkeypatch.setattr(gate, "brake_signature", lambda: bytes.fromhex("ab" * 128))
  assert not gate.aeb_passthrough_firmware()  # nothing found yet
  gate.write_status("mrone_brake_firmware", signature="ab" * 8)
  assert gate.aeb_passthrough_firmware()
  gate.write_status("mrone_brake_firmware", signature=gate.PREVIOUS_BRAKE_SIGNATURES[1].hex()[:16])
  assert not gate.aeb_passthrough_firmware()  # an earlier brake build still blocks the camera's 0x160: openpilot keeps sending
  gate.write_status("mrone_firmware", signature="ab" * 8)
  assert not gate.aeb_passthrough_firmware()


def test_aeb_passthrough_with_a_panda_still_on_the_build_before(gate):
  # a6f82682 forwards the camera's 0x160 too: after an update without a new flash, openpilot must still not send its own
  assert gate.PREVIOUS_BRAKE_SIGNATURES[-1].hex().startswith("905bb7f64177da21")
  gate.check_flash(b"\x09", "DEV-a6f82682-DEBUG", gate.PREVIOUS_BRAKE_SIGNATURES[-1], b"up")
  assert gate.aeb_passthrough_firmware()


class _PUp(_P):
  def __init__(self, answers, up):
    super().__init__(answers)
    self.up = up

  def spi_list(self):
    return self.up


def test_provision_first_attempt_uses_a_running_panda_without_a_reset(prov):
  # boot: the panda already answers; the reset would cost ~10 s (it takes 10.3 s to enumerate again)
  hw = _HW()
  assert prov.find_panda(hw, _PUp([], ["spi"]), None, "", _Log(), False, lambda: None, first_attempt=True) == ["spi"]
  assert hw.calls == []


def test_provision_first_attempt_without_a_panda_does_the_full_flow(prov):
  hw = _HW()
  assert prov.find_panda(hw, _PUp([["spi"]], []), None, "", _Log(), False, lambda: None, first_attempt=True) == ["spi"]
  assert hw.calls == ["reset"]


def test_provision_retries_always_reset(prov):
  hw = _HW()
  assert prov.find_panda(hw, _PUp([["spi"]], ["spi"]), None, "", _Log(), False, lambda: None) == ["spi"]
  assert hw.calls == ["reset"]


def test_pandad_passes_first_attempt_and_skips_the_health_check_on_c3xl():
  src = (BASEDIR / "openpilot/selfdrive/pandad/pandad.py").read_text()
  assert "first_attempt=(count == 1)" in src
  assert "([] if panda_gate.IS_C3XL else Panda.list())" in src
