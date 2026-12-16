"""snjvirtual/sunnypilot: several receivers in DriveUploadHost (e.g. the PC booted in Windows or in Linux): the car sends to
whichever answers and can take files, never sends a file twice, and shows the most useful status. Real receivers over
loopback, the real uploader."""
import json
import threading

import pytest

from openpilot.sunnypilot.driveupload.tests.test_upload_e2e import make_file  # also puts the receiver on sys.path
import receiver

from openpilot.sunnypilot.driveupload import status_text as st
from openpilot.sunnypilot.driveupload import uploader as up
from openpilot.sunnypilot.driveupload.client import Client

CHUNK = 1000


class PC:
  """One receiver that can be switched off (nothing listening) and on again at the same address."""
  def __init__(self, tmp_path, name, key=""):
    self.dir, self.key = tmp_path / name, key
    self.state = receiver.State(tmp_path / f"{name}.state.json")
    self.port = 0
    self.on()
    self.host = f"127.0.0.1:{self.port}"

  def on(self):
    self.server, self.store = receiver.serve(self.dir, "127.0.0.1", self.port, self.state, self.key, log=lambda m: None,
                                             min_free=0)
    self.port = self.server.server_address[1]
    threading.Thread(target=self.server.serve_forever, daemon=True).start()

  def off(self):
    self.server.shutdown()
    self.server.server_close()

  def files(self) -> set[str]:
    return {f"{p.parent.name}/{p.name}" for p in self.dir.glob("*/*") if not p.name.endswith((".part", ".part.json"))}


class Clock:
  def __init__(self):
    self.t = 1000.0

  def __call__(self):
    return self.t


@pytest.fixture
def d():
  import openpilot.sunnypilot.driveupload.driveuploadd as daemon
  return daemon


@pytest.fixture
def rig(tmp_path):
  dev = tmp_path / "device"
  dev.mkdir()
  pcs = {"windows": PC(tmp_path, "windows"), "linux": PC(tmp_path, "linux")}
  status = tmp_path / "status.json"
  calls = []

  def make(name, host):
    calls.append(name)
    return up.DriveUploader(Client(f"http://{host}", "", timeout=5), dev, status_path=status, chunk=CHUNK,
                            sleep=lambda s: None, pc=name, pcs=2)

  hosts = [("windows", pcs["windows"].host), ("linux", pcs["linux"].host)]
  yield dev, pcs, hosts, make, calls, status
  for pc in pcs.values():
    try:
      pc.off()
    except OSError:
      pass


def segment(dev, n, seed=1):
  for name, size in (("rlog.zst", 2500), ("qlog.zst", 1200)):
    make_file(dev / f"00000001--abc--{n}" / name, size, seed=seed + n)


def read(status):
  return json.loads(status.read_text())


def test_parse_hosts(d):
  assert d.parse_hosts("100.1.2.3:8765") == [("", "100.1.2.3:8765")]  # the old single-address file still works
  text = "# where drives go\nwindows=100.1.2.3:8765\nlinux=100.1.2.4:8765  # this PC\n"
  assert d.parse_hosts(text) == [("windows", "100.1.2.3:8765"), ("linux", "100.1.2.4:8765")]
  assert d.parse_hosts("a=pc1:1, pc2:2;pc3:3") == [("a", "pc1:1"), ("", "pc2:2"), ("", "pc3:3")]
  assert d.parse_hosts("b@d=x:1 http://x:1 x:0 ok:1 ok:1 =y:2 dup=ok:1") == [("", "ok:1")]
  assert d.parse_hosts("") == [] and d.parse_hosts("  \n# nothing yet\n") == []


def test_the_first_one_up_takes_everything(d, rig):
  dev, pcs, hosts, make, calls, status = rig
  segment(dev, 0)
  segment(dev, 1)
  p = d.HostPicker(Clock())
  assert p.run(hosts, make)[:2] == ("uploaded", "windows")
  assert len(pcs["windows"].files()) == 4 and pcs["linux"].files() == set()
  assert p.run(hosts, make)[:2] == ("idle", "windows")
  assert calls == ["windows", "windows"]  # linux is never bothered while windows takes the drives
  assert read(status)["pc"] == "windows"


def test_falls_back_when_one_is_off_and_stays_with_the_one_that_works(d, rig):
  dev, pcs, hosts, make, calls, status = rig
  p = d.HostPicker(Clock())
  pcs["windows"].off()  # the PC is booted in Linux
  segment(dev, 0)
  assert p.run(hosts, make)[:2] == ("uploaded", "linux")
  assert len(pcs["linux"].files()) == 2

  pcs["windows"].on()  # both answer now: stay with linux, so a drive's files keep together
  segment(dev, 1)
  assert p.run(hosts, make)[:2] == ("uploaded", "linux")
  assert len(pcs["linux"].files()) == 4 and pcs["windows"].files() == set()

  pcs["linux"].off()  # rebooted into Windows
  segment(dev, 2)
  assert p.run(hosts, make)[:2] == ("uploaded", "windows")
  assert pcs["windows"].files() == {"00000001--abc--2/qlog.zst", "00000001--abc--2/rlog.zst"}
  assert not pcs["windows"].files() & pcs["linux"].files()  # nothing was sent twice
  assert p.run(hosts, make)[:2] == ("idle", "windows")


