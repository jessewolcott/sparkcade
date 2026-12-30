#!/bin/bash
# Builds out/sparkcade-installer.iso: the Debian 13 netinst image with SparkCade
# baked in. Booting it on an x86-64 PC wipes the internal disk, installs Debian
# without asking anything, runs install.sh, and powers off.
#
#   installer/build-iso.sh [--no-openrgb] [--iso debian-netinst.iso]
#
# Environment:
#   ADMIN_PASSWORD   password for the "sparkadmin" user (default: locked account)
#   TIMEZONE         e.g. America/Chicago (default: America/New_York)
#
# Needs: bash, curl, xorriso, openssl, sha256sum (Linux or WSL; also used by CI).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
OUT="${OUT:-$REPO/out}"
MIRROR="https://cdimage.debian.org/debian-cd/current/amd64/iso-cd"
TIMEZONE="${TIMEZONE:-America/New_York}"
INSTALL_ARGS=""
ISO=""

while [ $# -gt 0 ]; do
  case "$1" in
    --no-openrgb) INSTALL_ARGS="$INSTALL_ARGS --no-openrgb" ;;
    --iso) ISO="$2"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

for tool in curl xorriso openssl sha256sum; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool (sudo apt install xorriso curl openssl)" >&2; exit 1; }
done
log() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
mkdir -p "$OUT/cache"

if [ -z "$ISO" ]; then
  log "Finding the current Debian netinst image"
  sums="$(curl -fsSL "$MIRROR/SHA256SUMS")"
  line="$(grep -E '  debian-[0-9.]+-amd64-netinst\.iso$' <<<"$sums" | head -n1)"
  [ -n "$line" ] || { echo "no netinst image listed at $MIRROR" >&2; exit 1; }
  name="${line##* }"
  ISO="$OUT/cache/$name"
  if ! (cd "$OUT/cache" && sha256sum -c --status <<<"$line" 2>/dev/null); then
    log "Downloading $name"
    curl -fL --progress-bar -o "$ISO.part" "$MIRROR/$name"
    mv "$ISO.part" "$ISO"
    (cd "$OUT/cache" && sha256sum -c <<<"$line") || { rm -f "$ISO"; exit 1; }
  else
    echo "using cached $ISO"
  fi
fi

log "Staging SparkCade"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/sparkcade"
cp -r "$REPO/install.sh" "$REPO/rootfs" "$HERE/pick-disk.sh" "$HERE/late.sh" "$STAGE/sparkcade/"
cp "$HERE/grub.cfg" "$HERE/isolinux.cfg" "$STAGE/"
find "$STAGE" \( -name __pycache__ -o -name '*.pyc' -o -name .DS_Store \) -prune -exec rm -rf {} +
# A Windows checkout can leave CRLF line endings, which break the scripts on Linux.
find "$STAGE" -type f -print0 | while IFS= read -r -d '' f; do
  if grep -Iq . "$f"; then sed -i 's/\r$//' "$f"; fi
done
chmod 755 "$STAGE/sparkcade/install.sh" "$STAGE/sparkcade/pick-disk.sh" "$STAGE/sparkcade/late.sh"

if [ -n "${ADMIN_PASSWORD:-}" ]; then
  hash="$(openssl passwd -6 "$ADMIN_PASSWORD")"; lock=0
else
  hash="$(openssl passwd -6 "$(openssl rand -base64 33)")"; lock=1
fi
sed -e "s|@ADMIN_HASH@|$hash|" -e "s|@TIMEZONE@|$TIMEZONE|" "$HERE/preseed.cfg" \
  | sed 's/\r$//' > "$STAGE/preseed.cfg"
printf 'INSTALL_ARGS="%s"\nLOCK_ADMIN=%s\n' "${INSTALL_ARGS# }" "$lock" > "$STAGE/sparkcade/options"

log "Writing the installer image"
DEST="$OUT/sparkcade-installer.iso"
rm -f "$DEST"
# "-boot_image any replay" keeps Debian's BIOS, UEFI and USB (hybrid) boot setup.
xorriso -indev "$ISO" -outdev "$DEST" \
  -map "$STAGE/preseed.cfg" /preseed.cfg \
  -map "$STAGE/sparkcade" /sparkcade \
  -map "$STAGE/grub.cfg" /boot/grub/grub.cfg \
  -map "$STAGE/isolinux.cfg" /isolinux/isolinux.cfg \
  -rm /md5sum.txt -- \
  -boot_image any replay

log "Done"
echo "  $DEST ($(du -h "$DEST" | cut -f1))"
echo "  Write it to a USB stick with Rufus (DD image mode) or balenaEtcher."
