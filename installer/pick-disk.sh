#!/bin/sh
# Runs in the Debian installer (busybox sh) before partitioning.
# Picks the disk to install onto: the largest non-removable disk that is not the
# stick (or CD) the installer booted from. Falls back to any other disk.
log() { logger -t sparkcade "$*"; echo "sparkcade: $*" >&2; }

# Disk that holds the install media (/cdrom), e.g. sdb for /dev/sdb or /dev/sdb1.
src=$(grep ' /cdrom ' /proc/mounts | head -n1 | cut -d' ' -f1)
src=${src#/dev/}
srcdisk=$src
for p in /sys/block/*/"$src"; do
  [ -e "$p" ] && srcdisk=$(basename "$(dirname "$p")")
done
log "install media: /dev/$src (disk $srcdisk)"

best=""; best_size=0; spare=""
for dev in $(list-devices disk); do
  name=${dev#/dev/}
  [ "$name" = "$srcdisk" ] && continue
  size=$(cat "/sys/block/$name/size" 2>/dev/null || echo 0)
  [ "$size" -gt 0 ] 2>/dev/null || continue
  if [ "$(cat "/sys/block/$name/removable" 2>/dev/null)" = 1 ]; then
    [ -n "$spare" ] || spare=$dev
    continue
  fi
  if [ "$size" -gt "$best_size" ]; then
    best=$dev; best_size=$size
  fi
done
[ -n "$best" ] || best=$spare

if [ -n "$best" ]; then
  log "installing to $best"
  debconf-set partman-auto/disk "$best"
  debconf-set grub-installer/bootdev "$best"
else
  log "no target disk found; the installer will ask"
fi
