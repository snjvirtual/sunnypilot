"""snjvirtual/sunnypilot: on-device logger rebuild (native_rebuild): detection, success, failure, interrupted builds."""
import json

import pytest

from openpilot.sunnypilot import native_rebuild as nr

SERVICES = '''_services = {
  "carState": (True, 100., 10),
  "can": (True, 100., 2053),
  "liveMapDataSP": (True, 1., 1),
  "trafficLightSP": (True, 4., 4),
}
'''


@pytest.fixture
def env(monkeypatch, tmp_path):
  services = tmp_path / "services.py"
  services.write_text(SERVICES)
  loggerd = tmp_path / "loggerd"
  # an old binary: "can" only inside "sendcan", "carState" as a raw 8-byte constant, no trafficLightSP
  loggerd.write_bytes(b"\x7fELF...sendcan\x00...carState...liveMapDataSP\x00...")
  extra = tmp_path / "extra"
  extra.mkdir()
  for name, value in {"SERVICES_PY": services, "LOGGERD": loggerd, "EXTRA": extra, "STATUS_FILE": extra / "s.json",
                      "LOCK_FILE": extra / "building", "BACKUP": extra / "loggerd.backup"}.items():
    monkeypatch.setattr(nr, name, value)
  return loggerd, extra


class FakeScons:
  def __init__(self, loggerd, writes, code):
    self.loggerd, self.writes, self.code = loggerd, writes, code

  def __call__(self, cmd, **kwargs):
    assert "scons" in cmd and nr.building()  # the lock is held while scons runs
    if self.writes is not None:
      self.loggerd.write_bytes(self.writes)
    self.returncode = self.code
    return self

  def communicate(self, timeout=None):
    return ("build log", None)

  def kill(self):
    pass


def test_detection_handles_merged_and_8_byte_names(env):
  assert nr.missing_services() == ["trafficLightSP"]
  assert nr.needs_rebuild() == (True, ["trafficLightSP"])


def test_successful_rebuild(env):
  loggerd, _ = env
  new = b"\x7fELF new sendcan\x00carState liveMapDataSP\x00trafficLightSP\x00"
  assert nr.rebuild(run=FakeScons(loggerd, new, 0))
  assert loggerd.read_bytes() == new and not nr.building()
  assert json.loads(nr.STATUS_FILE.read_text())["state"] == "rebuilt"
  assert nr.needs_rebuild() == (False, [])


def test_failed_build_restores_the_old_binary_and_waits_a_day(env):
  loggerd, _ = env
  old = loggerd.read_bytes()
  assert not nr.rebuild(run=FakeScons(loggerd, b"garbage half-written", 1))
  assert loggerd.read_bytes() == old and not nr.building()
  status = json.loads(nr.STATUS_FILE.read_text())
  assert status["state"] == "failed" and "trafficLightSP" in status["still_missing"]
  assert nr.needs_rebuild() == (False, ["trafficLightSP"])  # not again at every start


def test_build_that_succeeds_but_misses_a_service_is_rejected(env):
  loggerd, _ = env
  old = loggerd.read_bytes()
  assert not nr.rebuild(run=FakeScons(loggerd, b"new binary without the new service", 0))
  assert loggerd.read_bytes() == old


def test_killed_build_is_undone(env):
  loggerd, _ = env
  old = loggerd.read_bytes()
  nr.BACKUP.write_bytes(old)
  nr.LOCK_FILE.write_text("1234")
  loggerd.write_bytes(b"half")  # killed mid-link
  assert nr.building()
  nr.restore_backup()
  assert loggerd.read_bytes() == old and not nr.building()
