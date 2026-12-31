#!/bin/bash
# Builds out/sparkcade-live.img: SparkCade that runs straight from a USB stick, nothing
# installed on the PC. It is made by running the auto-install ISO (build-iso.sh) in a
# virtual machine onto a disk image, so it is exactly the system the installer makes.
# Then it is marked as a live USB and gets the SPARKCADE settings partition, whose
# sparkcade.conf is applied at startup whenever it has changed.
#
#   sudo installer/build-live.sh [--iso out/sparkcade-installer.iso] [--size 7G]
#
# Needs root (loop devices), KVM, and: qemu-system-x86_64, OVMF, sgdisk (gdisk),
# mkfs.vfat + mcopy (dosfstools, mtools), e2fsprogs.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
OUT="${OUT:-$REPO/out}"
ISO="$OUT/sparkcade-installer.iso"
SIZE=7G  # fits any "8 GB" stick (about 7.45 GiB), with room for the SPARKCADE drive
while [ $# -gt 0 ]; do
  case "$1" in
    --iso) ISO="$2"; shift ;;
    --size) SIZE="$2"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
[ "$(id -u)" -eq 0 ] || { echo "Run as root (sudo): it needs loop devices." >&2; exit 1; }
[ -f "$ISO" ] || { echo "No installer image at $ISO; run installer/build-iso.sh first." >&2; exit 1; }
[ -w /dev/kvm ] || { echo "KVM is not available (/dev/kvm); the install would take hours." >&2; exit 1; }
for tool in qemu-system-x86_64 sgdisk mkfs.vfat mcopy losetup; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool (apt install qemu-system-x86 ovmf gdisk dosfstools mtools)" >&2; exit 1; }
done
OVMF_CODE=""; OVMF_VARS=""
for f in /usr/share/OVMF/OVMF_CODE_4M.fd /usr/share/OVMF/OVMF_CODE.fd; do [ -f "$f" ] && { OVMF_CODE=$f; break; }; done
for f in /usr/share/OVMF/OVMF_VARS_4M.fd /usr/share/OVMF/OVMF_VARS.fd; do [ -f "$f" ] && { OVMF_VARS=$f; break; }; done
[ -n "$OVMF_CODE" ] && [ -n "$OVMF_VARS" ] || { echo "missing UEFI firmware (apt install ovmf)" >&2; exit 1; }
log() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }

IMG="$OUT/sparkcade-live.img"
WORK="$(mktemp -d)"
LOOP=""
cleanup() {
  grep -q " $WORK/root " /proc/mounts && umount "$WORK/root"
  [ -n "$LOOP" ] && losetup -d "$LOOP" 2>/dev/null
  rm -rf "$WORK"
  true
}
trap cleanup EXIT

log "Installing SparkCade onto a $SIZE disk image (unattended, in a VM)"
rm -f "$IMG"
truncate -s "$SIZE" "$IMG"
cp "$OVMF_VARS" "$WORK/vars.fd"
# The ISO is attached as a removable USB stick, exactly like a real install, so the
# installer's disk picker skips it and installs onto the image. It powers off when done.
# If the install hangs (the installer stopped at a question), a screenshot of the
# installer is saved to $OUT/install-timeout.png shortly before the timeout.
LIMIT=1800
(
  sleep $((LIMIT - 20))
  python3 - "$WORK/mon.sock" "$WORK/shot.ppm" "$OUT/install-timeout.png" <<'PY' || true
import socket, sys, time, zlib, struct
sock, ppm, png = sys.argv[1:]
s = socket.socket(socket.AF_UNIX); s.connect(sock)
s.sendall(f"screendump {ppm}\n".encode()); time.sleep(3)
d = open(ppm, "rb").read().split(maxsplit=4)
w, h, px = int(d[1]), int(d[2]), d[4]
raw = b"".join(b"\0" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))
chunk = lambda t, b: struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b))
open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                      + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
PY
) >/dev/null 2>&1 &
SHOT_PID=$!
timeout "$LIMIT" qemu-system-x86_64 -machine q35,accel=kvm -cpu host -smp 4 -m 4096 \
  -drive if=pflash,format=raw,readonly=on,file="$OVMF_CODE" \
  -drive if=pflash,format=raw,file="$WORK/vars.fd" \
  -drive if=none,id=hd,file="$IMG",format=raw -device virtio-blk-pci,drive=hd,bootindex=1 \
  -device qemu-xhci \
  -drive if=none,id=stick,file="$ISO",format=raw,readonly=on \
  -device usb-storage,drive=stick,removable=on,bootindex=0 \
  -nic none -display none -serial file:"$WORK/serial.log" \
  -monitor unix:"$WORK/mon.sock",server,nowait \
  || { echo "The install did not finish (timed out or failed). See $OUT/install-timeout.png" >&2; exit 1; }
pkill -P "$SHOT_PID" 2>/dev/null; kill "$SHOT_PID" 2>/dev/null || true

log "Checking the install and marking it as a live USB"
LOOP=$(losetup -fP --show "$IMG"); sleep 1
mkdir -p "$WORK/root"
root=""
for p in "$LOOP"p*; do
  if mount -o ro "$p" "$WORK/root" 2>/dev/null; then
    [ -f "$WORK/root/etc/debian_version" ] && { root=$p; break; }
    umount "$WORK/root"
  fi
done
[ -n "$root" ] || { echo "No installed system found on the image." >&2; exit 1; }
if ! grep -q "SparkCade is installed" "$WORK/root/var/log/sparkcade-install.log" 2>/dev/null; then
  echo "install.sh did not finish. Its log:" >&2
  tail -n 40 "$WORK/root/var/log/sparkcade-install.log" >&2 || true
  exit 1
fi
mount -o remount,rw "$WORK/root"
mkdir -p "$WORK/root/etc/sparkcade"
echo "This system runs from a live USB; sparkcade-conf.service applies sparkcade.conf at boot." \
  > "$WORK/root/etc/sparkcade/live"
# Applied at every boot from the stick, so start from a clean slate.
rm -f "$WORK/root/var/lib/sparkcade/conf-applied.sha256"
umount "$WORK/root"
losetup -d "$LOOP"; LOOP=""

log "Adding the SPARKCADE settings partition"
bash "$HERE/make-conf-fs.sh" "$WORK/conf.img" 32
truncate -s +40M "$IMG"
sgdisk -e "$IMG" >/dev/null                     # move the backup GPT to the new end
# Microsoft basic data, so Windows gives it a drive letter.
sgdisk -n 0:0:+32M -t 0:0700 -c 0:SPARKCADE "$IMG" >/dev/null
part=$(sgdisk -p "$IMG" | awk '$NF=="SPARKCADE"{print $1}')
start=$(sgdisk -i "$part" "$IMG" | awk -F': ' '/First sector/{print $2+0}')
dd if="$WORK/conf.img" of="$IMG" bs=512 seek="$start" conv=notrunc status=none
sgdisk -v "$IMG" | grep -q "No problems found" || { sgdisk -v "$IMG"; exit 1; }

log "Done"
echo "  $IMG ($(du -h --apparent-size "$IMG" | cut -f1))"
echo "  Write it to a USB stick (8 GB or more) with Rufus (DD mode) or balenaEtcher."
