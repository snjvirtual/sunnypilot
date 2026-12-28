#!/usr/bin/env python3
"""
snjvirtual/sunnypilot: Tailscale on the C3XL, so the user's PC reaches the device's SSH from anywhere (the phone's
hotspot included), not only on the home network. Off until switched on from the destination page (nav_local).

- binaries: the official arm64 release from pkgs.tailscale.com, checked against its published SHA-256, kept in
  /data/tailscale (outside /data/openpilot: survives updates); not committed (~30 MB)
- tailscaled in userspace-networking mode (no kernel support needed: this board runs a 4.9 kernel); inbound
  connections to the device's tailnet address reach its own services (sshd on 22, the destination page on 8099)
- the auth key from the Tailscale admin page is kept on the device (/data/params_extra/TailscaleAuthKey, mode 0600)
  and used only when tailscaled needs to log in (the login itself stays in /data/tailscale/tailscaled.state across
  reboots and updates); a key Tailscale refuses isn't tried again until another one is saved
- state for the page: /data/params_extra/TailscaleStatus.json (backend state, tailnet address and name, errors)
"""
import hashlib
import io
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tarfile
import time
from pathlib import Path

EXTRA = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
ENABLED_FILE = EXTRA / "TailscaleEnabled"
AUTHKEY_FILE = EXTRA / "TailscaleAuthKey"
STATUS_FILE = EXTRA / "TailscaleStatus.json"
HOME = Path(os.environ.get("TAILSCALE_HOME", "/data/tailscale"))
BIN = HOME / "bin"
STATE = HOME / "tailscaled.state"
SOCKET = HOME / "tailscaled.sock"
PKGS = "https://pkgs.tailscale.com/stable"
ARCH = "arm64"
AUTHKEY_RE = re.compile(r"tskey-[A-Za-z0-9_-]{10,200}")
OUTBOUND_PROXY = "127.0.0.1:1055"  # tailscaled's HTTP proxy into the tailnet: how the device reaches the PC (drive upload)
CHECK_S = 30.0
RETRY_DOWNLOAD_S = 600.0


# ---------------------------------------------------------------- settings (used by the destination page too)

def enabled() -> bool:
  return ENABLED_FILE.exists()


def set_enabled(on: bool) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  if on:
    ENABLED_FILE.touch()
  else:
    ENABLED_FILE.unlink(missing_ok=True)


def valid_authkey(key) -> bool:
  return isinstance(key, str) and AUTHKEY_RE.fullmatch(key) is not None


def save_authkey(key: str) -> None:
  EXTRA.mkdir(parents=True, exist_ok=True)
  tmp = AUTHKEY_FILE.with_suffix(".tmp")
  tmp.write_text(key)
  os.chmod(tmp, 0o600)
  os.replace(tmp, AUTHKEY_FILE)


def write_status(state: str, **extra) -> None:
  try:
    EXTRA.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "time": time.time(), **extra}))
    os.replace(tmp, STATUS_FILE)
  except OSError:
    pass


def read_status() -> dict:
  try:
    return json.loads(STATUS_FILE.read_text())
  except (OSError, ValueError):
    return {"state": "off" if not enabled() else "starting"}


def describe(status: dict | None = None) -> str:
  """One line for people."""
  s = status if status is not None else read_status()
  state = s.get("state", "off")
  if not enabled() or state == "off":
    return "Tailscale off"
  if state == "connected":
    return f"Tailscale connected: {s.get('ip', '')} ({s.get('name', '')})"
  return {
    "downloading": "Tailscale: downloading the program",
    "starting": "Tailscale: starting",
    "needs_login": "Tailscale: paste an auth key to join your network",
    "offline": "Tailscale: no connection (the device has no internet?)",
  }.get(state, f"Tailscale: {state}") + (f" ({s['error']})" if s.get("error") else "")


# ---------------------------------------------------------------- install

def installed() -> bool:
  return (BIN / "tailscale").is_file() and (BIN / "tailscaled").is_file()


def install(get) -> str:
  """Download, verify and unpack the latest stable arm64 release. Returns its version."""
  index = get(f"{PKGS}/?mode=json", timeout=30)
  index.raise_for_status()
  info = index.json()
  tarball = info["Tarballs"][ARCH]
  if not re.fullmatch(r"tailscale_[0-9.]+_arm64\.tgz", tarball):
    raise ValueError(f"unexpected tarball name {tarball!r}")
  data = get(f"{PKGS}/{tarball}", timeout=300)
  data.raise_for_status()
  expected = get(f"{PKGS}/{tarball}.sha256", timeout=30)
  expected.raise_for_status()
  want = expected.text.split()[0].strip().lower()
  got = hashlib.sha256(data.content).hexdigest()
  if got != want:
    raise ValueError("checksum mismatch: download corrupted or tampered with")
  BIN.mkdir(parents=True, exist_ok=True)
  with tarfile.open(fileobj=io.BytesIO(data.content), mode="r:gz") as tar:
    for member in tar.getmembers():
      name = os.path.basename(member.name)
      if member.isfile() and name in ("tailscale", "tailscaled"):  # nothing else, no paths from the archive
        src = tar.extractfile(member)
        assert src is not None
        tmp = BIN / f"{name}.tmp"
        tmp.write_bytes(src.read())
        os.chmod(tmp, 0o755)
        os.replace(tmp, BIN / name)
  if not installed():
    raise ValueError("the archive didn't contain tailscale and tailscaled")
  (HOME / "VERSION").write_text(str(info.get("TarballsVersion", "")))
  return str(info.get("TarballsVersion", ""))


