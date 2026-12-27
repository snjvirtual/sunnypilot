"""snjvirtual C3XL: the trial install (tools/c3xl_trial.sh) and its way back (launch_chffrplus.sh) never switch or reboot during a drive,
and going back stays back. Run with a pretend device: its folders in a temporary directory, and stand-ins for sudo, reboot, tmux, sleep and git."""
import os
import re
import subprocess
from pathlib import Path

import pytest

BASEDIR = Path(__file__).resolve().parents[4]
AGNOS = "20.2-c3xl"


class Device:
  def __init__(self, tmp: Path):
    self.tmp, self.data = tmp, tmp / "data"
    (tmp / "bin").mkdir()
    (self.data / "params/d").mkdir(parents=True)
    (tmp / "VERSION").write_text(AGNOS)
    for name, body in {"sudo": 'exec "$@"', "reboot": 'echo reboot >> "$FAKE/reboots"', "tmux": "true", "sleep": "true"}.items():
      self.program(name, body)
    self.program("git", 'if [ "$1" = clone ]; then cp -r "$FAKE/branch" "${@: -1}"; mkdir -p "${@: -1}/.git"; else echo abc1234; fi')
    for root, which in ((self.data / "openpilot", "previous"), (tmp / "branch", "new")):
      (root / "openpilot/common/hardware/comma").mkdir(parents=True)
      (root / "openpilot/common/hardware/comma/agnos.json").write_text(AGNOS)
      (root / "openpilot/sunnypilot/c3xl").mkdir(parents=True)
      (root / "openpilot/sunnypilot/c3xl/pydeps.py").write_text("print('0 runtime package(s) differ')")
      (root / "launch_env.sh").write_text(f'export AGNOS_VERSION="{AGNOS}"\n')
      (root / "which").write_text(which)

  def program(self, name, body):
    path = self.tmp / "bin" / name
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)

  def script(self, src: str) -> str:
    text = re.sub(r"(?<![\w.$}])/data(?=[/\s\"'])", str(self.data), (BASEDIR / src).read_text())
    return text.replace("/VERSION", f"{self.tmp}/VERSION").replace("/usr/local/venv/bin/python3", "/nonexistent")

  def run(self, script: str, *args):
    path = self.tmp / "script.sh"
    path.write_text(script)
    return subprocess.run(["bash", str(path), *args], capture_output=True, text=True, timeout=30,
                          env={**os.environ, "PATH": f"{self.tmp}/bin:{os.environ['PATH']}", "FAKE": str(self.tmp)})

  def trial(self, command):
    return self.run(self.script("tools/c3xl_trial.sh"), command)

  def boot(self):
    """launch_chffrplus.sh's c3xl_trial, with what it does 10 minutes later."""
    text = self.script("launch_chffrplus.sh")
    return self.run(text[text.index("function c3xl_trial {"):text.index("function agnos_init {")] + "\nc3xl_trial\nwait\n")

  @property
  def offroad(self) -> Path:
    return self.data / "params/d/IsOffroad"

  def reboots(self) -> int:
    f = self.tmp / "reboots"
    return len(f.read_text().splitlines()) if f.exists() else 0

  def installed(self) -> str:
    return (self.data / "openpilot/which").read_text()


@pytest.fixture
def device(tmp_path):
  return Device(tmp_path)


def test_the_scripts_only_read_settings_that_exist():
  # reading the file of a removed setting gives nothing, without an error
  keys = (BASEDIR / "openpilot/common/params_keys.h").read_text()
  for src in ("tools/c3xl_trial.sh", "launch_chffrplus.sh"):
    names = set(re.findall(r"/data/params/d/(\w+)", (BASEDIR / src).read_text()))
    assert "IsOffroad" in names, src
    assert all(f'{{"{name}", ' in keys for name in names), (src, names)


@pytest.mark.parametrize("offroad", ("1", None))
def test_install_and_revert_while_parked(device, offroad):
  if offroad is not None:
    device.offroad.write_text(offroad)
  r = device.trial("install")
  assert r.returncode == 0, r.stdout + r.stderr
  assert device.installed() == "new" and device.reboots() == 1
  assert device.trial("revert").returncode == 0
  assert device.installed() == "previous" and device.reboots() == 2


@pytest.mark.parametrize("command", ("probe", "install"))
def test_nothing_starts_during_a_drive(device, command):
  device.offroad.write_text("0")
  r = device.trial(command)
  assert r.returncode == 1 and "device is onroad" in r.stdout
  assert device.installed() == "previous" and device.reboots() == 0


def test_a_drive_that_starts_during_the_download_stops_the_install(device):
  device.program("git", f'if [ "$1" = clone ]; then cp -r "$FAKE/branch" "${{@: -1}}"; echo -n 0 > "{device.offroad}"; else echo abc1234; fi')
  r = device.trial("install")
  assert r.returncode == 1 and "nothing was switched" in r.stdout
  assert device.installed() == "previous" and device.reboots() == 0 and not (device.data / "c3xl/trial").exists()


def test_going_back_by_hand_waits_for_the_end_of_the_drive(device):
  device.trial("install")
  device.offroad.write_text("0")
  r = device.trial("revert")
  assert r.returncode == 1 and "device is onroad" in r.stdout
  assert device.installed() == "new" and device.reboots() == 1
  # the way back for a broken openpilot, whatever the setting says
  assert device.run(f'exec "{device.data}/c3xl/revert_to_backup.sh"').returncode == 0
  assert device.installed() == "previous" and device.reboots() == 2


def test_an_update_of_the_new_install_does_not_replace_the_previous_one_after_going_back(device):
  # both installs' updaters share /data/safe_staging, and the previous one ran its updater before
  (device.data / "openpilot/.git").mkdir()
  (device.data / "openpilot/.overlay_init").touch()
  device.trial("install")
  update = device.data / "safe_staging/finalized"
  update.mkdir(parents=True)
  (update / ".overlay_consistent").touch()
  (update / "which").write_text("update of the new install")
  assert device.trial("revert").returncode == 0
  text = device.script("launch_chffrplus.sh")
  body = text[text.index('  if [ -f "${DIR}/.overlay_init" ]; then'):text.index("  # handle pythonpath")]
  device.run(f'DIR="{device.data}/openpilot"; STAGING_ROOT="{device.data}/safe_staging"\n{body}')
  assert device.installed() == "previous"


@pytest.mark.parametrize("driving", (True, False))
def test_the_10_minute_way_back_waits_for_the_end_of_a_drive(device, driving):
  device.trial("install")
  device.offroad.write_text("0")  # left over from the last drive: this boot's manager never started
  # the stand-in for sleep: a drive that started in the first 10 minutes ends after two waits of 10 s
  drive = f'n="$(wc -l < "$FAKE/sleeps")"; [ "$n" = 1 ] && echo -n 0 > "{device.offroad}"; [ "$n" = 3 ] && echo -n 1 > "{device.offroad}"; true'
  device.program("sleep", f'echo "sleep $1" >> "$FAKE/sleeps"; {drive if driving else "true"}')
  device.boot()
  assert (device.tmp / "sleeps").read_text().splitlines() == ["sleep 600"] + ["sleep 10"] * (2 if driving else 0)
  assert device.installed() == "previous" and device.reboots() == 2
