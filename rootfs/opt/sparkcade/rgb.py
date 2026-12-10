"""RGB lighting engine.

Backends:
  none     - lighting disabled
  wled     - ESP32/ESP8266 running WLED. Built-in effects use WLED's JSON API;
             music mode streams frames over WLED's realtime UDP protocol.
  openrgb  - PC RGB hardware through sparkcade-openrgb.service (OpenRGB SDK server).
             Every effect is rendered here and streamed in direct mode.

A lighting profile is {"effect", "color", "brightness", "speed"}. The kiosk uses
an "active" profile while people play and an "idle" (attract) profile when
nobody has touched the controls for a while. For the "music" effect, "speed"
is the beat sensitivity.
"""
import colorsys
import json
import math
import re
import socket
import threading
import time
import urllib.request

from audio import AudioMeter
from openrgb_sdk import OpenRGBClient

BACKENDS = ["none", "wled", "openrgb"]
EFFECTS = ["music", "static", "breathe", "colorloop", "rainbow", "blink", "off"]
ANIMATED = {"music", "breathe", "colorloop", "rainbow", "blink"}

# WLED effect IDs (stable across WLED releases)
WLED_FX = {"static": 0, "blink": 1, "breathe": 2, "colorloop": 8, "rainbow": 9}
WLED_UDP_PORT = 21324
FPS = 30

HEX_RE = re.compile(r"#?[0-9a-fA-F]{6}")
HOST_RE = re.compile(r"[A-Za-z0-9.\-]+(:\d{1,5})?")


def hex_rgb(color):
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def validate(patch):
    out = {}
    if "backend" in patch:
        if patch["backend"] not in BACKENDS:
            raise ValueError("unknown RGB backend")
        out["backend"] = patch["backend"]
    if "wled_host" in patch:
        h = str(patch["wled_host"]).strip()
        if h and not HOST_RE.fullmatch(h):
            raise ValueError("WLED host must be an IP or hostname")
        out["wled_host"] = h
    if "idle_after_s" in patch:
        out["idle_after_s"] = max(5, min(3600, int(patch["idle_after_s"])))
    for name in ("active", "idle"):
        if name in patch:
            p = patch[name]
            prof = {}
            if "effect" in p:
                if p["effect"] not in EFFECTS:
                    raise ValueError("unknown effect")
                prof["effect"] = p["effect"]
            if "color" in p:
                if not HEX_RE.fullmatch(p["color"]):
                    raise ValueError("color must be #RRGGBB")
                prof["color"] = "#" + p["color"].lstrip("#").lower()
            for k in ("brightness", "speed"):
                if k in p:
                    prof[k] = max(0, min(100, int(p[k])))
            out[name] = prof
    return out


# ---------------------------------------------------------------- rendering
def _scale(rgb, k):
    k = max(0.0, min(1.0, k))
    return tuple(int(v * k + 0.5) for v in rgb)


def _hue_shift(rgb, shift):
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    r, g, b = colorsys.hsv_to_rgb((h + shift) % 1.0, s, v)
    return (r * 255, g * 255, b * 255)


def _hsv(h, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, 1.0, v)
    return (r * 255, g * 255, b * 255)


def render(profile, n, t, audio=None):
    """Return n (r, g, b) tuples for this profile at time t (seconds)."""
    if n <= 0:
        return []
    effect = profile.get("effect", "static")
    base = hex_rgb(profile.get("color", "#ffffff"))
    bright = profile.get("brightness", 80) / 100
    period = 0.6 + (1 - profile.get("speed", 50) / 100) * 6  # seconds per cycle

    if effect == "off" or bright == 0:
        return [(0, 0, 0)] * n
    if effect == "static":
        return [_scale(base, bright)] * n
    if effect == "breathe":
        k = 0.12 + 0.88 * (0.5 - 0.5 * math.cos(2 * math.pi * t / period))
        return [_scale(base, bright * k)] * n
    if effect == "blink":
        return [_scale(base, bright if (t / period) % 1 < 0.5 else 0)] * n
    if effect == "colorloop":
        return [_scale(_hsv(t / period), bright)] * n
    if effect == "rainbow":
        return [_scale(_hsv(t / period + i / n), bright) for i in range(n)]
    if effect == "music":
        return _render_music(base, bright, n, t, audio or {})
    return [_scale(base, bright)] * n


def _render_music(base, bright, n, t, audio):
    level = audio.get("level", 0.0)
    since_beat = t - audio.get("last_beat", -10)
    pulse = math.exp(-since_beat / 0.14) if since_beat >= 0 else 0.0
    # Every beat nudges the colour around the wheel.
    color = _hue_shift(base, audio.get("beats", 0) * 0.07)
    if n == 1:
        k = 0.12 + 0.88 * max(level, pulse)
        return [_mix_white(_scale(color, bright * k), pulse * 0.35)]
    # VU meter from the centre outward, hue spreading toward the ends, flash on the beat.
    reach = min(1.0, level * 1.1 + pulse * 0.25)
    centre = (n - 1) / 2
    out = []
    for i in range(n):
        d = abs(i - centre) / (n / 2)
        c = _hue_shift(color, d * 0.22)
        if d <= reach:
            px = _scale(c, bright * (0.45 + 0.55 * level))
            out.append(_mix_white(px, pulse * 0.45 * (1 - d)))
        else:
            out.append(_scale(c, bright * 0.05))
    return out


def _mix_white(rgb, k):
    k = max(0.0, min(1.0, k))
    return tuple(int(v + (255 - v) * k) for v in rgb)