# ---------------------------------------------------------------- run

def cli(*args, run=subprocess.run, timeout=90) -> subprocess.CompletedProcess:
  return run([str(BIN / "tailscale"), f"--socket={SOCKET}", *args], capture_output=True, text=True, timeout=timeout)


def parse_status(text: str) -> dict:
  """`tailscale status --json` -> our status fields."""
  data = json.loads(text)
  backend = data.get("BackendState", "")
  me = data.get("Self") or {}
  ips = me.get("TailscaleIPs") or []
  if backend == "Running":
    return {"state": "connected" if me.get("Online", True) else "offline", "ip": ips[0] if ips else "",
            "name": (me.get("DNSName") or "").rstrip(".")}
  if backend in ("NeedsLogin", "NeedsMachineAuth"):
    return {"state": "needs_login"}
  return {"state": backend.lower() or "starting"}


def hostname() -> str:
  name = socket.gethostname().strip().lower()
  return name if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name) else "c3xl"


class Manager:
  def __init__(self, get=None, popen=subprocess.Popen, run=subprocess.run):
    if get is None:
      import requests
      get = requests.get
    self.get, self.popen, self.run = get, popen, run
    self.daemon = None
    self.download_failed_at = -1e9

  def proxy_supported(self) -> bool:
    """Does this tailscaled have --outbound-http-proxy-listen? Asked, never assumed: an unknown flag would stop the
    daemon from starting at all, and Tailscale must keep working."""
    try:
      r = self.run([str(BIN / "tailscaled"), "--help"], capture_output=True, text=True, timeout=10)
      return "outbound-http-proxy-listen" in f"{r.stdout}{r.stderr}"
    except Exception:
      return False

  def start_daemon(self) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    cmd = [str(BIN / "tailscaled"), "--tun=userspace-networking", f"--state={STATE}", f"--socket={SOCKET}", "--port=41641"]
    if self.proxy_supported():
      cmd.append(f"--outbound-http-proxy-listen={OUTBOUND_PROXY}")
    self.daemon = self.popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

  def stop_daemon(self) -> None:
    if self.daemon is not None:
      try:
        cli("down", run=self.run, timeout=20)
      except Exception:
        pass
      self.daemon.terminate()
      try:
        self.daemon.wait(timeout=10)
      except subprocess.TimeoutExpired:
        self.daemon.kill()
      self.daemon = None

  def step(self, now: float) -> None:
    """One pass: off -> stop; on -> install, run tailscaled, log in once with the key, report."""
    if not enabled():
      self.stop_daemon()
      write_status("off")
      return
    if not installed():
      if now - self.download_failed_at < RETRY_DOWNLOAD_S:
        return
      write_status("downloading")
      try:
        install(self.get)
      except Exception as e:
        self.download_failed_at = now
        write_status("error", error=f"download failed: {type(e).__name__}: {str(e)[:120]}")
        return
    if self.daemon is None or self.daemon.poll() is not None:
      self.start_daemon()
      time.sleep(2)
    try:
      status = parse_status(cli("status", "--json", run=self.run, timeout=20).stdout or "{}")
    except Exception as e:
      write_status("starting", error=type(e).__name__)
      return
    if status["state"] in ("needs_login", "stopped"):
      key = AUTHKEY_FILE.read_text().strip() if AUTHKEY_FILE.exists() else ""
      key_sha = hashlib.sha256(key.encode()).hexdigest() if key else ""
      refused = read_status().get("refused_key_sha", "")
      if key and key_sha == refused:  # refused before: wait for the user to save another key
        key = ""
      args = ["up", f"--hostname={hostname()}", "--accept-dns=false", "--timeout=60s"]
      if key:
        # tailscale reads the key from the file: never on the command line, which proclogd records into every rlog
        args.append(f"--auth-key=file:{AUTHKEY_FILE}")
      elif status["state"] == "needs_login":
        write_status("needs_login", **({"refused_key_sha": refused, "error": "the saved key was refused: save a new one"}
                                       if refused and AUTHKEY_FILE.exists() else {}))
        return
      result = cli(*args, run=self.run, timeout=90)
      if result.returncode == 0:
        # the key stays saved for a later login; the login itself lives in tailscaled.state
        status = parse_status(cli("status", "--json", run=self.run, timeout=20).stdout or "{}")
      else:
        error = (result.stderr or result.stdout or "").strip().splitlines()
        write_status("needs_login", refused_key_sha=key_sha,
                     error=(error[-1] if error else "login failed")[:160].replace(key or "\0", "<key>"))
        return
    write_status(**status, key_saved=AUTHKEY_FILE.exists())


def main():
  manager = Manager()

  def stop(signum, frame):
    manager.stop_daemon()
    sys.exit(0)
  signal.signal(signal.SIGTERM, stop)
  signal.signal(signal.SIGINT, stop)
  while True:
    try:
      manager.step(time.monotonic())
    except Exception as e:
      write_status("error", error=f"{type(e).__name__}: {str(e)[:120]}")
    time.sleep(CHECK_S)


if __name__ == "__main__":
  main()
