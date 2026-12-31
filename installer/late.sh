#!/bin/sh
# Runs in the Debian installer after the base system is on /target.
# Copies SparkCade onto the new system and runs install.sh inside it. The stick
# carries every package install.sh needs (sparkcade/repo), so no network is used.
set -e
SRC=/cdrom/sparkcade
DEST=/opt/sparkcade-installer

INSTALL_ARGS=""
LOCK_ADMIN=1
[ -f "$SRC/options" ] && . "$SRC/options"

mkdir -p "/target$DEST"
# cp -R without -a: the files on the stick belong to whoever built it (uid 1001 on
# CI, which is the kiosk user's uid on the new system). Copies are root's.
cp -R "$SRC/install.sh" "$SRC/rootfs" "/target$DEST/"
[ -d "$SRC/repo" ] && cp -R "$SRC/repo" "/target$DEST/"

# The installer ran without a network mirror, so the new system has no package
# sources. Give it Debian's, for security updates once it is online.
if ! grep -qs '^deb ' /target/etc/apt/sources.list && ! ls /target/etc/apt/sources.list.d/*.sources >/dev/null 2>&1; then
  cat > /target/etc/apt/sources.list.d/debian.sources <<'EOF'
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
fi

# The stick's SPARKCADE partition (FAT, editable on any PC) holds sparkcade.conf, the
# settings for this cabinet, and gets the install log back. Find it among the
# partitions of the disk the installer booted from.
CONF_MNT=/media/sparkcade-conf
CONF_RW=0
src=$(grep ' /cdrom ' /proc/mounts | head -n1 | cut -d' ' -f1); src=${src#/dev/}
srcdisk=$src
for p in /sys/block/*/"$src"; do [ -e "$p" ] && srcdisk=$(basename "$(dirname "$p")"); done
mkdir -p "$CONF_MNT"
for part in /sys/block/"$srcdisk"/"$srcdisk"*; do
  [ -e "$part" ] || continue
  dev=/dev/$(basename "$part")
  mount -t vfat "$dev" "$CONF_MNT" 2>/dev/null || mount -t vfat -o ro "$dev" "$CONF_MNT" 2>/dev/null || continue
  if [ -f "$CONF_MNT/sparkcade.conf" ]; then
    # mount falls back to read-only by itself on a write-protected stick (and still
    # succeeds), so read the mode it ended up with.
    grep " $CONF_MNT " /proc/mounts | grep -q " rw," && CONF_RW=1
    logger -t sparkcade "settings partition: $dev (rw=$CONF_RW)"
    break
  fi
  umount "$CONF_MNT"
done
CONF=""
if grep -q " $CONF_MNT " /proc/mounts; then
  CONF="$CONF_MNT/sparkcade.conf"
  cp "$CONF" "/target$DEST/sparkcade.conf"
  chmod 600 "/target$DEST/sparkcade.conf"  # may hold passwords
fi

# install.sh's output goes to /var/log/sparkcade-install.log on the new system (and
# to the stick's logs/ folder). If it fails, $DEST stays (bundled packages included)
# and the admin account stays unlocked, so it can be rerun by hand:
#   sudo bash /opt/sparkcade-installer/install.sh
LOG=/target/var/log/sparkcade-install.log
status=0
in-target sh -c "bash $DEST/install.sh --no-reboot $INSTALL_ARGS >/var/log/sparkcade-install.log 2>&1" || status=$?

if [ "$status" = 0 ]; then
  [ "$LOCK_ADMIN" = 1 ] && in-target passwd -l sparkadmin
  if [ -n "$CONF" ]; then
    # Settings from the stick (admin password, Wi-Fi, game, PIN...). A bad value stops
    # nothing: it is reported in the log and the defaults stay.
    echo "==> Applying sparkcade.conf from the stick" >> "$LOG"
    in-target python3 /opt/sparkcade/apply_conf.py "$DEST/sparkcade.conf" --force --scrub >> "$LOG" 2>&1 || true
    # Put the version with the admin password erased back on the stick.
    [ "$CONF_RW" = 1 ] && cp "/target$DEST/sparkcade.conf" "$CONF" 2>/dev/null || true
  fi
  rm -rf "/target$DEST"
fi

if [ -n "$CONF" ] && [ "$CONF_RW" = 1 ]; then
  name=$(cat /target/etc/hostname 2>/dev/null || echo sparkcade)
  # Best effort: a stick that can't be written to must not fail the install.
  { mkdir -p "$CONF_MNT/logs" && cp "$LOG" "$CONF_MNT/logs/install-$name-$(date +%Y%m%d-%H%M).log"; } 2>/dev/null || true
  sync
fi
grep -q " $CONF_MNT " /proc/mounts && umount "$CONF_MNT" || true
exit "$status"