# ---------------------------------------------------------------- engine
class LightEngine(threading.Thread):
    """Owns the lighting hardware. The daemon only calls set()."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.rgb_cfg = {"backend": "none"}
        self.profile = {"effect": "off"}
        self.version = 0
        self.error = None
        self.status = "Lights off"
        self.audio = AudioMeter()
        self.openrgb = OpenRGBClient()
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._wled_leds = {}  # host -> (count, fetched_at)
        self._applied = None
        self._last_send = 0.0
        self._retry_at = 0.0

    # -------------------------------------------------- public
    def set(self, rgb_cfg, profile):
        with self.lock:
            self.rgb_cfg, self.profile = dict(rgb_cfg), dict(profile)
            self.version += 1
            self._retry_at = 0.0  # new settings: try again right away
        self.wake.set()

    def wait_applied(self, timeout=2.0):
        """Wait until the engine has tried the latest settings; returns the error, if any."""
        end = time.time() + timeout
        while time.time() < end:
            if self._applied == self.version:
                break
            time.sleep(0.05)
        return self.error

    def audio_level(self):
        snap = self.audio.snapshot()
        return {"level": round(snap["level"], 3), "beats": snap["beats"],
                "running": snap["running"], "error": snap["error"]}

    # -------------------------------------------------- loop
    def run(self):
        while True:
            with self.lock:
                cfg, prof, version = self.rgb_cfg, self.profile, self.version
            backend = cfg.get("backend", "none")
            effect = prof.get("effect", "static")

            if effect == "music" and backend != "none":
                self.audio.set_sensitivity(prof.get("speed", 50))
                self.audio.ensure_running()
            else:
                self.audio.stop()

            streaming = backend == "openrgb" and effect in ANIMATED or backend == "wled" and effect == "music"
            try:
                if time.time() >= self._retry_at:
                    if backend == "none":
                        self._set_ok("Lights off")
                    elif backend == "wled":
                        self._wled(cfg.get("wled_host", ""), prof, version)
                    elif backend == "openrgb":
                        self._openrgb(prof, version)
            except Exception as e:  # never let lighting take the kiosk down
                self.error = str(e) or e.__class__.__name__
                self.status = "Lighting error"
                self._retry_at = time.time() + 3
                self.openrgb.close()
            self._applied = version

            timeout = 1 / FPS if streaming else 2.0
            self.wake.wait(timeout)
            self.wake.clear()

    def _set_ok(self, status):
        self.error, self.status = None, status

    # -------------------------------------------------- OpenRGB
    def _openrgb(self, prof, version):
        c = self.openrgb
        if not c.connected:
            try:
                c.connect()
            except OSError:
                raise RuntimeError("OpenRGB service not reachable "
                                   "(check: systemctl status sparkcade-openrgb)")
        c.poll()
        now = time.time()
        animated = prof.get("effect") in ANIMATED
        # Static colours are re-sent every 2 s so hotplugged devices catch up.
        if animated or version != getattr(self, "_orgb_version", None) or now - self._last_send > 2:
            snap = self.audio.snapshot() if prof.get("effect") == "music" else None
            if snap:
                snap = dict(snap, last_beat=snap["last_beat"] - time.monotonic() + now)
            for dev in c.devices:
                c.update_leds(dev, render(prof, dev.num_leds, now, snap))
            self._orgb_version, self._last_send = version, now
        names = ", ".join(map(str, c.devices)) or "no RGB devices found"
        self._set_ok(f"OpenRGB: {names}")

    # -------------------------------------------------- WLED
    def _wled(self, host, prof, version):
        if not host:
            raise RuntimeError("WLED host not set")
        if prof.get("effect") == "music":
            n = self._wled_count(host)
            snap = self.audio.snapshot()
            now = time.time()
            snap = dict(snap, last_beat=snap["last_beat"] - time.monotonic() + now)
            self._wled_stream(host, render(prof, n, now, snap))
            self._wled_mode = "stream"
            self._set_ok(f"WLED {host}: music mode, {n} LEDs")
            return
        if version == getattr(self, "_wled_version", None) and getattr(self, "_wled_mode", "") == "json":
            return
        self._wled_json(host, prof)
        self._wled_version, self._wled_mode = version, "json"
        self._set_ok(f"WLED {host}: {prof.get('effect')}")

    def _wled_count(self, host):
        count, at = self._wled_leds.get(host, (0, 0))
        if not count or time.time() - at > 60:
            info = json.loads(urllib.request.urlopen(f"http://{host}/json/info", timeout=3).read())
            count = int(info.get("leds", {}).get("count", 0)) or 30
            self._wled_leds[host] = (count, time.time())
        return count

    def _wled_stream(self, host, colors):
        """WLED realtime UDP, DNRGB protocol: [4, timeout_s, start_hi, start_lo, r, g, b, ...]."""
        addr = (host.split(":")[0], WLED_UDP_PORT)
        for start in range(0, len(colors), 489):
            part = colors[start:start + 489]
            pkt = bytearray([4, 2, start >> 8, start & 0xFF])
            for r, g, b in part:
                pkt += bytes((r, g, b))
            self._udp.sendto(pkt, addr)

    def _wled_json(self, host, p):
        if p["effect"] == "off" or p["brightness"] == 0:
            state = {"on": False, "live": False}
        else:
            state = {
                "on": True, "live": False,
                "bri": round(p["brightness"] * 255 / 100),
                "seg": [{"col": [list(hex_rgb(p["color"]))], "fx": WLED_FX[p["effect"]],
                         "sx": round(p.get("speed", 50) * 255 / 100)}],
            }
        req = urllib.request.Request(f"http://{host}/json/state", data=json.dumps(state).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=3).read()
