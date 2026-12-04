"""snjvirtual/sunnypilot: on-device logger rebuild (native_rebuild): detection, install, failure, interruption, undo."""
import json

import pytest

from openpilot.sunnypilot import native_rebuild as nr

SERVICES = '''_services = {
  "carState": (True, 100., 10),
  "can": (True, 100., 2053),
  "liveMapDataSP": (True, 1., 1),
  "speedCameraSP": (True, 4., 4),
}
'''
OLD = b"\x7fELF...sendcan\x00...carState...liveMapDataSP\x00..."  # "can" only in "sendcan", 8-byte "carState"
NEW = b"\x7fELF new sendcan\x00carState liveMapDataSP\x00speedCameraSP\x00"


@pytest.fixture
def env(monkeypatch, tmp_path):
  services = tmp_path / "services.py"
  services.write_text(SERVICES)
  loggerd = tmp_path / "install" / "loggerd"
  loggerd.parent.mkdir()
  loggerd.write_bytes(OLD)
  extra = tmp_path / "extra"
  build = tmp_path / "build"
  for name, value in {"SERVICES_PY": services, "LOGGERD": loggerd, "EXTRA": extra, "STATUS_FILE": extra / "s.json",
                      "BACKUP": extra / "loggerd.backup", "BUILD_DIR": build}.items():
    monkeypatch.setattr(nr, name, value)
  return loggerd, build


def export(build):
  def _export():
    (build / "openpilot/system/loggerd").mkdir(parents=True, exist_ok=True)
  return _export


class FakeScons:
  def __init__(self, build, writes, code):
    self.built, self.writes, self.code = build / nr.TARGETS[1], writes, code

  def __call__(self, cmd, cwd=None, **kwargs):
    assert "SCons" in cmd and cwd == self.built.parents[3]  # builds in BUILD_DIR, never in the install
    if self.writes is not None:
      self.built.write_bytes(self.writes)
    self.returncode = self.code
    return self

  def communicate(self, timeout=None):
    return ("build log", None)

  def kill(self):
    pass


def status():
  return json.loads(nr.STATUS_FILE.read_text())


def test_detection_handles_merged_and_8_byte_names(env):
  assert nr.missing_services() == ["speedCameraSP"]
  assert nr.needs_rebuild() == (True, ["speedCameraSP"])


def test_successful_rebuild_installs_and_backs_up(env):
  loggerd, build = env
  assert nr.rebuild(run=FakeScons(build, NEW, 0), export=export(build))
  assert loggerd.read_bytes() == NEW and nr.BACKUP.read_bytes() == OLD
  assert loggerd.stat().st_mode & 0o111
  assert status()["state"] == "rebuilt"
  assert nr.needs_rebuild() == (False, [])
  assert not list(loggerd.parent.glob(".loggerd.*"))  # no temp file left next to it


def test_failed_build_leaves_the_install_alone_and_waits_a_day(env):
  loggerd, build = env
  assert not nr.rebuild(run=FakeScons(build, b"garbage half-written", 1), export=export(build))
  assert loggerd.read_bytes() == OLD and not nr.BACKUP.exists()
  assert status()["state"] == "failed" and "speedCameraSP" in status()["still_missing"]
  assert nr.needs_rebuild() == (False, ["speedCameraSP"])  # not again at every start


def test_build_that_succeeds_but_misses_a_service_is_rejected(env):
  loggerd, build = env
  assert not nr.rebuild(run=FakeScons(build, b"new binary without the new service", 0), export=export(build))
  assert loggerd.read_bytes() == OLD


def test_no_binary_produced_is_rejected(env):
  loggerd, build = env
  assert not nr.rebuild(run=FakeScons(build, None, 0), export=export(build))
  assert loggerd.read_bytes() == OLD


def test_export_failure_is_reported(env):
  loggerd, build = env

  def broken():
    raise OSError("no git")
  assert not nr.rebuild(run=FakeScons(build, NEW, 0), export=broken)
  assert loggerd.read_bytes() == OLD and status()["state"] == "failed"


def test_restore_puts_the_previous_logger_back(env):
  loggerd, build = env
  assert not nr.restore_backup()  # nothing to restore yet
  nr.rebuild(run=FakeScons(build, NEW, 0), export=export(build))
  assert nr.restore_backup()
  assert loggerd.read_bytes() == OLD and status()["state"] == "restored"


def test_changed_services_retry_at_once(env):
  _, build = env
  nr.rebuild(run=FakeScons(build, b"bad", 1), export=export(build))
  nr.SERVICES_PY.write_text(SERVICES.replace("}\n", '  "mapboxSpeedLimitSP": (True, 1., 1),\n}\n'))
  assert nr.needs_rebuild()[0]


def test_build_sources_cover_what_loggerd_includes():
  # the folders the cut-down SConstruct compiles from; checked against a real build when the file was written
  assert set(nr.SOURCES) >= {"openpilot/common", "openpilot/cereal", "openpilot/system/loggerd",
                             "openpilot/sunnypilot/common", "msgq_repo", nr.SCONSTRUCT}
  assert (nr.BASEDIR / nr.SCONSTRUCT).exists()
