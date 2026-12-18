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
  flag = tmp_path / "REBUILD"
  flag.write_text("yes\n")
  monkeypatch.setattr(nr, "head_sha", lambda: "head1")
  monkeypatch.setattr(nr, "sources_key", lambda: "src1")
  for name, value in {"REBUILD_FLAG": flag, "SERVICES_PY": services, "LOGGERD": loggerd, "EXTRA": extra, "STATUS_FILE": extra / "s.json",
                      "BACKUP": extra / "loggerd.backup", "BUILD_DIR": build, "BUILT": extra / "loggerd.built"}.items():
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


def test_no_flag_means_no_build_only_a_report(env):
  nr.REBUILD_FLAG.write_text("no\n# yes later\n")
  assert nr.needs_rebuild() == (False, ["speedCameraSP"])
  nr.REBUILD_FLAG.unlink()
  assert not nr.rebuild_requested() and nr.needs_rebuild() == (False, ["speedCameraSP"])
  nr.REBUILD_FLAG.write_text("YES")
  assert nr.rebuild_requested()


def test_main_without_flag_never_builds(env, monkeypatch):
  nr.REBUILD_FLAG.write_text("no\n")
  monkeypatch.setattr(nr.sys, "argv", ["x", "--once"])
  monkeypatch.setattr(nr, "rebuild", lambda *a, **k: pytest.fail("built without the flag"))
  monkeypatch.setattr(nr, "tools_missing", lambda: pytest.fail("looked for a compiler without the flag"))
  import openpilot.common.swaglog  # noqa: F401  (main imports it)
  nr.main()
  assert status()["state"] == "prebuilt" and status()["missing_services"] == ["speedCameraSP"]


def test_flag_builds_once_per_update(env):
  loggerd, build = env
  assert nr.needs_rebuild() == (True, ["speedCameraSP"])
  assert nr.rebuild(run=FakeScons(build, NEW, 0), export=export(build))
  assert status()["built_head"] == "head1"
  assert nr.needs_rebuild()[0] is False  # same update: not again at the next start
  nr.head_sha = lambda: "head2"  # an update brings the shipped binary back: build again
  assert nr.needs_rebuild()[0] is True


def test_an_update_with_the_same_logger_sources_reuses_the_last_build(env):
  loggerd, build = env
  assert nr.rebuild(run=FakeScons(build, NEW, 0), export=export(build))
  loggerd.write_bytes(OLD)  # an update: git brings the shipped logger back
  nr.head_sha = lambda: "head2"
  assert nr.needs_rebuild()[0] is True
  assert nr.rebuild(run=lambda *a, **k: pytest.fail("no build"), export=lambda: pytest.fail("no export"))
  assert loggerd.read_bytes() == NEW and status()["reused"] and status()["built_head"] == "head2"
  nr.sources_key = lambda: "src2"  # the logger's sources changed: a real build
  loggerd.write_bytes(OLD)
  nr.head_sha = lambda: "head3"
  assert nr.rebuild(run=FakeScons(build, NEW, 0), export=export(build)) and not status().get("reused")


def test_flag_rebuilds_even_when_nothing_is_missing(env):
  loggerd, _ = env
  loggerd.write_bytes(NEW)
  assert nr.needs_rebuild() == (True, [])  # the release asked for it explicitly


def test_shipped_flag_is_off():
  from pathlib import Path
  real = Path(nr.__file__).resolve().parents[2] / "tools/c3xl_build/REBUILD"
  assert real.read_text().split()[0] == "no"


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


def test_shipped_logger_knows_every_service():
  """A release that changes services.py must ship a rebuilt loggerd (tools/build_native_on_device.sh, then commit it)."""
  assert nr.missing_services(nr.BASEDIR / "openpilot/system/loggerd/loggerd", nr.BASEDIR / "openpilot/cereal/services.py") == []


def test_no_compile_at_boot_without_an_update_or_changed_sources(env):
  # the owner: once built, never compiled again unless the installed version needs it
  loggerd, build = env
  assert nr.rebuild(run=FakeScons(build, NEW, 0), export=export(build))  # the one build
  assert nr.needs_rebuild()[0] is False  # every later boot of the same version: nothing at all
  loggerd.write_bytes(OLD)  # an update brings the shipped binary back...
  nr.head_sha = lambda: "head9"
  assert nr.rebuild(run=lambda *a, **k: pytest.fail("compiled"), export=lambda: pytest.fail("exported"))  # ...same sources: a copy
