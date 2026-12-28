"""snjvirtual C3XL: tools/c3xl_trial.sh install-agnos and launch_chffrplus.sh's way back, run with a pretend device: its folders in a
temporary directory, and stand-ins for abctl, sudo, reboot, tmux and git that write down what they were asked."""
import os
import re
import subprocess
import time
from pathlib import Path

import pytest

BASEDIR = Path(__file__).resolve().parents[4]
OLD, NEW = "20.2-c3xl", "20.6.3"
MANIFEST = "openpilot/common/hardware/comma/agnos.json"

FAKE_AGNOS = """
import os, sys
D = os.environ["FAKE"]
def note(s): open(D + "/calls", "a").write(s + "\\n")
def get_target_slot_number(): return 1
def flash_agnos_update(manifest, slot, log): note(f"flash {slot}")
def verify_agnos_update(manifest, slot): return os.environ.get("FLASH_OK", "1") == "1"
if __name__ == "__main__":
  note("swap " + sys.argv[1])
  sys.exit(0 if os.environ.get("SWAP_OK", "1") == "1" else 1)
"""


class Device:
  def __init__(self, tmp: Path):
    self.tmp, self.data = tmp, tmp / "data"
    (tmp / "bin").mkdir()
    (self.data / "params/d").mkdir(parents=True)
    (tmp / "VERSION").write_text(OLD)
    for name, body in {"abctl": 'if [ "$1" = --boot_slot ]; then echo _a; else echo "abctl $*" >> "$FAKE/calls"; fi', "sudo": 'exec "$@"',
                       "reboot": 'echo reboot >> "$FAKE/calls"', "tmux": "true", "sleep": "true", "systemctl": "true"}.items():
      self.program(name, body)
    self.program("git", 'if [ "$1" = clone ]; then cp -r "$FAKE/branch" "${@: -1}"; mkdir -p "${@: -1}/.git"; else echo abc1234; fi')
    self.tree(self.data / "openpilot", OLD)
    self.tree(tmp / "branch", NEW)
    (self.data / "openpilot/which").write_text("previous")
    (tmp / "branch/which").write_text("new")

  def program(self, name, body):
    path = self.tmp / "bin" / name
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)

  def tree(self, root, version):
    (root / MANIFEST).parent.mkdir(parents=True)
    (root / MANIFEST).write_text(version)
    (root / "openpilot/system/hardware/comma").mkdir(parents=True)
    (root / "openpilot/system/hardware/comma/agnos.json").write_text(version)
    (root / "openpilot/common/hardware/comma/agnos.py").write_text(FAKE_AGNOS)
    (root / "openpilot/sunnypilot/c3xl").mkdir(parents=True)
    (root / "openpilot/sunnypilot/c3xl/pydeps.py").write_text("print('0 runtime package(s) differ')")
    env = (BASEDIR / "launch_env.sh").read_text()  # the real one: the script has to read the version out of it
    assert env.count(f'"{NEW}"') == 1
    (root / "launch_env.sh").write_text(env.replace(f'"{NEW}"', f'"{version}"'))

  def script(self, src: str) -> str:
    text = (BASEDIR / src).read_text()
    text = re.sub(r"(?<![\w.$}])/data(?=[/\s\"'])", str(self.data), text)
    return text.replace("/VERSION", f"{self.tmp}/VERSION").replace("/usr/local/venv/bin/python3", "/nonexistent")

  def run(self, script: str, *args, **env):
    path = self.tmp / "script.sh"
    path.write_text(script)
    return subprocess.run(["bash", str(path), *args], capture_output=True, text=True, timeout=30,
                          env={**os.environ, "PATH": f"{self.tmp}/bin:{os.environ['PATH']}", "FAKE": str(self.tmp), **env})

  def calls(self) -> list[str]:
    f = self.tmp / "calls"
    return f.read_text().splitlines() if f.exists() else []

  def installed(self) -> str:
    return (self.data / "openpilot/which").read_text()


@pytest.fixture
def device(tmp_path):
  return Device(tmp_path)


def boot(device, version, timer=False):
  """launch_chffrplus.sh's c3xl_trial on a boot into `version`; with `timer`, also what it does 10 minutes later."""
  (device.tmp / "VERSION").write_text(version)
  text = device.script("launch_chffrplus.sh")
  body = text[text.index("function c3xl_trial {"):text.index("function agnos_init {")]
  if not timer:
    body = body.replace("( sleep 600", "( exit 0")
  return device.run(f'AGNOS_VERSION={NEW}\n{body}\nc3xl_trial\nwait\n')


