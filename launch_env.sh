#!/usr/bin/env bash

export OMP_NUM_THREADS=1
export MKL_NUM_THREADS=1
export NUMEXPR_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export VECLIB_MAXIMUM_THREADS=1

# snjvirtual/sunnypilot C3XL: the C3XL boots Mr-One's AGNOS (AGNOS 12.x abl, custom xbl, StarPilot's kernel with the
# comma three's device tree, a system image with 20.6 userspace and its faster boot script). Upstream's and sunnypilot's
# own images don't boot on this board: agnos.json here is Mr-One's, so the updater never flashes theirs onto it.
if [ -z "$AGNOS_VERSION" ]; then
  export AGNOS_VERSION="20.6.3"
fi

# The C3XL (a comma-three-class board: no cabin camera, no modem, no amplifier/speaker, no RTC battery) identifies
# as "comma tici". launch_chffrplus.sh presents it to openpilot as a comma 3X ("tizi", same SoC and road cameras);
# C3XL=1 tells the C3XL layer which hardware is really there.
if grep -qa "comma tici" /sys/firmware/devicetree/base/model 2>/dev/null || [ -f /data/c3xl/board ]; then
  export C3XL=1
  # no cabin camera: probing it floods the kernel with CAM-HFI/CAM-SYNC errors and starves modeld (camerad hw.h)
  export DISABLE_DRIVER=1
  # Mr-One set 30 for the C3XL panel (~31.6 Hz). snjvirtual: 20, upstream's comma 3X rate: the UI was the biggest CPU user
  # (~80% of a core on the Dec drives, its core at 100% at peaks), and 20 saves about a third of that
  export FPS=20
fi

export STAGING_ROOT="/data/safe_staging"

# --- system time (the C3XL has no battery-backed RTC) ---
# A cold boot restores a stale clock, far earlier than TLS certificates allow: start from a known-recent date, then
# from the last trusted time timed saved (off only by how long the device was unpowered). Neither is told to the GPS
# as accurate (pigeond waits for NTP or a GPS fix: common/time_helpers.system_time_trusted).
if [ -n "$C3XL" ]; then
  if [ "$(date +%Y%m%d)" -lt 20261009 ]; then
    sudo date -s "2026-10-09 12:00:00" >/dev/null 2>&1
    printf 'seeded %s (was earlier than 2026-10-09)\n' "$(date -Is)" >> /data/time_seed.log 2>/dev/null
  fi
  LAST_TIME="$(cat /data/params_extra/LastKnownTime 2>/dev/null)"
  case "$LAST_TIME" in
    ''|*[!0-9]*) ;;
    *) if [ "$LAST_TIME" -gt "$(date +%s)" ]; then
         sudo date -s "@$LAST_TIME" >/dev/null 2>&1
         printf 'restored %s (last saved time)\n' "$(date -Is)" >> /data/time_seed.log 2>/dev/null
       fi ;;
  esac
fi
