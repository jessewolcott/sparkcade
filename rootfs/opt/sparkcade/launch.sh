#!/bin/bash
# Started by Sway. Brings up the SparkCade daemon, then keeps two Chromium windows running
# forever: the game, and the ops menu (shown only while the operator key has it open).
set -u
STATE=/var/lib/sparkcade

# Daemon (restarted if it dies).
( while true; do
    PYTHONUNBUFFERED=1 python3 /opt/sparkcade/server.py >>"$STATE/server.log" 2>&1
    echo "[launch.sh $(date '+%F %T')] server.py exited ($?), restarting" >>"$STATE/server.log"
    sleep 2
  done ) &

# Wait for the daemon to answer before showing anything (Chromium would otherwise
# show "refused to connect" and stay there). The screen stays black meanwhile.
until curl -fs -o /dev/null http://127.0.0.1:8080/api/state; do
  sleep 0.5
done

CHROMIUM=$(command -v chromium || command -v chromium-browser)

# One Chromium window, restarted whenever it closes. $1: profile dir name, $2: URL,
# then any extra Chromium switches.
browser() {
  local profile="$STATE/$1" url=$2
  shift 2
  mkdir -p "$profile"
  while true; do
    # Never show "Chromium didn't shut down correctly" / restore bubbles.
    PREF="$profile/Default/Preferences"
    if [ -f "$PREF" ]; then
      sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' "$PREF"
    fi
    "$CHROMIUM" \
      --ozone-platform=wayland \
      --kiosk --start-fullscreen \
      --user-data-dir="$profile" \
      --no-first-run --no-default-browser-check \
      --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
      --disable-features=Translate,TouchpadOverscrollHistoryNavigation,MediaRouter,GlobalMediaControls \
      --overscroll-history-navigation=0 --disable-pinch \
      --autoplay-policy=no-user-gesture-required \
      --ignore-gpu-blocklist --enable-gpu-rasterization \
      --password-store=basic --disable-sync \
      --check-for-update-interval=31536000 \
      --app="$url" "$@" \
      >>"$STATE/$1.log" 2>&1
    sleep 1
  done
}

# The ops menu window first: Sway moves it to its own workspace as soon as its page title
# ("SparkCade Operator") appears. Then the game window, which opens the Unity player as
# its top-level page (the player refuses to run inside another page's frame). The daemon
# restarts the game window to reload the game, and finds it by its profile ("chromium").
swaymsg -q workspace game
browser chromium-ops http://127.0.0.1:8080/ &
sleep 3
# Unity Spark games need WebGPU, which Chromium on Linux only offers through Vulkan
# (mesa-vulkan-drivers) and, on most GPUs, only when asked.
browser chromium http://127.0.0.1:8080/play --enable-unsafe-webgpu --enable-features=Vulkan
