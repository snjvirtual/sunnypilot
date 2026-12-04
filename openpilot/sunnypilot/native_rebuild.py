#!/usr/bin/env python3
# ruff: noqa: TID251  (the status survives reboots: wall-clock time, not monotonic)
"""
snjvirtual/sunnypilot: rebuild the logger on the device when services.py has services the installed loggerd binary
doesn't know. This branch is prebuilt: the committed binary only logs the services it was compiled with, and the
branch has no build files. Runs offroad after an update, so no SSH is needed.

- does nothing when the binary already knows every service in services.py, or the device can't build (says so)
- builds in a separate folder (BUILD_DIR), never in the running install: the five source folders loggerd needs are
  exported from the installed commit (git archive) and built with tools/c3xl_build/SConstruct
- installs the new binary only when it names every service: the old one is backed up first, and the swap is a single
  atomic rename, so loggerd never sees a half-written file
- the build runs only offroad: going onroad stops it and nothing in the install has changed. A failed build is
  retried a day later (or as soon as services.py changes)
- `git reset --hard` (an update) brings the prebuilt binary back; the next offroad start rebuilds (incrementally)
Status: /data/params_extra/NativeRebuild.json. Undo: python -m openpilot.sunnypilot.native_rebuild --restore
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

BASEDIR = Path(__file__).resolve().parents[2]
SERVICES_PY = BASEDIR / "openpilot/cereal/services.py"
LOGGERD = BASEDIR / "openpilot/system/loggerd/loggerd"
EXTRA = Path(os.environ.get("PARAMS_EXTRA_DIR", "/data/params_extra"))
STATUS_FILE = EXTRA / "NativeRebuild.json"
BACKUP = EXTRA / "loggerd.backup"
BUILD_DIR = Path(os.environ.get("NATIVE_BUILD_DIR", "/data/build/loggerd"))
SCONSTRUCT = "tools/c3xl_build/SConstruct"
SOURCES = ["openpilot/common", "openpilot/cereal", "openpilot/system/loggerd", "openpilot/sunnypilot/common",
           "msgq_repo", SCONSTRUCT]
TARGETS = ["openpilot/cereal/services.h", "openpilot/system/loggerd/loggerd"]
BUILD_TIMEOUT_S = 45 * 60
JOBS = os.environ.get("NATIVE_REBUILD_JOBS", "2")  # gentle: the device stays usable offroad
RETRY_FAILED_S = 24 * 3600
VENDORED = ("capnproto", "ffmpeg", "json11", "zstd")


def service_names(path: Path | None = None) -> list[str]:
  return re.findall(r'^\s*"(\w+)":\s*\(', (path or SERVICES_PY).read_text(), re.M)


def missing_services(binary: Path | None = None, services: Path | None = None) -> list[str]:
  """Services of services.py whose name isn't anywhere in the binary (its compiled-in service table: names as strings,
  some merged into longer ones, "can" in "sendcan", some as raw 8-byte constants)."""
  binary, services = binary or LOGGERD, services or SERVICES_PY
  try:
    data = binary.read_bytes()
  except OSError:
    return service_names(services)
  return [n for n in service_names(services) if n.encode() not in data]


def sha256(path: Path) -> str:
  try:
    return hashlib.sha256(path.read_bytes()).hexdigest()
  except OSError:
    return ""


def write_status(state: str, **extra) -> None:
  try:
    EXTRA.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "time": time.time(), "services_sha": sha256(SERVICES_PY), **extra}))
    os.replace(tmp, STATUS_FILE)
  except OSError:
    pass


def read_status() -> dict:
  try:
    return json.loads(STATUS_FILE.read_text())
  except (OSError, ValueError):
    return {}


def install(binary: Path) -> None:
  """Back up the installed logger, then swap the new one in with one rename (same folder, same filesystem)."""
  EXTRA.mkdir(parents=True, exist_ok=True)
  shutil.copy2(LOGGERD, BACKUP)
  tmp = LOGGERD.with_name(".loggerd.new")
  shutil.copy2(binary, tmp)
  os.chmod(tmp, 0o755)
  os.replace(tmp, LOGGERD)


def restore_backup() -> bool:
  """Put the logger that was installed before the last rebuild back."""
  if not BACKUP.exists():
    return False
  tmp = LOGGERD.with_name(".loggerd.restore")
  shutil.copy2(BACKUP, tmp)
  os.replace(tmp, LOGGERD)
  write_status("restored", binary_sha=sha256(LOGGERD))
  return True


def capnp_bin_dir() -> str:
  try:
    import capnproto
    return str(capnproto.BIN_DIR)
  except Exception:
    return ""


def tools_missing() -> list[str]:
  """What the build needs: clang++, git and tar from the system; scons and the vendored dependencies are python
  packages of openpilot's own environment (this process runs in it), not system headers."""
  import importlib
  missing = [t for t in ("clang", "clang++", "git", "tar") if not shutil.which(t)]
  for name in ("SCons", *VENDORED):
    try:
      importlib.import_module(name)
    except Exception:
      missing.append(name)
  if not os.path.exists(os.path.join(capnp_bin_dir(), "capnp")):
    missing.append("capnp")
  return missing


