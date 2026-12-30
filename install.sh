#!/bin/bash
# SparkCade installer: turns a minimal Debian 13 (trixie) or Raspberry Pi OS Lite
# (64-bit) install into a locked-down Unity Spark arcade kiosk.
#
#   sudo ./install.sh [--gpio-key PIN] [--no-openrgb] [--no-reboot]
#
# Also used by image/build-image.sh while building a disk image (--chroot).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
GPIO_KEY=""
WITH_OPENRGB=1
REBOOT=1
CHROOT=0

# Packages. installer/build-iso.sh bundles all of these (--list-packages) so the
# auto-install stick works without internet.
BASE_PKGS="sway swaybg chromium python3 python3-evdev curl ca-certificates
  pipewire pipewire-pulse wireplumber dbus-user-session pulseaudio-utils
  libgl1-mesa-dri mesa-vulkan-drivers fonts-noto-core fonts-noto-color-emoji
  polkitd sudo iproute2 iputils-ping xkb-data systemd-timesyncd"
# Mini PC graphics (Intel/AMD), video decode and common Wi-Fi/Ethernet firmware.
# Package names vary between Debian releases, so each one is optional.
AMD64_PKGS="firmware-misc-nonfree firmware-intel-graphics firmware-amd-graphics
  firmware-realtek firmware-iwlwifi firmware-atheros firmware-brcm80211
  firmware-mediatek intel-media-va-driver-non-free
  mesa-va-drivers network-manager wpasupplicant"
RGB_PKGS="openrgb i2c-tools"

while [ $# -gt 0 ]; do
  case "$1" in
    --list-packages) echo $BASE_PKGS $AMD64_PKGS $RGB_PKGS; exit 0 ;;
    --gpio-key) GPIO_KEY="$2"; shift ;;
    --no-openrgb) WITH_OPENRGB=0 ;;
    --no-reboot) REBOOT=0 ;;
    --chroot) CHROOT=1; REBOOT=0 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo)." >&2; exit 1; }
[ -f /etc/debian_version ] || { echo "Debian-based system required." >&2; exit 1; }

log() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

IS_PI=0
[ -f /boot/firmware/config.txt ] && IS_PI=1

log "Installing packages"
export DEBIAN_FRONTEND=noninteractive
if [ "$CHROOT" = 0 ]; then
if [ -f "$HERE/repo/Packages" ]; then
  # The auto-install stick carries every package (installer/build-iso.sh): use only
  # that, so installing needs no network.
  echo "Using the bundled package repository ($HERE/repo); no internet needed."
  APT_TMP="$(mktemp -d)"
  trap 'rm -rf "$APT_TMP"' EXIT
  mkdir "$APT_TMP/parts"
  echo "deb [trusted=yes] file:$HERE/repo ./" > "$APT_TMP/sources.list"
  printf 'Dir::Etc::SourceList "%s";\nDir::Etc::SourceParts "%s";\n' \
    "$APT_TMP/sources.list" "$APT_TMP/parts" > "$APT_TMP/apt.conf"
  export APT_CONFIG="$APT_TMP/apt.conf"
fi
apt-get update
# shellcheck disable=SC2086  # word splitting of the package lists is intended
apt-get install -y --no-install-recommends $BASE_PKGS
if [ "$(dpkg --print-architecture)" = amd64 ]; then
  for pkg in $AMD64_PKGS; do
    apt-get install -y --no-install-recommends "$pkg" >/dev/null 2>&1 \
      && echo "  installed $pkg" || echo "  skipped $pkg (not available)"
  done
  systemctl enable NetworkManager.service 2>/dev/null || true
fi
if [ "$WITH_OPENRGB" = 1 ]; then
  # shellcheck disable=SC2086
  apt-get install -y --no-install-recommends $RGB_PKGS \
    || echo "WARNING: openrgb not available from apt; install it manually for PC RGB support."
fi
fi  # packages are preinstalled by the image builder in --chroot mode

log "Creating kiosk user"
if ! id kiosk >/dev/null 2>&1; then
  useradd --create-home --shell /usr/sbin/nologin kiosk
fi
passwd -l kiosk >/dev/null
for g in video render input audio plugdev i2c gpio; do
  getent group "$g" >/dev/null && usermod -aG "$g" kiosk
done

log "Installing SparkCade files"
# Never keep the source's owner: on the auto-install stick it is whoever built the
# image (uid 1001 on CI, the same uid as the kiosk user here), and copying onto /
# would also hand that owner existing directories such as / and /etc.
cp -R --preserve=mode,timestamps "$HERE/rootfs/." /
# Every path rootfs touches is root's. This also repairs systems installed by
# earlier versions, which used cp -a.
(cd "$HERE/rootfs" && find . -print0) | while IFS= read -r -d '' p; do
  chown -h root:root "/${p#./}"
