#!/bin/bash
# Builds out/sparkcade-installer.iso: the Debian 13 netinst image with SparkCade
# baked in. Booting it on an x86-64 PC wipes the internal disk, installs Debian
# without asking anything, runs install.sh, and powers off.
# Every package install.sh needs is bundled on the image, so installing needs
# no network (--online leaves them out; the PC then needs Ethernet to install).
#
#   installer/build-iso.sh [--no-openrgb] [--online] [--iso debian-netinst.iso]
#
# Environment:
#   ADMIN_PASSWORD   password for the "sparkadmin" user (default: locked account)
#   TIMEZONE         e.g. America/Chicago (default: America/New_York)
#
# Needs: bash, curl, xorriso, openssl, sha256sum, mkfs.vfat + mcopy (dosfstools,
# mtools), and docker unless --online
# (Linux or WSL; also used by CI).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
OUT="${OUT:-$REPO/out}"
MIRROR="https://cdimage.debian.org/debian-cd/current/amd64/iso-cd"
TIMEZONE="${TIMEZONE:-America/New_York}"
INSTALL_ARGS=""
ISO=""
ONLINE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --no-openrgb) INSTALL_ARGS="$INSTALL_ARGS --no-openrgb" ;;
    --iso) ISO="$2"; shift ;;
    --online) ONLINE=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

for tool in curl xorriso openssl sha256sum mkfs.vfat mcopy; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool (sudo apt install xorriso curl openssl dosfstools mtools)" >&2; exit 1; }
done
if [ "$ONLINE" = 0 ] && ! command -v docker >/dev/null; then
  echo "missing tool: docker (needed to bundle the packages; or build with --online)" >&2; exit 1
fi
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

if [ "$ONLINE" = 0 ]; then
  log "Bundling the packages install.sh needs (Debian 13 trixie, amd64)"
  # Every package and all its dependencies, resolved as if nothing were installed,
  # from trixie itself (no -updates/-security): the same versions as the netinst
  # base system, so nothing on the new system has to be upgraded to fit them.
  # The installed system gets security updates later, once it is online.
  pkgs="$(bash "$REPO/install.sh" --list-packages)"
  mkdir -p "$STAGE/sparkcade/repo"
  docker run --rm --platform linux/amd64 -e PKGS="$pkgs" -e OWNER="$(id -u):$(id -g)" \
    -v "$STAGE/sparkcade/repo:/repo" debian:trixie bash -euo pipefail -c '
      printf "Types: deb\nURIs: http://deb.debian.org/debian\nSuites: trixie\nComponents: main contrib non-free non-free-firmware\nSigned-By: /usr/share/keyrings/debian-archive-keyring.gpg\n" \
        > /etc/apt/sources.list.d/debian.sources
      rm -f /etc/apt/sources.list
      apt-get update -qq
      apt-get install -y -qq --no-install-recommends dpkg-dev >/dev/null
      want=""
      for p in $PKGS; do
        if apt-cache show "$p" >/dev/null 2>&1; then want="$want $p"; else echo "  not in trixie, skipped: $p"; fi
      done
      : > /tmp/empty-status
      mkdir -p /repo/partial
      apt-get -q -o Dir::State::status=/tmp/empty-status -o Dir::Cache::archives=/repo \
        -o Debug::NoLocking=1 --download-only -y --no-install-recommends install $want >/dev/null
      rm -rf /repo/partial /repo/lock
      cd /repo
      # apt names epoch versions foo_1%3a2.0_amd64.deb, which a file: repo cannot fetch.
      for f in *%3a*.deb; do if [ -e "$f" ]; then mv "$f" "$(echo "$f" | sed "s/_[0-9]*%3a/_/")"; fi; done
      dpkg-scanpackages --multiversion . /dev/null > Packages 2>/dev/null
      echo "  $(ls *.deb | wc -l) packages, $(du -sh . | cut -f1)"
      chown -R "$OWNER" /repo'
fi

if [ -n "${ADMIN_PASSWORD:-}" ]; then
  hash="$(openssl passwd -6 "$ADMIN_PASSWORD")"; lock=0
else
  hash="$(openssl passwd -6 "$(openssl rand -base64 33)")"; lock=1
fi
if [ "$ONLINE" = 1 ]; then drop=OFFLINE; else drop=ONLINE; fi
sed -e "s|@ADMIN_HASH@|$hash|" -e "s|@TIMEZONE@|$TIMEZONE|" "$HERE/preseed.cfg" \
  | sed -e 's/\r$//' -e "/^#@$drop-BEGIN/,/^#@$drop-END/d" -e '/^#@/d' > "$STAGE/preseed.cfg"
printf 'INSTALL_ARGS="%s"\nLOCK_ADMIN=%s\n' "${INSTALL_ARGS# }" "$lock" > "$STAGE/sparkcade/options"

log "Making the SPARKCADE settings partition"
bash "$HERE/make-conf-fs.sh" "$STAGE/sparkcade-conf.img"

log "Writing the installer image"
DEST="$OUT/sparkcade-installer.iso"
rm -f "$DEST"
# "-boot_image any replay" keeps Debian's BIOS, UEFI and USB (hybrid) boot setup.
# -uid/-gid 0: files added to the image are root's, not the builder's (uid 1001 on CI).
xorriso -indev "$ISO" -outdev "$DEST" \
  -uid 0 -gid 0 \
  -map "$STAGE/preseed.cfg" /preseed.cfg \
  -map "$STAGE/sparkcade" /sparkcade \
  -map "$STAGE/grub.cfg" /boot/grub/grub.cfg \
  -map "$STAGE/isolinux.cfg" /isolinux/isolinux.cfg \
  -rm /md5sum.txt -- \
  -boot_image any replay \
  -append_partition 3 0x0e "$STAGE/sparkcade-conf.img"
# Partition 3 is the SPARKCADE settings partition (FAT): it shows up as a drive on
# Windows once the stick is written, so sparkcade.conf can be edited before installing.

log "Done"
echo "  $DEST ($(du -h "$DEST" | cut -f1))"
echo "  Write it to a USB stick with Rufus (DD image mode) or balenaEtcher."