def test_install_refuses_a_branch_with_another_agnos(device):
  r = device.run(device.script("tools/c3xl_trial.sh"), "install")
  assert r.returncode == 1 and f"needs AGNOS {NEW}, this device runs {OLD}: use install-agnos" in r.stdout
  assert device.calls() == [] and device.installed() == "previous"


def test_install_agnos_writes_the_other_slot_then_switches(device):
  r = device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  assert r.returncode == 0, r.stdout + r.stderr
  assert device.calls() == ["flash 1", "swap --verify", "reboot"]  # written and checked before anything is switched
  assert device.installed() == "new" and (device.data / "openpilot.backup/which").read_text() == "previous"


def test_a_failed_write_switches_nothing(device):
  r = device.run(device.script("tools/c3xl_trial.sh"), "install-agnos", FLASH_OK="0")
  assert r.returncode == 1
  assert device.calls() == ["flash 1"] and device.installed() == "previous"
  assert not (device.data / "c3xl/trial/active").exists()


def test_a_failed_switch_puts_the_previous_install_back(device):
  r = device.run(device.script("tools/c3xl_trial.sh"), "install-agnos", SWAP_OK="0")
  assert r.returncode == 1
  assert device.calls() == ["flash 1", "swap --verify", "abctl --set_active 0", "reboot"]
  assert device.installed() == "previous" and not (device.data / "c3xl/trial/active").exists()


def test_new_agnos_that_does_not_boot_goes_back_at_once(device):
  device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  (device.tmp / "calls").unlink()
  boot(device, OLD)  # the bootloader fell back to the old slot
  assert device.calls() == ["abctl --set_active 0", "reboot"] and device.installed() == "previous"


def test_new_agnos_gets_three_boots_and_the_old_slot_comes_back_with_the_old_install(device):
  device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  (device.tmp / "calls").unlink()
  for _ in range(3):
    boot(device, NEW)
    assert device.calls() == [] and device.installed() == "new"
  boot(device, NEW)
  assert device.calls() == ["abctl --set_active 0", "reboot"] and device.installed() == "previous"


def test_revert_by_hand_after_success(device):
  device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  (device.data / "c3xl/trial/active").unlink()  # trial.py's success mark
  (device.tmp / "calls").unlink()
  boot(device, NEW)
  assert device.calls() == []
  assert device.run(device.script("tools/c3xl_trial.sh"), "revert").returncode == 0
  assert device.calls() == ["abctl --set_active 0", "reboot"] and device.installed() == "previous"


def test_install_works_when_the_agnos_is_the_same(device):
  (device.tmp / "VERSION").write_text(NEW)
  (device.data / "openpilot" / MANIFEST).write_text(NEW)
  r = device.run(device.script("tools/c3xl_trial.sh"), "install")
  assert r.returncode == 0, r.stdout + r.stderr
  assert device.calls() == ["reboot"] and device.installed() == "new"


def test_install_agnos_never_overwrites_the_way_back(device):
  # already on the new AGNOS: the other slot holds the old one
  (device.tmp / "VERSION").write_text(NEW)
  r = device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  assert r.returncode == 1 and "already running" in r.stdout
  assert device.calls() == [] and device.installed() == "previous"


def test_a_branch_without_an_agnos_version_is_refused(device):
  (device.tmp / "branch/launch_env.sh").write_text("exit 1\n")
  for command in ("install", "install-agnos"):
    r = device.run(device.script("tools/c3xl_trial.sh"), command)
    assert r.returncode == 1 and "could not read which AGNOS" in r.stdout
  assert device.calls() == [] and device.installed() == "previous"


def test_the_terminal_going_away_does_not_stop_the_switch(device):
  """Tailscale stops with openpilot, so the SSH session of the install can end right there."""
  import pty
  (device.tmp / "script.sh").write_text(device.script("tools/c3xl_trial.sh"))
  device.program("tmux", 'touch "$FAKE/openpilot_stopped"; while [ ! -e "$FAKE/terminal_gone" ]; do /bin/sleep 0.05; done')
  (device.data / "openpilot/openpilot/common/hardware/comma/agnos.py").write_text(FAKE_AGNOS)
  (device.tmp / "branch/openpilot/common/hardware/comma/agnos.py").write_text(FAKE_AGNOS.replace("  sys.exit(0", "  print('swapped')\n  sys.exit(0"))
  terminal, session = pty.openpty()
  p = subprocess.Popen(["bash", str(device.tmp / "script.sh"), "install-agnos"], stdin=session, stdout=session, stderr=session, start_new_session=True,
                       env={**os.environ, "PATH": f"{device.tmp}/bin:{os.environ['PATH']}", "FAKE": str(device.tmp)})
  os.close(session)
  deadline = time.monotonic() + 20
  while not (device.tmp / "openpilot_stopped").exists() and time.monotonic() < deadline:
    time.sleep(0.05)
  os.close(terminal)
  (device.tmp / "terminal_gone").touch()
  p.wait(timeout=20)
  assert device.calls() == ["flash 1", "swap --verify", "reboot"] and device.installed() == "new"


