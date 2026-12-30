#!/bin/sh
# Runs in the Debian installer after the base system is on /target.
# Copies SparkCade onto the new system and runs install.sh inside it.
set -e
SRC=/cdrom/sparkcade
DEST=/opt/sparkcade-installer

INSTALL_ARGS=""
LOCK_ADMIN=1
[ -f "$SRC/options" ] && . "$SRC/options"

mkdir -p "/target$DEST"
cp -a "$SRC/install.sh" "$SRC/rootfs" "/target$DEST/"

# install.sh's output goes to /var/log/sparkcade-install.log on the new system.
in-target sh -c "bash $DEST/install.sh --no-reboot $INSTALL_ARGS >/var/log/sparkcade-install.log 2>&1"

rm -rf "/target$DEST"
[ "$LOCK_ADMIN" = 1 ] && in-target passwd -l sparkadmin
exit 0
