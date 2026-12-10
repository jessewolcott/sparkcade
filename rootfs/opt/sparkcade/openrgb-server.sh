#!/bin/sh
# Runs OpenRGB headless as an SDK server for SparkCade's light engine.
# Options are feature-checked because they vary between OpenRGB releases.
set -eu
HELP=$(openrgb --help 2>&1 || true)
set -- --server --server-port 6742
case "$HELP" in *--server-host*) set -- "$@" --server-host 127.0.0.1 ;; esac
case "$HELP" in *--noautoconnect*) set -- "$@" --noautoconnect ;; esac
case "$HELP" in *"--config "*) set -- "$@" --config /var/lib/sparkcade-openrgb ;; esac
exec openrgb "$@"
