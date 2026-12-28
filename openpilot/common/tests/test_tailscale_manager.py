"""snjvirtual/sunnypilot: Tailscale on the device (tailscale_manager): verified install, one-time key, status."""
import hashlib
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from openpilot.sunnypilot import tailscale_manager as ts


def tgz(files: dict) -> bytes:
  buf = io.BytesIO()
  with tarfile.open(fileobj=buf, mode="w:gz") as tar:
    for name, data in files.items():
      info = tarfile.TarInfo(name)
      info.size = len(data)
      tar.addfile(info, io.BytesIO(data))
  return buf.getvalue()


class Resp:
  def __init__(self, content=b"", js=None):
    self.content, self.js, self.text = content, js, content.decode(errors="replace")

  def json(self):
    return self.js

  def raise_for_status(self):
    pass


def fake_get(archive: bytes, checksum: str | None = None):
  def get(url, timeout=None):
    if url.endswith("?mode=json"):
      return Resp(js={"TarballsVersion": "1.90.1", "Tarballs": {"arm64": "tailscale_1.90.1_arm64.tgz"}})
    if url.endswith(".sha256"):
      return Resp((checksum or hashlib.sha256(archive).hexdigest()).encode() + b"  tailscale_1.90.1_arm64.tgz\n")
    return Resp(archive)
  return get


@pytest.fixture
def env(monkeypatch, tmp_path):
  extra, home = tmp_path / "extra", tmp_path / "ts"
  for name, value in {"EXTRA": extra, "ENABLED_FILE": extra / "TailscaleEnabled", "AUTHKEY_FILE": extra / "TailscaleAuthKey",
                      "STATUS_FILE": extra / "TailscaleStatus.json", "HOME": home, "BIN": home / "bin",
                      "STATE": home / "state", "SOCKET": home / "sock"}.items():
    monkeypatch.setattr(ts, name, value)
  monkeypatch.setattr(ts.time, "sleep", lambda s: None)
  return tmp_path


ARCHIVE = tgz({"tailscale_1.90.1_arm64/tailscale": b"cli", "tailscale_1.90.1_arm64/tailscaled": b"daemon",
               "tailscale_1.90.1_arm64/../../evil": b"x", "tailscale_1.90.1_arm64/systemd/x.service": b"s"})


class FakeTailscale:
  """tailscale CLI: status by login state; `up` succeeds only with the right key."""
  def __init__(self, good_key="tskey-auth-GOODKEY1234"):
    self.logged_in, self.good_key, self.calls = False, good_key, []

  def run(self, cmd, **kw):
    args = cmd[2:]
    self.calls.append(args)
    if args[:1] == ["status"]:
      if self.logged_in:
        return NS(returncode=0, stdout=json.dumps({"BackendState": "Running", "Self": {
          "TailscaleIPs": ["100.101.102.103"], "DNSName": "comma-7ad90eb8.tail1234.ts.net.", "Online": True}}), stderr="")
      return NS(returncode=0, stdout=json.dumps({"BackendState": "NeedsLogin"}), stderr="")
    if args[:1] == ["up"]:
      value = next((a.split("=", 1)[1] for a in args if a.startswith("--auth-key=")), "")
      assert value == "" or value.startswith("file:"), "the key itself must never be on the command line"
      # like tailscale: "file:<path>" is read, whitespace trimmed
      key = Path(value[len("file:"):]).read_text().strip() if value else ""
      if key == self.good_key:
        self.logged_in = True
        return NS(returncode=0, stdout="", stderr="")
      return NS(returncode=1, stdout="", stderr=f"backend error: invalid key: {key} not valid")
    return NS(returncode=0, stdout="", stderr="")


class FakeDaemon:
  def poll(self):
    return None

  def terminate(self):
    pass

  def wait(self, timeout=None):
    return 0


def manager(archive=ARCHIVE, checksum=None, fake=None):
  fake = fake or FakeTailscale()
  return ts.Manager(get=fake_get(archive, checksum), popen=lambda *a, **k: FakeDaemon(), run=fake.run), fake