def test_an_update_of_the_new_install_does_not_replace_the_previous_one_after_going_back(device):
  # both installs' updaters share /data/safe_staging, and the previous one ran its updater before
  (device.data / "openpilot/.git").mkdir()
  (device.data / "openpilot/.overlay_init").touch()
  device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  update = device.data / "safe_staging/finalized"
  update.mkdir(parents=True)
  (update / ".overlay_consistent").touch()
  (update / "which").write_text("update of the new install")
  assert device.run(device.script("tools/c3xl_trial.sh"), "revert").returncode == 0
  text = device.script("launch_chffrplus.sh")
  body = text[text.index('  if [ -f "${DIR}/.overlay_init" ]; then'):text.index("  # handle pythonpath")]
  device.run(f'DIR="{device.data}/openpilot"; STAGING_ROOT="{device.data}/safe_staging"\n{body}')
  assert device.installed() == "previous"


def param(device, name):
  """The file of a setting that exists: reading a removed one gives nothing, without an error."""
  assert f'{{"{name}", ' in (BASEDIR / "openpilot/common/params_keys.h").read_text()
  return device.data / "params/d" / name


def test_the_scripts_only_read_settings_that_exist(device):
  for src in ("tools/c3xl_trial.sh", "launch_chffrplus.sh"):
    names = set(re.findall(r"/data/params/d/(\w+)", (BASEDIR / src).read_text()))
    assert "IsOffroad" in names
    for name in names:
      param(device, name)


@pytest.mark.parametrize("command", ("install", "install-agnos"))
def test_nothing_is_installed_during_a_drive(device, command):
  param(device, "IsOffroad").write_text("0")
  r = device.run(device.script("tools/c3xl_trial.sh"), command)
  assert r.returncode == 1 and "device is onroad" in r.stdout
  assert device.calls() == [] and device.installed() == "previous"


def test_going_back_by_hand_waits_for_the_end_of_the_drive(device):
  device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  (device.tmp / "calls").unlink()
  param(device, "IsOffroad").write_text("0")
  r = device.run(device.script("tools/c3xl_trial.sh"), "revert")
  assert r.returncode == 1 and "device is onroad" in r.stdout
  assert device.calls() == [] and device.installed() == "new"
  # the way back for a broken openpilot, whatever the setting says
  assert device.run(f'exec "{device.data}/c3xl/revert_to_backup.sh"').returncode == 0
  assert device.calls() == ["abctl --set_active 0", "reboot"] and device.installed() == "previous"


def test_a_failed_folder_switch_keeps_the_previous_install(device):
  device.program("mv", f'[ "$1" = "{device.data}/openpilot.new" ] && exit 1; exec /bin/mv "$@"')
  assert device.run(device.script("tools/c3xl_trial.sh"), "install-agnos").returncode == 1
  assert device.calls() == ["flash 1", "reboot"] and device.installed() == "previous"
  assert not (device.data / "c3xl/trial").exists() and not (device.data / "openpilot.backup").exists()


@pytest.mark.parametrize("driving", (True, False))
def test_ten_minutes_without_success_goes_back_but_not_during_a_drive(device, driving):
  device.run(device.script("tools/c3xl_trial.sh"), "install-agnos")
  (device.tmp / "calls").unlink()
  offroad = param(device, "IsOffroad")
  offroad.write_text("0")  # left over from the last drive: this boot's manager never started
  # the stand-in for sleep: a drive that started in the first 10 minutes ends after two waits of 10 s
  drive = f'n="$(wc -l < "$FAKE/sleeps")"; [ "$n" = 1 ] && echo -n 0 > "{offroad}"; [ "$n" = 3 ] && echo -n 1 > "{offroad}"; true' if driving else "true"
  device.program("sleep", f'echo "sleep $1" >> "$FAKE/sleeps"; {drive}')
  boot(device, NEW, timer=True)
  assert (device.tmp / "sleeps").read_text().splitlines() == ["sleep 600"] + ["sleep 10"] * (2 if driving else 0)
  assert device.calls() == ["abctl --set_active 0", "reboot"] and device.installed() == "previous"
