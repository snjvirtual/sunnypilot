"""snjvirtual C3XL: the manager's quicker start: device id, unchanged params, boot time log."""
import subprocess
import sys
from pathlib import Path

import pytest

from openpilot.common.hardware.hw import Paths
from openpilot.sunnypilot.c3xl import boot_times, registration

ROOT = Path(__file__).resolve().parents[4]


class Params:
  def __init__(self, **values):
    self.values, self.writes = values, []

  def get(self, key):
    return self.values.get(key)

  def put(self, key, value, block=False):
    self.values[key] = value
    self.writes.append(key)


@pytest.fixture
def persist(monkeypatch, tmp_path):
  monkeypatch.setattr(Paths, "persist_root", staticmethod(lambda: str(tmp_path)))
  (tmp_path / "comma").mkdir()
  return tmp_path / "comma"


def add_keys(persist, name="id_rsa"):
  (persist / name).write_text("test")
  (persist / f"{name}.pub").write_text("test")


@pytest.mark.parametrize("name", registration.KEYS)
def test_a_known_id_is_kept_and_not_written_again(persist, name):
  add_keys(persist, name)
  params = Params(DongleId="0123456789abcdef")
  assert registration.c3xl_dongle_id(params) == "0123456789abcdef"
  assert params.writes == []


def test_the_id_comes_back_from_persist(persist):
  add_keys(persist)
  (persist / "dongle_id").write_text("0123456789abcdef\n")
  params = Params()
  assert registration.c3xl_dongle_id(params) == "0123456789abcdef"
  assert params.writes == ["DongleId"]


def test_no_id_or_no_keys_is_unregistered(persist):
  assert registration.c3xl_dongle_id(Params(DongleId="0123456789abcdef")) == registration.UNREGISTERED_DONGLE_ID  # as upstream
  add_keys(persist)
  assert registration.c3xl_dongle_id(Params()) == registration.UNREGISTERED_DONGLE_ID


def test_unregistered_is_the_name_the_rest_uses():
  registration_src = (ROOT / "openpilot/system/athena/registration.py").read_text()
  assert f'UNREGISTERED_DONGLE_ID = "{registration.UNREGISTERED_DONGLE_ID}"' in registration_src


def test_the_manager_does_not_load_the_account_code():
  account_code = ("jwt", "cryptography", "requests", "openpilot.system.athena.registration", "openpilot.sunnypilot.sunnylink.utils",
                  "openpilot.sunnypilot.mapd.mapd_manager")
  code = f"""
import sys
import openpilot.sunnypilot.c3xl.registration
import openpilot.system.manager.process_config
print([m for m in sys.modules if m in {account_code}])
"""
  out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True).stdout
  assert out.strip() == "[]"


def test_only_changed_params_are_written():
  from openpilot.system.manager.manager import put_changed
  params = Params(GitBranch="a", IsTestedBranch=False)
  put_changed(params, "GitBranch", "a")
  put_changed(params, "IsTestedBranch", False)
  assert params.writes == []
  put_changed(params, "GitBranch", "b")
  put_changed(params, "IsReleaseBranch", False)  # not set yet
  assert params.writes == ["GitBranch", "IsReleaseBranch"]


def test_boot_steps_are_logged_once(monkeypatch, tmp_path):
  log = tmp_path / "boot_times.log"
  monkeypatch.setattr(boot_times, "LOG", log)
  monkeypatch.setattr(boot_times, "_marked", set())
  monkeypatch.delenv("C3XL", raising=False)
  boot_times.mark("ui")
  assert not log.exists()  # other devices: nothing
  monkeypatch.setenv("C3XL", "1")
  real = Path.read_text
  monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: "20.6.3\n" if str(self) == "/VERSION" else real(self, *a, **k))
  boot_times.mark("ui")
  boot_times.mark("ui")
  (line,) = log.read_text().splitlines()
  boot_id, version, step, uptime = line.split()
  assert len(boot_id) == 8 and (version, step) == ("20.6.3", "ui") and float(uptime) > 0


def test_a_boot_log_that_cannot_be_written_stops_nothing(monkeypatch, tmp_path):
  monkeypatch.setenv("C3XL", "1")
  monkeypatch.setattr(boot_times, "LOG", tmp_path / "missing" / "boot_times.log")
  monkeypatch.setattr(boot_times, "_marked", set())
  boot_times.mark("panda")
