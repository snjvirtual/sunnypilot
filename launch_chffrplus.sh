#!/usr/bin/env bash

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null && pwd )"

source "$DIR/launch_env.sh"

function c3xl_identity {
  # snjvirtual/sunnypilot C3XL: the board's devicetree says "comma tici", a device upstream no longer runs (its
  # native programs assert the name is tizi or mici). The C3XL has the comma 3X's SoC, road cameras and SPI panda
  # class, so it is presented as one: the model file is bind-mounted over with "comma tizi". What the board really
  # lacks (cabin camera, modem, speaker) is handled by C3XL=1 (launch_env.sh). Until reboot; /data/c3xl/board
  # remembers the board for later launches.
  [ -n "$C3XL" ] || return 0
  mkdir -p /data/c3xl
  touch /data/c3xl/board
  if grep -qa "comma tici" /sys/firmware/devicetree/base/model 2>/dev/null; then
    printf 'comma tizi\0' > /data/c3xl/model
    if ! sudo mount --bind /data/c3xl/model /sys/firmware/devicetree/base/model; then
      echo "C3XL: could not present the board as tizi; openpilot's native programs will refuse to start" >&2
    fi
  fi
}

function c3xl_trial {
  # snjvirtual C3XL: a trial install (tools/c3xl_trial.sh) goes back to the previous install by itself when it doesn't
  # come up: on the 4th boot without success, or 10 minutes into a boot without success, but never during a drive (openpilot/sunnypilot/c3xl/
  # trial.py writes the success mark). The revert script lives outside /data/openpilot, so it works whatever is broken here.
  local T=/data/c3xl/trial
  [ -f "$T/active" ] && [ -x /data/c3xl/revert_to_backup.sh ] || return 0
  local boots
  boots=$(cat "$T/boots" 2>/dev/null || echo 0)
  case "$boots" in ''|*[!0-9]*) boots=0 ;; esac
  boots=$((boots + 1))
  echo "$boots" > "$T/boots"
  if [ -f "$T/agnos" ] && [ "$(< /VERSION)" != "$AGNOS_VERSION" ]; then
    # the trial came with a new AGNOS, but the bootloader is back on the old slot: the new one didn't boot
    echo "C3XL trial: AGNOS $AGNOS_VERSION did not boot (this is $(< /VERSION)), going back to the previous install" | tee -a /data/c3xl/trial.log
    /data/c3xl/revert_to_backup.sh && sleep infinity  # until the reboot: nothing below may run with the folders swapped
  fi
  if [ "$boots" -gt 3 ]; then
    echo "C3XL trial: no success in 3 boots, going back to the previous install" | tee -a /data/c3xl/trial.log
    /data/c3xl/revert_to_backup.sh && sleep infinity  # until the reboot: nothing below may run with the folders swapped
  fi
  rm -f /data/params/d/IsOffroad  # the manager writes it when it starts: a "0" of the last drive must not stop the way back below
  ( sleep 600
    # never reboot during a drive: wait until the car is off
    while [ -f "$T/active" ] && [ "$(cat /data/params/d/IsOffroad 2>/dev/null)" = "0" ]; do sleep 10; done
    if [ -f "$T/active" ]; then
      echo "C3XL trial: no success 10 min into boot $boots, going back to the previous install" >> /data/c3xl/trial.log
      /data/c3xl/revert_to_backup.sh
    fi ) > /dev/null 2>&1 &
}

