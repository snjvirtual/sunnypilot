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

check() {
  local ok=1
  echo "== build tools"
  for tool in clang clang++ scons capnp capnpc-c++ git python3; do
    if command -v "$tool" >/dev/null 2>&1; then echo "  $tool: $(command -v "$tool")"; else echo "  $tool: MISSING"; ok=0; fi
  done
  python3 -c "import SCons" 2>/dev/null && echo "  python SCons: yes" || { echo "  python SCons: MISSING"; ok=0; }
  echo "== libraries the logger links (headers)"
  for h in /usr/include/zstd.h /usr/include/zmq.h /usr/include/capnp/message.h /usr/include/libavcodec/avcodec.h \
           /usr/include/libyuv.h; do
    if [ -e "$h" ]; then echo "  $h: yes"; else echo "  $h: MISSING"; ok=0; fi
  done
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
  scons -j"$JOBS" openpilot/cereal/services.h "${targets[@]}"
  echo "== built"
  for t in "${targets[@]}"; do
    ls -la "$t"
    sha256sum "$t"
  done
  if printf '%s\n' "${targets[@]}" | grep -q loggerd; then
    echo "== services the new logger knows (from services.py)"
    python3 - <<'EOF'
import re, subprocess
names = re.findall(r'^\s*"(\w+)":\s*\(', open("openpilot/cereal/services.py").read(), re.M)
blob = subprocess.run(["strings", "-a", "openpilot/system/loggerd/loggerd"], capture_output=True, text=True).stdout.split()
known = set(blob)
missing = [n for n in names if n not in known]
print(f"  {len(names) - len(missing)} of {len(names)} services in the binary; missing: {missing or 'none'}")
EOF
  fi
}

case "${1:-check}" in
  check) check ;;
  build) shift; build "$@" ;;
  *) echo "usage: $0 check | build [targets...]"; exit 2 ;;
esac
