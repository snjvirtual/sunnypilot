#!/usr/bin/env bash
# snjvirtual/sunnypilot: try the c3xl-sp-dev branch on a Comma 3XL with a guaranteed way back.
#
#   bash c3xl_trial.sh probe     # phase 0: read-only checks (stops openpilot ~10 s to read the panda, then restarts it)
#   bash c3xl_trial.sh install   # phase 1: back up the current install, switch, reboot (auto-reverts if it doesn't come up)
#   bash c3xl_trial.sh install-agnos   # the same for a branch with another AGNOS: writes it to the slot that isn't running first
#   bash c3xl_trial.sh revert    # put the backed-up install back (and its AGNOS slot) and reboot
#
# install never flashes AGNOS (it refuses unless the branch's AGNOS manifest is the one already installed). install-agnos writes only
# the slot that isn't running, checks it, and switches to it last; the running slot stays as it is, and every way back (by hand, 3 boots
# or 10 minutes without success (never during a drive), the new AGNOS not booting at all) makes it the active one again. Keep the car parked with the device on steady power while it writes.
# Neither flashes the panda (the branch's pandad only does that after /data/c3xl/allow_panda_flash is created by hand).
set -uo pipefail

BRANCH="${BRANCH:-c3xl-sp-dev}"
REPO="${REPO:-https://github.com/snjvirtual/sunnypilot.git}"
CUR=/data/openpilot
NEW=/data/openpilot.new
BACKUP=/data/openpilot.backup
C3XL=/data/c3xl
PY=/usr/local/venv/bin/python3
[ -x "$PY" ] || PY="$(command -v python3)"
LOG="$C3XL/probe.txt"

say() { echo "$*" | tee -a "$LOG"; }
fail() { say "STOP: $*"; exit 1; }

fetch_new() {
  if [ -d "$NEW/.git" ]; then
    git -C "$NEW" fetch -q --depth 1 origin "$BRANCH" && git -C "$NEW" reset -q --hard FETCH_HEAD
  else
    rm -rf "$NEW"
    git clone -q --depth 1 --branch "$BRANCH" "$REPO" "$NEW"
  fi || return 1
  (cd "$NEW" && for l in msgq:msgq_repo/msgq opendbc:opendbc_repo/opendbc rednose:rednose_repo/rednose \
                         teleoprtc:teleoprtc_repo/teleoprtc tinygrad:tinygrad_repo/tinygrad; do ln -sfn "${l#*:}" "${l%%:*}"; done)
}

# launch_env.sh reads variables that may not be set, which "set -u" above would end it for
branch_agnos() { (set +u; unset AGNOS_VERSION C3XL; . "$NEW/launch_env.sh" > /dev/null 2>&1; echo -n "$AGNOS_VERSION"); }

agnos_same() {
  local a b
  a="$(sha256sum "$CUR/openpilot/common/hardware/comma/agnos.json" 2>/dev/null | cut -c1-16)"
  [ -z "$a" ] && a="$(sha256sum "$CUR/system/hardware/tici/agnos.json" 2>/dev/null | cut -c1-16)"
  b="$(sha256sum "$NEW/openpilot/common/hardware/comma/agnos.json" | cut -c1-16)"
  say "  agnos.json current $a, branch $b"
  [ -n "$a" ] && [ "$a" = "$b" ] && [ "$(branch_agnos)" = "$(cat /VERSION)" ]
}

slot_number() { case "$(abctl --boot_slot)" in _a) echo 0 ;; _b) echo 1 ;; esac; }

flash_other_slot() {
  # the branch's own flasher and manifest: every image is checked against its hash as it's written; no switch yet
  (cd "$NEW" && PYTHONPATH="$NEW/openpilot/common/hardware/comma" "$PY" - <<'EOF'
import logging
import agnos
logging.basicConfig(level=logging.INFO)
manifest, slot = "openpilot/system/hardware/comma/agnos.json", agnos.get_target_slot_number()
agnos.flash_agnos_update(manifest, slot, logging.getLogger("agnos"))
raise SystemExit(0 if agnos.verify_agnos_update(manifest, slot) else 1)
EOF
)
}