def test_off_by_default(env):
  m, fake = manager()
  m.step(0)
  assert ts.read_status()["state"] == "off" and not ts.installed() and ts.describe() == "Tailscale off"


def test_install_verifies_and_takes_only_the_two_binaries(env):
  ts.set_enabled(True)
  m, _ = manager()
  m.step(0)
  assert (ts.BIN / "tailscale").read_bytes() == b"cli" and (ts.BIN / "tailscaled").read_bytes() == b"daemon"
  assert sorted(p.name for p in ts.BIN.iterdir()) == ["tailscale", "tailscaled"]
  assert not (env / "evil").exists()


def test_tampered_download_is_refused(env):
  ts.set_enabled(True)
  m, _ = manager(checksum="0" * 64)
  m.step(0)
  s = ts.read_status()
  assert s["state"] == "error" and "checksum" in s["error"] and not ts.installed()


def test_login_once_with_the_key_then_connected(env):
  ts.set_enabled(True)
  m, fake = manager()
  m.step(0)
  assert ts.read_status()["state"] == "needs_login"         # no key yet
  ts.save_authkey("tskey-auth-GOODKEY1234")
  m.step(1)
  s = ts.read_status()
  assert s == {**s, "state": "connected", "ip": "100.101.102.103", "name": "comma-7ad90eb8.tail1234.ts.net"}
  assert ts.AUTHKEY_FILE.read_text() == "tskey-auth-GOODKEY1234"   # kept for a later login
  assert oct(ts.AUTHKEY_FILE.stat().st_mode & 0o777) == "0o600" and ts.read_status()["key_saved"] is True
  assert "100.101.102.103" in ts.describe()
  m.step(2)                                                  # stays connected, no new login
  assert sum(1 for c in fake.calls if c[:1] == ["up"]) == 1
  fake.logged_in = False                                     # the login is lost (state wiped, node key expired)
  m.step(3)                                                  # signs in again with the saved key, by itself
  assert ts.read_status()["state"] == "connected" and sum(1 for c in fake.calls if c[:1] == ["up"]) == 2


def test_refused_key_is_not_retried_nor_echoed_until_a_new_one(env):
  ts.set_enabled(True)
  m, fake = manager()
  ts.save_authkey("tskey-auth-WRONGKEY999")
  m.step(0)
  s = ts.read_status()
  assert s["state"] == "needs_login" and "WRONGKEY" not in s["error"] and "<key>" in s["error"]
  m.step(1)                                                  # the same refused key: not sent again
  assert sum(1 for c in fake.calls if c[:1] == ["up"]) == 1 and "refused" in ts.read_status()["error"]
  ts.save_authkey("tskey-auth-GOODKEY1234")                  # a new key: used
  m.step(2)
  assert ts.read_status()["state"] == "connected"


def test_authkey_format():
  assert ts.valid_authkey("tskey-auth-kAbCdEf1CNTRL-0123456789abcdef")
  assert not ts.valid_authkey("pk.eyJ1.abc") and not ts.valid_authkey("tskey-") and not ts.valid_authkey(None)


def test_daemon_gets_the_outbound_proxy_only_when_this_tailscaled_has_it(env):
  """The drive upload reaches the PC through tailscaled's HTTP proxy; an unknown flag must never stop the daemon."""
  started = []

  def run(supported):
    return lambda cmd, **kw: NS(returncode=0, stdout="", stderr="--outbound-http-proxy-listen=... help" if supported else "usage")

  for supported in (True, False):
    m = ts.Manager(get=None, popen=lambda cmd, **k: started.append(cmd) or FakeDaemon(), run=run(supported))
    m.start_daemon()
  assert f"--outbound-http-proxy-listen={ts.OUTBOUND_PROXY}" in started[0]
  assert not any("outbound-http-proxy" in a for a in started[1])
  assert "--tun=userspace-networking" in started[0] and "--tun=userspace-networking" in started[1]

  def broken(cmd, **kw):
    raise OSError("no such file")
  m = ts.Manager(get=None, popen=lambda cmd, **k: started.append(cmd) or FakeDaemon(), run=broken)
  assert m.proxy_supported() is False
