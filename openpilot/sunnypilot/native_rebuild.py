#!/usr/bin/env python3
# ruff: noqa: TID251  (the status survives reboots: wall-clock time, not monotonic)
"""
snjvirtual/sunnypilot: rebuild the logger on the device when services.py has services the installed loggerd binary
doesn't know. This branch is prebuilt: the committed binary only logs the services it was compiled with, and the
branch has no build files. Runs offroad after an update, so no SSH is needed.

- does nothing unless the release asks (REBUILD = yes) or you run it by hand (`--force`); says so when it can't build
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
BUILT = EXTRA / "loggerd.built"  # the last binary built here, reused while the logger's sources stay the same
BUILD_DIR = Path(os.environ.get("NATIVE_BUILD_DIR", "/data/build/loggerd"))
SCONSTRUCT = "tools/c3xl_build/SConstruct"
REBUILD_FLAG = BASEDIR / "tools/c3xl_build/REBUILD"  # "yes" (first word) = this release wants the device to rebuild
SOURCES = ["openpilot/common", "openpilot/cereal", "openpilot/system/loggerd", "openpilot/sunnypilot/common",
           "msgq_repo", SCONSTRUCT]
TARGETS = ["openpilot/cereal/services.h", "openpilot/system/loggerd/loggerd"]
BUILD_TIMEOUT_S = 45 * 60
JOBS = os.environ.get("NATIVE_REBUILD_JOBS", "2")  # gentle: the device stays usable offroad
RETRY_FAILED_S = 24 * 3600
VENDORED = ("capnproto", "ffmpeg", "json11", "zstd")


def rebuild_requested() -> bool:
  """The release asked for a rebuild: first word of tools/c3xl_build/REBUILD is "yes" (absent/anything else: no)."""
  try:
    words = REBUILD_FLAG.read_text().split()
  except OSError:
    return False
  return bool(words) and words[0].lower() == "yes"


def head_sha() -> str:
  try:
    return subprocess.run(["git", "-C", str(BASEDIR), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
  except (OSError, subprocess.CalledProcessError):
    return ""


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


def needs_rebuild(requested: bool | None = None) -> tuple[bool, list[str]]:
  """(build now?, services the installed logger lacks). Builds only when the release asks, once per update."""
  missing = missing_services()
  if not (rebuild_requested() if requested is None else requested):
    return False, missing
  status = read_status()
  head = head_sha()
  if status.get("state") == "rebuilt" and status.get("built_head") == head:
    return False, missing  # already rebuilt for this update
  # a build that failed for this update: try again a day later, not at every start
  if status.get("state") == "failed" and status.get("services_sha") == sha256(SERVICES_PY) \
     and status.get("built_head") == head and time.time() - float(status.get("time", 0)) < RETRY_FAILED_S:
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


def sources_key() -> str:
  """What the logger is built from, as git sees it in the installed commit (the trees of SOURCES): equal keys, equal binary."""
  ids = []
  for path in SOURCES:
    try:
      ids.append(subprocess.run(["git", "-C", str(BASEDIR), "rev-parse", f"HEAD:{path}"], capture_output=True, text=True,
                                check=True).stdout.strip())
    except (OSError, subprocess.CalledProcessError):
      return ""
  return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def reuse_built(key: str) -> bool:
  """An update brings the shipped logger back; when the sources are the ones the last build here used, that build is installed
  again (a copy, not a build: no compiler running beside the UI and the camera right after an update)."""
  status = read_status()
  if not key or status.get("sources_key") != key or not BUILT.exists() or missing_services(BUILT):
    return False
  install(BUILT)
  write_status("rebuilt", binary_sha=sha256(LOGGERD), services=len(service_names()), backup=str(BACKUP), built_head=head_sha(),
               sources_key=key, reused=True)
  return True


def rebuild(run=subprocess.Popen, export=export_sources) -> bool:
  """One build; True when a new binary that knows every service is installed."""
  key = sources_key()
  if reuse_built(key):
    return True
  missing_before = missing_services()
  write_status("building", missing_before=missing_before)
  try:
    export()
  except (OSError, subprocess.CalledProcessError) as e:
    write_status("failed", reason=f"could not export sources: {e}", still_missing=missing_before, built_head=head_sha())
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
    try:
      shutil.copy2(built, BUILT)
    except OSError:
      key = ""  # not kept: the next update builds again
    write_status("rebuilt", binary_sha=sha256(LOGGERD), services=len(service_names()), backup=str(BACKUP),
                 built_head=head_sha(), sources_key=key)
    return True
  write_status("failed", returncode=proc.returncode, still_missing=still_missing, built_head=head_sha(),
               log_tail=(output or "")[-1500:])
  return False


def main():
  if "--restore" in sys.argv:
    print("restored" if restore_backup() else f"no backup at {BACKUP}")
    return
  if "--check" in sys.argv:
    print(json.dumps({"rebuild_requested": rebuild_requested(), "missing_services": missing_services(),
                      "missing_tools": tools_missing(), "status": read_status()}))
    return
  from openpilot.common.swaglog import cloudlog
  force = "--force" in sys.argv
  needed, missing = needs_rebuild()
  if force:
    needed = True
  if not needed:
    if not rebuild_requested():
      write_status("prebuilt", missing_services=missing,
                   note="the logger shipped in this release is used; set tools/c3xl_build/REBUILD to yes to rebuild")
    elif not missing:
      write_status("up_to_date", services=len(service_names()))
  else:
    absent = tools_missing()
    if absent:
      write_status("no_compiler", missing_services=missing, missing_tools=absent, built_head=head_sha())
      cloudlog.warning(f"native_rebuild: rebuild requested, but {absent} not on this device")
    else:
      cloudlog.warning(f"native_rebuild: rebuilding loggerd (missing {missing or 'nothing: requested'})")
      ok = rebuild()
      cloudlog.warning(f"native_rebuild: {'loggerd rebuilt' if ok else 'build failed, old loggerd kept'}")
  if force or "--once" in sys.argv:
    print(json.dumps(read_status()))
    return
  while True:  # the manager restarts exited processes: stay idle until the next start
    time.sleep(3600)


if __name__ == "__main__":
  main()
