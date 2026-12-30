#!/bin/bash
# Makes the SPARKCADE settings partition image: a small FAT filesystem holding
# sparkcade.conf (from rootfs/opt/sparkcade/sparkcade.conf.example) and a README.
# Both the auto-install stick (build-iso.sh) and the live USB (build-live.sh) carry it.
#
#   installer/make-conf-fs.sh OUT.img [SIZE_MiB]
#
# Needs: mkfs.vfat (dosfstools), mcopy (mtools). No root.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
OUT="$1"; SIZE="${2:-32}"
for tool in mkfs.vfat mcopy; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool (sudo apt install dosfstools mtools)" >&2; exit 1; }
done
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

# Windows line endings, so any editor shows the file properly.
sed 's/\r$//; s/$/\r/' "$REPO/rootfs/opt/sparkcade/sparkcade.conf.example" > "$TMP/sparkcade.conf"
sed 's/$/\r/' > "$TMP/README.txt" <<'EOF'
SparkCade settings drive

sparkcade.conf holds this cabinet's settings: Wi-Fi, admin password, time zone,
game link, operator PIN and key, static IP, screen rotation and volume.
Open it in Notepad, change what you need, save, and eject the stick.

  Auto-install stick: the settings are applied once, when a cabinet is installed.
                      The install log is written to the logs folder.
  Live USB:           the settings are applied at startup whenever the file changed.

The admin password is erased from the file once it has been applied.
EOF

rm -f "$OUT"
mkfs.vfat -F 16 -C -n SPARKCADE "$OUT" $((SIZE * 1024)) >/dev/null
mcopy -i "$OUT" "$TMP/sparkcade.conf" "$TMP/README.txt" ::
echo "  settings partition: $OUT (${SIZE} MiB)"