def test_a_pc_that_cant_take_files_is_left_out_for_a_while(d, rig):
  dev, pcs, hosts, make, calls, status = rig
  clock = Clock()
  p = d.HostPicker(clock)
  pcs["windows"].state.set_paused(True)
  segment(dev, 0)
  assert p.run(hosts, make)[:2] == ("uploaded", "linux")
  assert calls == ["windows", "linux"] and len(pcs["linux"].files()) == 2
  calls.clear()
  clock.t += 60  # within the paused wait (120 s): windows is not asked again
  segment(dev, 1)
  assert p.run(hosts, make)[:2] == ("uploaded", "linux")
  assert calls == ["linux"]
  pcs["windows"].state.set_paused(False)
  clock.t += 120
  calls.clear()
  pcs["linux"].off()
  segment(dev, 2)
  assert p.run(hosts, make)[:2] == ("uploaded", "windows")
  assert calls == ["linux", "windows"]  # the last one that worked is tried first


def test_wrong_key_on_one_pc_the_other_still_gets_the_drives(d, tmp_path):
  dev = tmp_path / "device"
  dev.mkdir()
  win, lin = PC(tmp_path, "windows", key="other"), PC(tmp_path, "linux")
  try:
    def make(name, host):
      return up.DriveUploader(Client(f"http://{host}", "", timeout=5), dev, chunk=CHUNK, sleep=lambda s: None, pc=name, pcs=2)
    segment(dev, 0)
    assert d.HostPicker(Clock()).run([("windows", win.host), ("linux", lin.host)], make)[:2] == ("uploaded", "linux")
    assert win.files() == set() and len(lin.files()) == 2
  finally:
    win.off()
    lin.off()


def test_none_available_shows_the_most_useful_status(d, rig):
  dev, pcs, hosts, make, calls, status = rig
  segment(dev, 0)
  pcs["windows"].state.set_paused(True)
  pcs["linux"].off()
  state, name, wait = d.HostPicker(Clock()).run(hosts, make)
  assert (state, name, wait) == ("paused", "windows", 60)  # the off PC is tried again after the normal wait
  s = read(status)
  assert s["state"] == "paused" and s["pc"] == "windows"  # not linux's "waiting", which was written after it
  assert st.describe(s) == "Paused on windows"

  pcs["windows"].state.set_paused(False)
  pcs["windows"].off()
  state, name, wait = d.HostPicker(Clock()).run(hosts, make)
  assert state == "waiting_pc" and wait == 60
  assert st.describe(read(status)) == "Waiting for a PC (none of the 2 in reach)"


def test_all_left_out_means_no_contact_until_the_first_one_is_due(d, rig):
  dev, pcs, hosts, make, calls, status = rig
  clock = Clock()
  p = d.HostPicker(clock)
  segment(dev, 0)
  for pc in pcs.values():
    pc.state.set_paused(True)
  assert p.run(hosts, make) == ("paused", "windows", 120)
  calls.clear()
  clock.t += 10
  assert p.run(hosts, make) == ("skipped", "", 110)
  assert calls == [] and read(status)["state"] == "paused"  # the status file keeps the last real state


def test_one_old_style_address_behaves_as_before(d, rig):
  dev, pcs, hosts, make, calls, status = rig
  segment(dev, 0)
  single = up.DriveUploader(Client(f"http://{pcs['linux'].host}", "", timeout=5), dev, status_path=status, chunk=CHUNK,
                            sleep=lambda s: None)
  pcs["linux"].state.set_paused(True)
  assert d.HostPicker(Clock()).run([("", pcs["linux"].host)], lambda n, h: single) == ("paused", "", 120)
  s = read(status)
  assert "pc" not in s and "pcs" not in s
  assert st.describe(s) == "Paused on the PC"
  pcs["linux"].state.set_paused(False)
  assert d.HostPicker(Clock()).run([("", pcs["linux"].host)], lambda n, h: single)[:2] == ("uploaded", "")
  assert st.describe(read(status)).startswith("Everything is on the PC")


def test_the_daemon_builds_one_uploader_per_receiver_sharing_the_pass_counts(d):
  class P:
    def get_bool(self, k):
      return {"IsOffroad": True, "OnroadUploads": False}[k]
  stats = {"files_uploaded": 0, "bytes_uploaded": 0}
  a = d.make_uploader(P(), "", stats, 2, "windows", "127.0.0.1:1")
  b = d.make_uploader(P(), "", stats, 2, "linux", "127.0.0.1:2")
  assert (a.pc, a.pcs, b.pc) == ("windows", 2, "linux") and a.stats is b.stats is stats
  assert a.client.base == "http://127.0.0.1:1" and a.allowed() and a.rate() is None  # parked: allowed, no speed cap


def test_status_sentences_name_the_pc():
  now = 1_000_000.0

  def s(state, **kw):
    return {"state": state, "time": now - 5, **kw}
  assert st.describe(s("uploading", pc="linux", pcs=2, pending_files=3, pending_bytes=120_000_000), now) == \
    "Sending to linux: 3 files, 120 MB left"
  assert st.describe(s("idle", pc="linux", pcs=2, files_uploaded=7), now) == \
    "Everything is on the PCs, last to linux (7 files sent since start)"
  assert st.describe(s("pc_full", pc="windows", pcs=2), now) == "windows is out of disk space"
  assert st.describe(s("auth_error", pc="windows", pcs=2), now) == "windows refused the pairing key"
  assert st.sidebar(s("paused", pc="windows", pcs=2), now) == ("PAUSED", "warning")  # the sidebar word is unchanged
