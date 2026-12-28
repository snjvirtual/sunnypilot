#!/usr/bin/env python3
"""
snjvirtual/sunnypilot C3XL: Python packages this branch expects vs what Mr-One's AGNOS has.

Upstream sunnypilot is made for its own AGNOS, whose Python environment (/usr/local/venv) is newer than Mr-One's. The C3XL
keeps his (his kernel and bootloaders for this board), so packages that changed are installed separately, into
/data/c3xl/pydeps, which launch_chffrplus.sh puts ahead of the system ones on PYTHONPATH. The set is the same for his 20.2 and
20.6.3 (both Python 3.12, same versions of these). AGNOS itself isn't changed,
and deleting the folder undoes it.

    python -m openpilot.sunnypilot.c3xl.pydeps check      # read-only: what differs from uv.lock
    python -m openpilot.sunnypilot.c3xl.pydeps install    # runtime packages that differ, into /data/c3xl/pydeps
"""
import importlib.metadata as md
import os
import subprocess
import sys
import tomllib
from pathlib import Path

BASEDIR = Path(__file__).resolve().parents[3]
TARGET = Path(os.environ.get("C3XL_PYDEPS", "/data/c3xl/pydeps"))
# used by processes that run in a car; the rest of uv.lock is development tooling (docs, type checkers, tests)
RUNTIME = ("comma-deps-raylib", "huggingface-hub", "hf-xet", "filelock", "fsspec", "pyzmq", "anyio", "pyyaml",
           "markupsafe", "click", "truststore", "httpx2", "httpcore2")


def locked(lock: Path | None = None) -> dict[str, str]:
  data = tomllib.loads((lock or BASEDIR / "uv.lock").read_text())
  return {p["name"]: p["version"] for p in data["package"] if "version" in p}


def installed(name: str) -> str | None:
  try:
    return md.version(name)
  except md.PackageNotFoundError:
    return None


def differences(lock: dict[str, str], have=installed) -> list[tuple[str, str | None, str]]:
  """(name, installed or None, locked) for runtime packages whose installed version isn't the locked one."""
  return [(n, have(n), lock[n]) for n in RUNTIME if n in lock and have(n) != lock[n]]


def install(diffs) -> int:
  if not diffs:
    print("nothing to install")
    return 0
  TARGET.mkdir(parents=True, exist_ok=True)
  reqs = [f"{n}=={v}" for n, _, v in diffs]
  # --no-deps: only what's listed; the rest stays the system's
  cmd = [sys.executable, "-m", "pip", "install", "--no-deps", "--upgrade", "--target", str(TARGET), *reqs]
  print(" ".join(cmd))
  return subprocess.call(cmd)


def main() -> int:
  cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
  diffs = differences(locked())
  for n, have, want in diffs:
    print(f"  {n}: installed {have or 'missing'}, branch expects {want}")
  if cmd == "check":
    print(f"{len(diffs)} runtime package(s) differ" + (f" (install with: {sys.argv[0]} install)" if diffs else ""))
    return 0
  if cmd == "install":
    return install(diffs)
  print(__doc__)
  return 2


if __name__ == "__main__":
  sys.exit(main())
