#!/bin/bash
# Started by Sway. Brings up the SparkCade daemon, then keeps Chromium running forever.
set -u
STATE=/var/lib/sparkcade
PROFILE="$STATE/chromium"
mkdir -p "$PROFILE"

# Daemon (restarted if it dies).
( while true; do
    python3 /opt/sparkcade/server.py >>"$STATE/server.log" 2>&1
    sleep 2
  done ) &

# Wait for the daemon to answer before showing anything.
for _ in $(seq 1 50); do
  curl -fs -o /dev/null http://127.0.0.1:8080/api/state && break
  sleep 0.2
done

CHROMIUM=$(command -v chromium || command -v chromium-browser)
while true; do
  # Never show "Chromium didn't shut down correctly" / restore bubbles.
  PREF="$PROFILE/Default/Preferences"
  if [ -f "$PREF" ]; then
    sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' "$PREF"
  fi
  "$CHROMIUM" \
    --ozone-platform=wayland \
    --kiosk --start-fullscreen \
    --user-data-dir="$PROFILE" \
    --no-first-run --no-default-browser-check \
    --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
    --disable-features=Translate,TouchpadOverscrollHistoryNavigation,MediaRouter,GlobalMediaControls \
    --overscroll-history-navigation=0 --disable-pinch \
    --autoplay-policy=no-user-gesture-required \
    --ignore-gpu-blocklist --enable-gpu-rasterization \
    --password-store=basic --disable-sync \
    --check-for-update-interval=31536000 \
    --app=http://127.0.0.1:8080/ \
    >>"$STATE/chromium.log" 2>&1
  sleep 1
done
