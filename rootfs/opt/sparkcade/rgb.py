"""RGB lighting backends.

  none     - lighting disabled
  wled     - an ESP32/ESP8266 running WLED (LED strips), driven over its JSON HTTP API
  openrgb  - PC RGB hardware (motherboard, RAM, fans, USB controllers) via the OpenRGB CLI

Each lighting "profile" is {"effect", "color", "brightness", "speed"}. The kiosk
uses an "active" profile while people are playing and an "idle" (attract)
profile after a period with no input.
"""
import json
import re
import shutil
import subprocess
import urllib.request

BACKENDS = ["none", "wled", "openrgb"]
EFFECTS = ["static", "breathe", "colorloop", "rainbow", "blink", "off"]

# WLED effect IDs (stable across WLED releases)
WLED_FX = {"static": 0, "blink": 1, "breathe": 2, "colorloop": 8, "rainbow": 9}
# OpenRGB mode names (device support varies; unsupported devices fall back to static)
OPENRGB_MODE = {"static": "static", "breathe": "breathing", "colorloop": "spectrum cycle",
                "rainbow": "rainbow wave", "blink": "flashing"}

HEX_RE = re.compile(r"#?[0-9a-fA-F]{6}")
HOST_RE = re.compile(r"[A-Za-z0-9.\-]+(:\d{1,5})?")


def _rgb(color):
    c = color.lstrip("#")
    return [int(c[i:i + 2], 16) for i in (0, 2, 4)]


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


def apply(rgb_cfg, profile):
    backend = rgb_cfg.get("backend", "none")
    if backend == "wled":
        _wled(rgb_cfg.get("wled_host", ""), profile)
    elif backend == "openrgb":
        _openrgb(profile)


def _wled(host, p):
    if not host:
        raise RuntimeError("WLED host not set")
    if p["effect"] == "off" or p["brightness"] == 0:
        state = {"on": False}
    else:
        state = {
            "on": True,
            "bri": round(p["brightness"] * 255 / 100),
            "seg": [{"col": [_rgb(p["color"])], "fx": WLED_FX[p["effect"]],
                     "sx": round(p.get("speed", 50) * 255 / 100)}],
        }
    req = urllib.request.Request(f"http://{host}/json/state", data=json.dumps(state).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=3).read()


def _openrgb(p):
    exe = shutil.which("openrgb")
    if not exe:
        raise RuntimeError("openrgb is not installed")
    if p["effect"] == "off" or p["brightness"] == 0:
        args = ["--mode", "static", "--color", "000000"]
    else:
        # Scale colour by brightness ourselves: not every device has a brightness control.
        r, g, b = (round(v * p["brightness"] / 100) for v in _rgb(p["color"]))
        color = f"{r:02X}{g:02X}{b:02X}"
        args = ["--mode", OPENRGB_MODE[p["effect"]], "--color", color]
    res = subprocess.run([exe, "--noautoconnect", *args], capture_output=True, text=True, timeout=30)
    if res.returncode != 0 and p["effect"] != "static":
        # Device doesn't support the effect: fall back to a static colour.
        res = subprocess.run([exe, "--noautoconnect", "--mode", "static", "--color", args[-1]],
                             capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        raise RuntimeError((res.stderr or res.stdout or "openrgb failed").strip()[:200])