def needs_rebuild() -> tuple[bool, list[str]]:
  missing = missing_services()
  if not missing:
    return False, []
  status = read_status()
  # a build that failed for these same services: try again a day later, not at every start
  if status.get("state") == "failed" and status.get("services_sha") == sha256(SERVICES_PY) \
     and time.time() - float(status.get("time", 0)) < RETRY_FAILED_S:
    return False, missing
  return True, missing


def build_env() -> dict:
  env = dict(os.environ)  # capnp from comma-deps-capnproto, then this python's own bin dir (python3, scons)
  env["PATH"] = os.pathsep.join(p for p in (capnp_bin_dir(), os.path.dirname(sys.executable), env.get("PATH", "")) if p)
  return env


def export_sources() -> None:
  """The installed commit's sources loggerd needs, into BUILD_DIR (build objects there are kept: faster rebuilds)."""
  BUILD_DIR.mkdir(parents=True, exist_ok=True)
  archive = subprocess.run(["git", "-C", str(BASEDIR), "archive", "HEAD", *SOURCES], capture_output=True, check=True)
  subprocess.run(["tar", "-x", "-C", str(BUILD_DIR)], input=archive.stdout, check=True)
  shutil.copy2(BUILD_DIR / SCONSTRUCT, BUILD_DIR / "SConstruct")
  (BUILD_DIR / TARGETS[1]).unlink(missing_ok=True)  # the exported prebuilt binary: only a fresh link may pass


def rebuild(run=subprocess.Popen, export=export_sources) -> bool:
  """One build; True when a new binary that knows every service is installed."""
  missing_before = missing_services()
  write_status("building", missing_before=missing_before)
  try:
    export()
  except (OSError, subprocess.CalledProcessError) as e:
    write_status("failed", reason=f"could not export sources: {e}", still_missing=missing_before)
    return False
  proc = run(["nice", "-n", "15", sys.executable, "-m", "SCons", f"-j{JOBS}", *TARGETS], cwd=BUILD_DIR,
             env=build_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

  def stop(signum, frame):  # going onroad: the manager stops this process; the install wasn't touched
    proc.kill()
    write_status("stopped", reason="went onroad before the build finished: retried when parked")
    sys.exit(0)
  signal.signal(signal.SIGTERM, stop)
  signal.signal(signal.SIGINT, stop)
  try:
    output, _ = proc.communicate(timeout=BUILD_TIMEOUT_S)
  except subprocess.TimeoutExpired:
    proc.kill()
    output = "timed out"
  built = BUILD_DIR / TARGETS[1]
  still_missing = missing_services(built)
  if proc.returncode == 0 and built.exists() and not still_missing:
    install(built)
    write_status("rebuilt", binary_sha=sha256(LOGGERD), services=len(service_names()), backup=str(BACKUP))
    return True
  write_status("failed", returncode=proc.returncode, still_missing=still_missing, log_tail=(output or "")[-1500:])
  return False


def main():
  if "--restore" in sys.argv:
    print("restored" if restore_backup() else f"no backup at {BACKUP}")
    return
  if "--check" in sys.argv:
    print(json.dumps({"missing_services": missing_services(), "missing_tools": tools_missing(), "status": read_status()}))
    return
  from openpilot.common.swaglog import cloudlog
  force = "--force" in sys.argv
  needed, missing = needs_rebuild()
  if not (needed or (force and missing)):
    if not missing:
      write_status("up_to_date", services=len(service_names()))
  else:
    absent = tools_missing()
    if absent:
      write_status("no_compiler", missing_services=missing, missing_tools=absent)
      cloudlog.warning(f"native_rebuild: loggerd lacks {missing}, but {absent} not on this device")
    else:
      cloudlog.warning(f"native_rebuild: rebuilding loggerd for {missing}")
      ok = rebuild()
      cloudlog.warning(f"native_rebuild: {'loggerd rebuilt' if ok else 'build failed, old loggerd kept'}")
  if force or "--once" in sys.argv:
    print(json.dumps(read_status()))
    return
  while True:  # the manager restarts exited processes: stay idle until the next start
    time.sleep(3600)


if __name__ == "__main__":
  main()
