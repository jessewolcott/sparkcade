#!/bin/bash
# Build sparkcade.raw, a bootable UEFI disk image for x86-64 PCs.
# Requires mkosi v24+ on a Linux host:  sudo apt install mkosi systemd-repart systemd-boot
# Flash with:  sudo dd if=sparkcade.raw of=/dev/sdX bs=4M status=progress conv=fsync
set -euo pipefail
cd "$(dirname "$0")"
STAGE=mkosi.extra/opt/sparkcade-installer
rm -rf "$STAGE"; mkdir -p "$STAGE"
cp -a ../install.sh ../rootfs "$STAGE/"
trap 'rm -rf mkosi.extra/opt' EXIT
mkosi -f build "$@"
echo "Built: $(pwd)/sparkcade.raw"
