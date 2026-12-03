#!/usr/bin/bash
# External USB storage: mounts an ext4 USB drive at /mnt/external_realdata (Paths.log_root_external()), so deleter.py
# moves the oldest segments there instead of deleting them once internal storage runs low (it checks
# Path(Paths.log_root_external()).is_mount() on every pass).
#
#   sudo mount_external.sh           one pass: mount if a drive is present
#   sudo mount_external.sh --daemon  loop every 10 s: mount on plug-in, lazy-unmount on removal (started by
#                                    launch_chffrplus.sh; only one loop runs, guarded by a lock)
#   sudo mount_external.sh --status
#
# Any ext4 filesystem on a USB disk (whole disk or a partition) is used; the first one found wins. Format the drive
# ext4 first (e.g. `sudo mkfs.ext4 -L OPDATA -m 0 /dev/sdX1`). Every mount runs e2fsck -p first: power is often cut
# without a clean shutdown in a car. The root fs is read-only, so the mount point lives on a 1 MiB tmpfs over the
# (empty) /mnt; nothing on the system partition changes. Log: /data/usb_storage/mount.log

MNT=/mnt/external_realdata
LOG=/data/usb_storage/mount.log
LOCK=/tmp/mount_external.lock
OWNER=comma:comma

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

usb_ext4_dev() {
  local b d
  for b in /sys/block/sd*; do
    readlink -f "$b/device" | grep -q '/usb' || continue
    for d in /dev/$(basename "$b") /dev/$(basename "$b")[0-9]*; do
      [ -b "$d" ] || continue
      [ "$(blkid -p -o value -s TYPE "$d" 2>/dev/null)" = ext4 ] && { echo "$d"; return 0; }
    done
  done
  return 1
}

ensure_mountpoint() {
  [ -d "$MNT" ] && return 0
  mountpoint -q /mnt || mount -t tmpfs -o size=1m,mode=0755 tmpfs /mnt || return 1
  mkdir -p "$MNT"
}

mounted_dev() { awk -v m="$MNT" '$2 == m {print $1}' /proc/mounts | tail -1; }

pass() {
  local dev cur rc
  dev=$(usb_ext4_dev)
  cur=$(mounted_dev)
  if [ -n "$cur" ] && [ ! -b "$cur" ]; then
    log "drive $cur gone, lazy unmount"
    umount -l "$MNT"
    cur=""
  fi
  [ -n "$cur" ] && return 0
  [ -z "$dev" ] && return 0
  ensure_mountpoint || { log "cannot create $MNT"; return 1; }
  e2fsck -p "$dev" >> "$LOG" 2>&1
  rc=$?
  if [ $rc -ge 8 ]; then
    log "e2fsck $dev could not run (rc $rc, device busy?), retrying"
    return 1
  elif [ $rc -ge 4 ]; then
    log "e2fsck $dev left errors (rc $rc), not mounting; run: sudo e2fsck -f $dev"
    return 1
  fi
  if mount -t ext4 -o noatime,errors=remount-ro "$dev" "$MNT"; then
    chown "$OWNER" "$MNT"
    log "mounted $dev at $MNT ($(df -h --output=size,avail "$MNT" | tail -1 | xargs))"
  else
    log "mount $dev failed"
    return 1
  fi
}

mkdir -p "$(dirname "$LOG")"
case "$1" in
  --daemon)
    exec 9> "$LOCK"
    flock -n 9 || exit 0
    log "daemon start (pid $$)"
    while true; do pass; sleep 10; done
    ;;
  --status)
    echo "usb ext4 device: $(usb_ext4_dev || echo none)"
    echo "mounted: $(mounted_dev)"
    df -h "$MNT" 2>/dev/null
    tail -5 "$LOG" 2>/dev/null
    ;;
  *)
    pass
    ;;
esac
