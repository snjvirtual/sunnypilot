#!/usr/bin/env bash
# snjvirtual/sunnypilot: rebuild native (C++) programs of this prebuilt branch on the device itself, in a separate build
# folder (the running /data/openpilot is not touched). Use it when services.py gains services (the prebuilt loggerd
# only logs the services it was compiled with) or a native source changes. The built binaries are then committed to
# the branch (they are prebuilt: the device doesn't run scons at boot).
#
#   bash build_native_on_device.sh check                 # can this device build? (read-only)
#   bash build_native_on_device.sh build [targets...]    # default target: the logger
#
# Env: BRANCH (default c3xl-dev-vision), REPO (default https://github.com/snjvirtual/sunnypilot.git),
#      BUILD_DIR (default /data/build/sunnypilot), JOBS (default 4)
set -euo pipefail

BRANCH="${BRANCH:-c3xl-dev-vision}"
REPO="${REPO:-https://github.com/snjvirtual/sunnypilot.git}"
BUILD_DIR="${BUILD_DIR:-/data/build/sunnypilot}"
JOBS="${JOBS:-4}"
DEFAULT_TARGETS=(openpilot/system/loggerd/loggerd)

# openpilot's own Python environment: scons, capnpc and the vendored headers/libraries (comma-deps-capnproto, -zstd,
# -zeromq, -ffmpeg, eigen, json11, acados) are installed there, not in /usr/include. An SSH shell doesn't have it on PATH.
find_python() {
  local pid exe
  for pid in $(pgrep -f "manager.py" 2>/dev/null); do
    exe="$(readlink -f "/proc/$pid/exe" 2>/dev/null || true)"
    if [ -n "$exe" ] && "$exe" -c "import capnproto" 2>/dev/null; then echo "$exe"; return; fi
  done
  for exe in /usr/local/venv/bin/python3 /usr/local/venv/bin/python /data/openpilot/.venv/bin/python3 "$(command -v python3)"; do
    if [ -x "$exe" ] && "$exe" -c "import capnproto" 2>/dev/null; then echo "$exe"; return; fi
  done
  command -v python3
}
PY="$(find_python)"
export PATH="$(dirname "$PY"):$PATH"

check() {
  local ok=1
  echo "== openpilot python: $PY"
  echo "== build tools"
  for tool in clang clang++ git; do
    if command -v "$tool" >/dev/null 2>&1; then echo "  $tool: $(command -v "$tool")"; else echo "  $tool: MISSING"; ok=0; fi
  done
  "$PY" -c "import SCons" 2>/dev/null && echo "  scons (python SCons): yes" || { echo "  scons (python SCons): MISSING"; ok=0; }
  echo "== vendored dependencies (python packages with headers and libraries)"
  if ! "$PY" - <<'PYEOF'
import importlib, os, sys
bad = 0
for name in ("capnproto", "zstd", "zeromq", "ffmpeg", "eigen", "json11", "acados", "ncurses"):
  try:
    m = importlib.import_module(name)
    inc = getattr(m, "INCLUDE_DIR", "")
    print(f"  {name}: yes ({'headers ok' if inc and os.path.isdir(inc) else 'no include dir'})")
    bad += 0 if inc and os.path.isdir(inc) else 1
  except Exception as e:
    print(f"  {name}: MISSING ({type(e).__name__})")
    bad += 1
import capnproto
capnpc = os.path.join(getattr(capnproto, "BIN_DIR", ""), "capnpc-c++")
print(f"  capnpc-c++: {'yes' if os.path.exists(capnpc) else 'MISSING'}")
sys.exit(1 if bad or not os.path.exists(capnpc) else 0)
PYEOF
  then ok=0; fi
  echo "== space"
  df -h /data | tail -1
  if [ "$ok" = 1 ]; then echo "RESULT: this device can build"; else echo "RESULT: something is missing (above)"; fi
}

build() {
  local targets=("$@")
  [ ${#targets[@]} -eq 0 ] && targets=("${DEFAULT_TARGETS[@]}")
  mkdir -p "$(dirname "$BUILD_DIR")"
  if [ -d "$BUILD_DIR/.git" ]; then
    git -C "$BUILD_DIR" fetch --depth 1 origin "$BRANCH"
    git -C "$BUILD_DIR" reset --hard FETCH_HEAD
    git -C "$BUILD_DIR" clean -fdq -e '*.o' -e '*.os' -e '*.a'   # keep objects: faster rebuilds
  else
    git clone --depth 1 --branch "$BRANCH" "$REPO" "$BUILD_DIR"
  fi
  cd "$BUILD_DIR"
  echo "== building at $(git rev-parse --short HEAD): ${targets[*]}"
  # services.h comes from services.py (cereal/SConscript): rebuilt first so every service in services.py is known
  CAPNP_BIN="$("$PY" -c "import capnproto; print(capnproto.BIN_DIR)")"
  PATH="$CAPNP_BIN:$PATH" "$PY" -m SCons -j"$JOBS" openpilot/cereal/services.h "${targets[@]}"
  echo "== built"
  for t in "${targets[@]}"; do
    ls -la "$t"
    sha256sum "$t"
  done
  if printf '%s\n' "${targets[@]}" | grep -q loggerd; then
    echo "== services the new logger knows (from services.py)"
    "$PY" - <<'EOF'
import re
names = re.findall(r'^\s*"(\w+)":\s*\(', open("openpilot/cereal/services.py").read(), re.M)
data = open("openpilot/system/loggerd/loggerd", "rb").read()

missing = [n for n in names if n.encode() not in data]  # names may be merged or raw 8-byte constants
print(f"  {len(names) - len(missing)} of {len(names)} services in the binary; missing: {missing or 'none'}")
EOF
  fi
}

case "${1:-check}" in
  check) check ;;
  build) shift; build "$@" ;;
  *) echo "usage: $0 check | build [targets...]"; exit 2 ;;
esac
