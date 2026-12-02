#!/usr/bin/env python3
"""
snjvirtual/sunnypilot: rebuild the logger on the device when services.py has services the installed loggerd binary
doesn't know (this branch is prebuilt: the committed binary only logs the services it was compiled with). Runs offroad
after an update; no SSH needed.

- does nothing when the binary already knows every service in services.py, or the device has no compiler (says so)
- backs up the working binary, builds in place (scons: services.h from services.py, then loggerd), checks the new
  binary names every service, else restores the backup
- the build runs only offroad: going onroad stops it and the backup is put back; a build killed outright is
  undone at the next start. loggerd isn't started while a build is in progress (process_config.logging)
Status: /data/params_extra/NativeRebuild.json (shown by tools/c3xl_nav_diag.py).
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
LOCK_FILE = EXTRA / "NativeRebuild.building"    # present while a build may have touched the binary
BACKUP = EXTRA / "loggerd.backup"
TARGETS = ["openpilot/cereal/services.h", "openpilot/system/loggerd/loggerd"]
BUILD_TIMEOUT_S = 45 * 60
JOBS = os.environ.get("NATIVE_REBUILD_JOBS", "2")  # gentle: the device stays usable offroad
RETRY_FAILED_S = 24 * 3600


def building() -> bool:
  """True while a build may have left the logger binary incomplete (process_config keeps loggerd from starting)."""
  return LOCK_FILE.exists()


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
  # 8-character names ("carState") are kept as one 8-byte constant without the NUL: look for the bytes themselves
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


def restore_backup() -> bool:
  """Put the backed-up binary back after an unfinished or failed build."""
  if BACKUP.exists():
    tmp = LOGGERD.with_suffix(".restore")
    shutil.copy2(BACKUP, tmp)
    os.replace(tmp, LOGGERD)
  LOCK_FILE.unlink(missing_ok=True)
  return True


VENDORED = ("capnproto", "zstd", "zeromq", "ffmpeg", "eigen", "json11", "acados")


def capnp_bin_dir() -> str:
  try:
    import capnproto
    return str(capnproto.BIN_DIR)
  except Exception:
    return ""


def tools_missing() -> list[str]:
  """What the build needs: clang++, scons and the vendored dependencies are python packages of openpilot's own
  environment (this process runs in it), not system headers."""
  import importlib
  missing = [] if shutil.which("clang++") else ["clang++"]
  for name in ("SCons", *VENDORED):
    try:
      importlib.import_module(name)
    except Exception:
      missing.append(name)
  if not os.path.exists(os.path.join(capnp_bin_dir(), "capnpc-c++")):
    missing.append("capnpc-c++")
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


def rebuild(run=subprocess.Popen) -> bool:
  """One build; True when the new binary knows every service."""
  shutil.copy2(LOGGERD, BACKUP)
  LOCK_FILE.write_text(str(os.getpid()))
  write_status("building", missing_before=missing_services())
  env = dict(os.environ)  # capnpc and its plugin from comma-deps-capnproto, then this python's own bin dir
  env["PATH"] = os.pathsep.join(p for p in (capnp_bin_dir(), os.path.dirname(sys.executable), env.get("PATH", "")) if p)
  proc = run(["nice", "-n", "15", sys.executable, "-m", "SCons", f"-j{JOBS}", *TARGETS], cwd=BASEDIR, env=env,
             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

  def stop(signum, frame):  # going onroad: the manager stops this process
    proc.kill()
    restore_backup()
    write_status("stopped", reason="went onroad: the old logger is back; retried when parked")
    sys.exit(0)
  signal.signal(signal.SIGTERM, stop)
  signal.signal(signal.SIGINT, stop)
  try:
    output, _ = proc.communicate(timeout=BUILD_TIMEOUT_S)
  except subprocess.TimeoutExpired:
    proc.kill()
    output = "timed out"
  still_missing = missing_services()
  if proc.returncode == 0 and not still_missing:
    LOCK_FILE.unlink(missing_ok=True)
    write_status("rebuilt", binary_sha=sha256(LOGGERD), services=len(service_names()))
    return True
  restore_backup()
  write_status("failed", returncode=proc.returncode, still_missing=still_missing, log_tail=(output or "")[-1500:])
  return False


def main():
  from openpilot.common.swaglog import cloudlog
  if building():  # killed during a build last time: undo first
    restore_backup()
    cloudlog.warning("native_rebuild: unfinished build undone, previous loggerd restored")
  needed, missing = needs_rebuild()
  if not needed:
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
  while True:  # the manager restarts exited processes: stay idle until the next start
    time.sleep(3600)


if __name__ == "__main__":
  main()