onroad() { [ "$(cat /data/params/d/IsOffroad 2>/dev/null)" = "0" ]; }

restart_openpilot() {
  if systemctl cat comma >/dev/null 2>&1; then sudo systemctl restart comma; else sudo reboot; fi
}

probe() {
  mkdir -p "$C3XL"; : > "$LOG"
  say "== system"
  say "  /VERSION: $(cat /VERSION 2>/dev/null)   slot: $(abctl --boot_slot 2>/dev/null)"
  say "  model: $(tr -d '\0' < /sys/firmware/devicetree/base/model)   kernel: $(uname -r)"
  say "  current branch: $(git -C $CUR rev-parse --abbrev-ref HEAD 2>/dev/null) $(git -C $CUR rev-parse --short HEAD 2>/dev/null)"
  say "  python: $PY $($PY --version 2>&1)   pip: $($PY -m pip --version 2>&1 | cut -c1-40)   uv: $(command -v uv || echo none)"
  say "  /data free: $(df -h /data | awk 'NR==2{print $4}')   onroad: $(onroad && echo YES || echo no)"
  say "  tailscale: enabled=$([ -f /data/params_extra/TailscaleEnabled ] && echo yes || echo no) key=$([ -f /data/params_extra/TailscaleAuthKey ] && stat -c %a /data/params_extra/TailscaleAuthKey || echo none) state_file=$([ -f /data/tailscale/tailscaled.state ] && echo yes || echo no) status=$(grep -o '"state": "[a-z_]*"' /data/params_extra/TailscaleStatus.json 2>/dev/null)"
  onroad && fail "device is onroad"

  say "== branch $BRANCH"
  fetch_new || fail "could not download the branch"
  say "  at $(git -C $NEW rev-parse --short HEAD)"
  agnos_same && say "  AGNOS: same manifest, nothing would be flashed" || say "  AGNOS: DIFFERENT, the branch expects $(branch_agnos) (install refuses, install-agnos writes it)"

  say "== native modules of the branch on this AGNOS"
  (cd "$NEW" && PYTHONPATH="$NEW" "$PY" - <<'EOF' 2>&1 | tee -a "$LOG"
import importlib, traceback
for mod in ["msgq._ipc", "msgq.visionipc._visionipc", "openpilot.common.params", "raylib_nb", "pyray",
            "openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.acados_ocp_solver_pyx",
            "rednose.helpers.ekf_sym_pyx", "openpilot.cereal.messaging", "tinygrad", "numpy", "capnp"]:
  try:
    m = importlib.import_module(mod)
    print(f"  ok      {mod} {getattr(m, '__version__', '')}")
  except Exception as e:
    print(f"  FAILED  {mod}: {type(e).__name__}: {str(e)[:160]}")
EOF
)
  for so in $(cd "$NEW" && find . -name "*.so" -not -path "./tinygrad_repo/*" -not -path "./panda/*" | head -40); do
    missing="$(ldd "$NEW/$so" 2>/dev/null | grep "not found")"
    [ -n "$missing" ] && say "  ldd $so: $missing"
  done
  for bin in openpilot/system/camerad/camerad openpilot/selfdrive/pandad/pandad openpilot/system/loggerd/loggerd openpilot/system/loggerd/encoderd openpilot/sunnypilot/modeld_v2/modeld; do
    [ -f "$NEW/$bin" ] || continue
    missing="$(ldd "$NEW/$bin" 2>/dev/null | grep "not found")"
    say "  ldd $bin: ${missing:-ok}"
  done

  say "== python packages"
  (cd "$NEW" && PYTHONPATH="$NEW" "$PY" -m openpilot.sunnypilot.c3xl.pydeps check 2>&1 | tee -a "$LOG")

  say "== presenting the board as tizi (undone right after)"
  printf 'comma tizi\0' > "$C3XL/model.probe"
  if sudo mount --bind "$C3XL/model.probe" /sys/firmware/devicetree/base/model; then
    say "  bind mount: ok, reads '$(tr -d '\0' < /sys/firmware/devicetree/base/model)'"
    (cd "$NEW" && PYTHONPATH="$NEW" "$PY" -c "from openpilot.common.hardware import HARDWARE; print('  python device type:', HARDWARE.get_device_type())" 2>&1 | tee -a "$LOG")
    sudo umount /sys/firmware/devicetree/base/model
  else
    say "  bind mount: FAILED"
  fi
  say "  after: '$(tr -d '\0' < /sys/firmware/devicetree/base/model)'"

  say "== panda (openpilot stopped for a few seconds)"
  tmux kill-server 2>/dev/null; sleep 6
  pgrep -f pandad >/dev/null && { sudo pkill -f pandad; sleep 2; }
  (cd "$CUR" && PYTHONPATH="$CUR" MRONE_FW="$NEW/openpilot/sunnypilot/c3xl/firmware/panda_h7_mrone.bin.signed" \
     UP_FW="$NEW/panda/board/obj/panda_h7.bin.signed" "$PY" - <<'EOF' 2>&1 | tee -a "$LOG"
import os
from panda import Panda
spi = Panda.spi_list()
print("  spi serials:", len(spi), " usb serials:", len(Panda.usb_list()))
p = Panda(spi[0] if spi else None)
sig = p.get_signature()
print("  hw_type:", p.get_type().hex(), " bootstub:", p.bootstub, " mcu:", getattr(p, "_mcu_type", "?"))
print("  version:", p.get_version())
print("  signature:", sig.hex()[:16])
print("  bundled Mr-One firmware matches the panda:", Panda.get_signature_from_firmware(os.environ["MRONE_FW"]) == sig)
print("  upstream firmware signature:", Panda.get_signature_from_firmware(os.environ["UP_FW"]).hex()[:16])
try:
  print("  health keys:", len(p.health()))
except Exception as e:
  print("  health:", type(e).__name__, e)
p.close()
EOF
)
  say "== restarting openpilot"
  restart_openpilot
  say "probe done: $LOG"
}