function agnos_init {
  # TODO: move this to agnos
  sudo rm -f /data/etc/NetworkManager/system-connections/*.nmmeta
  rm -f /data/scons_cache/config.lock

  # set success flag for current boot slot
  sudo abctl --set_success

  if [ -n "$C3XL" ]; then
    # as Mr-One's launch script: AGNOS sets these itself, but not always before we are here
    sudo chgrp gpu /dev/adsprpc-smd /dev/ion /dev/kgsl-3d0
    sudo chmod 660 /dev/adsprpc-smd /dev/ion /dev/kgsl-3d0
  fi

  # Check if AGNOS update is required
  if [ "$(< /VERSION)" != "$AGNOS_VERSION" ]; then
    AGNOS_PY="$DIR/openpilot/common/hardware/comma/agnos.py"
    MANIFEST="$DIR/openpilot/system/hardware/comma/agnos.json"
    if "$AGNOS_PY" --verify "$MANIFEST"; then
      sudo reboot
    fi
    if ! python3 -c 'import pyray' >/dev/null 2>&1; then
      # Mr-One: old AGNOS images may not have pyray. The GUI updater only wraps the headless agnos.py flasher,
      # so use the flasher directly
      while true; do
        "$AGNOS_PY" --swap "$MANIFEST" && sudo reboot
        sleep 5
      done
    else
      while true; do
        "$DIR/openpilot/common/hardware/comma/updater" "$AGNOS_PY" "$MANIFEST"
      done
    fi
  fi
}

function c3xl_boot_time {
  # snjvirtual C3XL: the first line of this boot in the boot time log (openpilot/sunnypilot/c3xl/boot_times.py), kept to 500 lines
  [ -n "$C3XL" ] || return 0
  local log=/data/c3xl/boot_times.log
  mkdir -p /data/c3xl
  [ -f "$log" ] && tail -n 499 "$log" > "$log.tmp" && mv "$log.tmp" "$log"
  echo "$(head -c 8 /proc/sys/kernel/random/boot_id) $(< /VERSION) launch $(cut -d' ' -f1 /proc/uptime)" >> "$log"
}

function launch {
  c3xl_boot_time

  # Remove orphaned git lock if it exists on boot
  [ -f "$DIR/.git/index.lock" ] && rm -f "$DIR/.git/index.lock"

  # Check to see if there's a valid overlay-based update available. Conditions
  # are as follows:
  #
  # 1. The DIR init file has to exist, with a newer modtime than anything in
  #    the DIR Git repo. This checks for local development work or the user
  #    switching branches/forks, which should not be overwritten.
  # 2. The FINALIZED consistent file has to exist, indicating there's an update
  #    that completed successfully and synced to disk.

  if [ -f "${DIR}/.overlay_init" ]; then
    find "${DIR}/.git" -newer "${DIR}/.overlay_init" | grep -q '.' 2> /dev/null
    if [ $? -eq 0 ]; then
      echo "${DIR} has been modified, skipping overlay update installation"
    else
      if [ -f "${STAGING_ROOT}/finalized/.overlay_consistent" ]; then
        if [ ! -d /data/safe_staging/old_openpilot ]; then
          echo "Valid overlay update found, installing"
          LAUNCHER_LOCATION="${BASH_SOURCE[0]}"

          mv "$DIR" /data/safe_staging/old_openpilot
          mv "${STAGING_ROOT}/finalized" "$DIR"
          cd "$DIR"
          # releases before the openpilot/ move can't swap AGNOS on newer AGNOS, use ours
          [ ! -L system/hardware/tici/agnos.json ] && /data/safe_staging/old_openpilot/openpilot/common/hardware/comma/agnos.py --verify system/hardware/tici/agnos.json && sudo reboot

          echo "Restarting launch script ${LAUNCHER_LOCATION}"
          unset AGNOS_VERSION
          exec "${LAUNCHER_LOCATION}"
        else
          echo "openpilot backup found, not updating"
          # TODO: restore backup? This means the updater didn't start after swapping
        fi
      fi
    fi
  fi

  # handle pythonpath
  ln -sfn "$(pwd)" /data/pythonpath
  export PYTHONPATH="$PWD"
  # C3XL: packages newer than Mr-One's AGNOS has, installed by openpilot/sunnypilot/c3xl/pydeps.py (ahead of the system's)
  if [ -n "$C3XL" ] && [ -d /data/c3xl/pydeps ]; then
    export PYTHONPATH="$PWD:/data/c3xl/pydeps"
  fi

  # submodule package symlinks for PYTHONPATH imports on device.
  # on PC these come from editable installs via pyproject.toml / uv.
  ln -sfn msgq_repo/msgq msgq
  ln -sfn opendbc_repo/opendbc opendbc
  ln -sfn rednose_repo/rednose rednose
  ln -sfn teleoprtc_repo/teleoprtc teleoprtc
  ln -sfn tinygrad_repo/tinygrad tinygrad
  # Jetlink (big models on a computer on the USB port); with the link on, cut the comma's draw from the USB-C port at boot
  ln -sfn jetlink_repo/jetlink jetlink
  if [ -f /AGNOS ] && [ -f jetlink/comma/jetlink-root.sh ]; then
    sudo -n bash jetlink/comma/jetlink-root.sh boot /data/params/d/JetlinkLink &
  fi

  # hardware specific init
  if [ -f /AGNOS ]; then
    c3xl_trial
    c3xl_identity
    agnos_init
  fi

  # write tmux scrollback to a file
  tmux capture-pane -pq -S-1000 > /tmp/launch_log

  # start manager
  cd openpilot/system/manager
  if [ ! -f "$DIR/prebuilt" ]; then
    ./build.py
  fi
  ./manager.py

  # if broken, keep on screen error
  while true; do sleep 1; done
}

launch
