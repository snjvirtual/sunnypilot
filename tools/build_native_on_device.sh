#!/usr/bin/env bash
# snjvirtual/sunnypilot: rebuild the logger (loggerd) on the device, over SSH. The same thing native_rebuild does by
# itself offroad when a release sets tools/c3xl_build/REBUILD to yes; this runs it now (flag or not) and prints the
# result. The build happens in a separate folder
# (/data/build/loggerd); the installed binary is only replaced when the new one logs every service, after a backup.
#
#   bash tools/build_native_on_device.sh check     # services the installed logger lacks; can this device build?
#   bash tools/build_native_on_device.sh build     # build and install (needs the car parked)
#   bash tools/build_native_on_device.sh restore   # put the logger from before the last rebuild back
set -euo pipefail

BASEDIR="${BASEDIR:-/data/openpilot}"

# openpilot's own python: scons and the vendored libraries (comma-deps-capnproto, -ffmpeg, -zstd, -json11) live there.
# An SSH shell doesn't have it on PATH, so take the one the manager runs in.
find_python() {
  local pid exe
  for pid in $(pgrep -f "manager.py" 2>/dev/null); do
    exe="$(readlink -f "/proc/$pid/exe" 2>/dev/null || true)"
    if [ -n "$exe" ] && "$exe" -c "import capnproto" 2>/dev/null; then echo "$exe"; return; fi
  done
  for exe in /usr/local/venv/bin/python3 /usr/local/venv/bin/python "$BASEDIR/.venv/bin/python3"; do
    if [ -x "$exe" ] && "$exe" -c "import capnproto" 2>/dev/null; then echo "$exe"; return; fi
  done
  command -v python3
}
PY="$(find_python)"
cd "$BASEDIR"
run() { PYTHONPATH="$BASEDIR" "$PY" -m openpilot.sunnypilot.native_rebuild "$@"; }

case "${1:-check}" in
  check)   echo "python: $PY"; run --check ;;
  build)   run --force ;;
  restore) run --restore ;;
  *) echo "usage: $0 check | build | restore"; exit 2 ;;
esac