install() {
  local with_agnos="${1:-}" old_slot=""
  trap '' HUP PIPE  # a lost SSH connection (Tailscale stops with openpilot below) must not stop this half way
  mkdir -p "$C3XL"; : > "$LOG"
  onroad && fail "device is onroad"
  [ -e "$BACKUP" ] && fail "$BACKUP already exists (a previous trial?): revert or remove it by hand first"
  fetch_new || fail "could not download the branch"
  [ -n "$(branch_agnos)" ] || fail "could not read which AGNOS the branch needs"
  if [ -n "$with_agnos" ]; then
    [ "$(branch_agnos)" != "$(cat /VERSION)" ] || fail "AGNOS $(cat /VERSION) is already running: use install"
    old_slot="$(slot_number)"
    [ -n "$old_slot" ] || fail "could not read the running slot"
  else
    agnos_same || fail "the branch needs AGNOS $(branch_agnos), this device runs $(cat /VERSION): use install-agnos"
  fi
  if (cd "$NEW" && PYTHONPATH="$NEW" "$PY" -m openpilot.sunnypilot.c3xl.pydeps check | grep -q "branch expects"); then
    say "== installing newer python packages into $C3XL/pydeps (used only by the new branch)"
    (cd "$NEW" && PYTHONPATH="$NEW" "$PY" -m openpilot.sunnypilot.c3xl.pydeps install) || fail "package install failed"
  fi
  if [ -n "$with_agnos" ]; then
    say "== writing AGNOS $(branch_agnos) to the other slot (running slot $old_slot is not touched); this takes several minutes"
    flash_other_slot 2>&1 | tee -a "$LOG"
    [ "${PIPESTATUS[0]}" = 0 ] || fail "AGNOS was not written completely; nothing was switched, the device keeps running as before"
  fi
  onroad && fail "device is onroad now; nothing was switched"
  cat > "$C3XL/revert_to_backup.sh" <<EOF
#!/bin/bash
# written by c3xl_trial.sh install: puts the previous openpilot install back and reboots
if [ ! -d "$BACKUP" ]; then echo "no backup at $BACKUP"; exit 1; fi
echo "\$(date -Is) revert" >> $C3XL/trial.log
rm -rf /data/openpilot.failed
mv "$CUR" /data/openpilot.failed && mv "$BACKUP" "$CUR"
# an update the new install downloaded must not be installed over this one at the next boot: without this mark it is dropped
rm -f "$CUR/.overlay_init"
[ -z "$old_slot" ] || sudo abctl --set_active $old_slot
rm -rf $C3XL/trial
sync
sudo reboot
EOF
  chmod +x "$C3XL/revert_to_backup.sh"
  mkdir -p "$C3XL/trial"; echo 0 > "$C3XL/trial/boots"; rm -f "$C3XL/trial/ok" "$C3XL/trial/require_tailscale"
  # remote sessions reach the device over Tailscale: when it's connected now, the new install must reconnect it too
  # (login state /data/tailscale and key /data/params_extra/TailscaleAuthKey are outside /data/openpilot: kept as is)
  if grep -q '"state": "connected"' /data/params_extra/TailscaleStatus.json 2>/dev/null; then
    touch "$C3XL/trial/require_tailscale"
    say "  Tailscale connected now: the trial succeeds only if it reconnects"
  fi
  rm -f "$C3XL/trial/agnos"
  [ -n "$with_agnos" ] && touch "$C3XL/trial/agnos"  # launch_chffrplus.sh: back on the old AGNOS means the new one didn't boot
  touch "$C3XL/trial/active"
  rm -f "$C3XL/allow_panda_flash"  # the panda keeps its firmware
  say "== switching: $CUR -> $BACKUP, $NEW -> $CUR, then reboot (the rest is logged in $C3XL/trial.log)"
  # the terminal may go away with Tailscale: a program that can't write its last line there would count as failed
  exec < /dev/null >> "$C3XL/trial.log" 2>&1
  tmux kill-server 2>/dev/null; sleep 3
  if ! { mv "$CUR" "$BACKUP" && mv "$NEW" "$CUR"; }; then
    [ -d "$BACKUP" ] && [ ! -d "$CUR" ] && mv "$BACKUP" "$CUR"
    rm -rf "$C3XL/trial"  # no trial is running
    say "STOP: the folders could not be switched; the previous install stays, rebooting"; sync; sudo reboot; exit 1
  fi
  if [ -n "$with_agnos" ] && ! (cd "$CUR" && "$PY" openpilot/common/hardware/comma/agnos.py --verify openpilot/system/hardware/comma/agnos.json); then
    mv "$CUR" "$NEW" && mv "$BACKUP" "$CUR"; rm -rf "$C3XL/trial"
    sudo abctl --set_active "$old_slot"
    say "STOP: the new AGNOS slot could not be made active; the previous install is back, rebooting"; sync; sudo reboot; exit 1
  fi
  echo "$(date -Is) installed $(git -C $CUR rev-parse --short HEAD), backup in $BACKUP" >> "$C3XL/trial.log"
  sync
  sudo reboot
}

case "${1:-probe}" in
  probe) probe ;;
  install) install ;;
  install-agnos) install agnos ;;
  revert)
    [ -x "$C3XL/revert_to_backup.sh" ] || fail "no revert script (nothing installed by this tool)"
    onroad && fail "device is onroad: run this after the drive (when openpilot is broken and you are parked: bash $C3XL/revert_to_backup.sh)"
    exec "$C3XL/revert_to_backup.sh" ;;
  *) echo "usage: $0 probe | install | install-agnos | revert"; exit 2 ;;
esac
