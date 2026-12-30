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

# install.sh's output goes to /var/log/sparkcade-install.log on the new system.
# If it fails, $DEST stays (bundled packages included) and the admin account stays
# unlocked, so it can be rerun by hand: sudo bash /opt/sparkcade-installer/install.sh
in-target sh -c "bash $DEST/install.sh --no-reboot $INSTALL_ARGS >/var/log/sparkcade-install.log 2>&1"

rm -rf "/target$DEST"
[ "$LOCK_ADMIN" = 1 ] && in-target passwd -l sparkadmin
exit 0