done
chown -R root:root /opt/sparkcade /etc/chromium /etc/sudoers.d/sparkcade
chmod 440 /etc/sudoers.d/sparkcade
chmod 755 /opt/sparkcade/launch.sh /opt/sparkcade/server.py /opt/sparkcade/openrgb-server.sh /opt/sparkcade/apply_conf.py
install -d -o kiosk -g kiosk -m 750 /var/lib/sparkcade
# Raspberry Pi OS ships Chromium as chromium-browser with policies in the same place;
# Debian's package reads /etc/chromium/policies. Cover both.
mkdir -p /etc/chromium-browser/policies/managed
ln -sf /etc/chromium/policies/managed/sparkcade.json /etc/chromium-browser/policies/managed/sparkcade.json
visudo -cf /etc/sudoers.d/sparkcade >/dev/null

log "Locking down consoles"
systemctl set-default graphical.target
systemctl enable sparkcade.service
# Applies sparkcade.conf at boot, but only on a live USB (/etc/sparkcade/live).
systemctl enable sparkcade-conf.service
systemctl mask getty@tty1.service getty@tty2.service getty@tty3.service \
  getty@tty4.service getty@tty5.service getty@tty6.service \
  serial-getty@ttyS0.service autovt@.service || true
# Remove any desktop/display manager that might compete for tty1.
for dm in gdm3 lightdm sddm lxdm; do
  systemctl disable "$dm.service" 2>/dev/null || true
done
# Enable PipeWire for the kiosk user.
mkdir -p /etc/systemd/user/default.target.wants
for u in pipewire.socket pipewire-pulse.socket wireplumber.service; do
  [ -f "/usr/lib/systemd/user/$u" ] && \
    ln -sf "/usr/lib/systemd/user/$u" "/etc/systemd/user/default.target.wants/$u" || true
done
mkdir -p /var/lib/systemd/linger && touch /var/lib/systemd/linger/kiosk

log "Quiet boot"
QUIET="quiet loglevel=3 vt.global_cursor_default=0 consoleblank=0 systemd.show_status=false rd.udev.log_level=3"
if [ -f /etc/default/grub ]; then
  sed -i 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=0/' /etc/default/grub
  grep -q '^GRUB_TIMEOUT_STYLE=' /etc/default/grub \
    && sed -i 's/^GRUB_TIMEOUT_STYLE=.*/GRUB_TIMEOUT_STYLE=hidden/' /etc/default/grub \
    || echo 'GRUB_TIMEOUT_STYLE=hidden' >> /etc/default/grub
  sed -i "s|^GRUB_CMDLINE_LINUX_DEFAULT=.*|GRUB_CMDLINE_LINUX_DEFAULT=\"$QUIET\"|" /etc/default/grub
  grep -q '^GRUB_DISABLE_RECOVERY=' /etc/default/grub || echo 'GRUB_DISABLE_RECOVERY=true' >> /etc/default/grub
  [ "$CHROOT" = 1 ] || update-grub
fi
if [ "$IS_PI" = 1 ]; then
  CMDLINE=/boot/firmware/cmdline.txt
  for opt in $QUIET logo.nologo; do
    grep -qw -- "$opt" "$CMDLINE" || sed -i "1 s|\$| $opt|" "$CMDLINE"
  done
  sed -i 's/console=tty1//' "$CMDLINE"
  CFG=/boot/firmware/config.txt
  grep -q '^disable_splash=1' "$CFG" || echo 'disable_splash=1' >> "$CFG"
  if [ -n "$GPIO_KEY" ]; then
    # Turn a GPIO-wired keyswitch into the operator key: GPIO -> KEY_F9 (code 67).
    sed -i '/# sparkcade-operator-key/,+1d' "$CFG"
    printf '# sparkcade-operator-key\ndtoverlay=gpio-key,gpio=%s,active_low=1,gpio_pull=up,keycode=67,label="OPERATOR"\n' \
      "$GPIO_KEY" >> "$CFG"
  fi
fi
# Disable SysRq immediately too.
[ "$CHROOT" = 1 ] || sysctl -q --system || true

if [ "$WITH_OPENRGB" = 1 ] && command -v openrgb >/dev/null; then
  log "Setting up the OpenRGB lighting service"
  echo i2c-dev > /etc/modules-load.d/sparkcade-i2c.conf
  # Use our localhost-only service instead of any distro-provided one (they'd fight over port 6742).
  systemctl disable openrgb.service 2>/dev/null || true
  systemctl enable sparkcade-openrgb.service
else
  systemctl disable sparkcade-openrgb.service 2>/dev/null || true
fi

log "Done"
cat <<EOF

SparkCade is installed.
  * Default game: LỘN XỘN (lonxon)
  * Operator key: hold F9 for 1 second${GPIO_KEY:+ (also GPIO $GPIO_KEY)} to open the ops menu
  * Config is stored in /var/lib/sparkcade/config.json

EOF
if [ "$REBOOT" = 1 ]; then
  echo "Rebooting in 5 seconds (Ctrl+C to cancel)…"
  sleep 5
  systemctl reboot
fi
