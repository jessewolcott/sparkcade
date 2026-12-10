"""RGB lighting engine with a cabinet layout.

The cabinet's lights are a list of *outputs*, in any mix:
  wled     - an ESP32/ESP8266 running WLED, streamed over WLED's realtime UDP
             protocol (DNRGB, port 21324). One controller can drive several strips.
  openrgb  - one device of the OpenRGB SDK server (sparkcade-openrgb.service),
             streamed in direct mode. Target "*" means "every OpenRGB device not
             listed by name", so a fresh install lights everything with no setup.

Outputs are joined, in list order, into one continuous track. Each frame is drawn
once across the whole track and split between outputs, so rainbows and the music
meter flow around the cabinet and beats hit every device at the same moment.
An output can be reversed (strip mounted backwards), switched off, or given its
own effect override (for example a steady white marquee).

A lighting profile is {"effect", "color", "brightness", "speed"}. The kiosk uses
an "active" profile while people play and an "idle" (attract) profile after a
while without input. For the "music" effect, "speed" is the beat sensitivity.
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

EFFECTS = ["music", "static", "breathe", "colorloop", "rainbow", "blink", "off"]
ANIMATED = {"music", "breathe", "colorloop", "rainbow", "blink"}
ROLES = ["marquee", "left", "right", "top", "panel", "underglow", "speakers", "other"]
OUTPUT_TYPES = ["wled", "openrgb"]
MAX_OUTPUTS = 16

WLED_UDP_PORT = 21324
WLED_TIMEOUT_S = 2      # WLED returns to its own effect this long after frames stop
FPS = 30
IDLE_FRAME_S = 0.5      # static effects are re-sent at 2 Hz to keep WLED/OpenRGB in sync
PREVIEW_SAMPLES = 24

HEX_RE = re.compile(r"#?[0-9a-fA-F]{6}")
HOST_RE = re.compile(r"[A-Za-z0-9.\-]+(:\d{1,5})?")
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,24}")


def hex_rgb(color):
    c = color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------- validation
def _profile(p, partial=True):
    prof = {}
    if "effect" in p:
        if p["effect"] not in EFFECTS:
            raise ValueError("unknown effect")
        prof["effect"] = p["effect"]
    if "color" in p:
        if not HEX_RE.fullmatch(str(p["color"])):
            raise ValueError("color must be #RRGGBB")
        prof["color"] = "#" + p["color"].lstrip("#").lower()
    for k in ("brightness", "speed"):
        if k in p:
            prof[k] = max(0, min(100, int(p[k])))
    if not partial and "effect" not in prof:
        raise ValueError("override needs an effect")
    return prof


def _output(o):
    if not isinstance(o, dict):
        raise ValueError("bad output")
    out = {"id": str(o.get("id", "")), "type": o.get("type"), "target": str(o.get("target", "")).strip(),
           "role": o.get("role", "other"), "reverse": bool(o.get("reverse", False)),
           "enabled": bool(o.get("enabled", True)), "override": None}
    if not ID_RE.fullmatch(out["id"]):
        raise ValueError("bad output id")
    if out["type"] not in OUTPUT_TYPES:
        raise ValueError("output type must be wled or openrgb")
    if out["role"] not in ROLES:
        raise ValueError("unknown role")
    if out["type"] == "wled" and not HOST_RE.fullmatch(out["target"]):
        raise ValueError("WLED address must be an IP or hostname")
    if out["type"] == "openrgb" and not (0 < len(out["target"]) <= 120):
        raise ValueError("OpenRGB device name missing")
    if o.get("override"):
        out["override"] = _profile(o["override"], partial=False)
    return out


def validate(patch):
    out = {}
    if "outputs" in patch:
        outputs = [_output(o) for o in patch["outputs"]]
        if len(outputs) > MAX_OUTPUTS:
            raise ValueError(f"at most {MAX_OUTPUTS} light outputs")
        if len({o["id"] for o in outputs}) != len(outputs):
            raise ValueError("duplicate output id")
        out["outputs"] = outputs
    if "idle_after_s" in patch:
        out["idle_after_s"] = max(5, min(3600, int(patch["idle_after_s"])))
    for name in ("active", "idle"):
        if name in patch:
            out[name] = _profile(patch[name])
    return out


def migrate(rgb_cfg):
    """Convert the old single-backend config ({backend, wled_host}) to outputs."""
    if "outputs" in rgb_cfg and "backend" not in rgb_cfg:
        return rgb_cfg
    cfg = dict(rgb_cfg)
    backend, host = cfg.pop("backend", "none"), cfg.pop("wled_host", "")
    if "outputs" not in cfg or not cfg["outputs"]:
        if backend == "wled" and host:
            cfg["outputs"] = [{"id": "wled1", "type": "wled", "target": host, "role": "other",
                               "reverse": False, "enabled": True, "override": None}]
        elif backend == "openrgb":
            cfg["outputs"] = [{"id": "orgb", "type": "openrgb", "target": "*", "role": "other",
                               "reverse": False, "enabled": True, "override": None}]
        else:
            cfg["outputs"] = []
    return cfg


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
    color = _hue_shift(base, audio.get("beats", 0) * 0.07)  # every beat nudges the colour
    if n == 1:
        k = 0.12 + 0.88 * max(level, pulse)
        return [_mix_white(_scale(color, bright * k), pulse * 0.35)]
    # VU meter from the centre of the track outward, flash on the beat.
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


def _sample_hex(colors, k=PREVIEW_SAMPLES):
    if not colors:
        return []
    step = max(1, len(colors) / k)
    return ["#%02x%02x%02x" % colors[min(len(colors) - 1, int(i * step))]
            for i in range(min(k, len(colors)))]


# ---------------------------------------------------------------- outputs
class _Sink:
    """One physical destination for a slice of the track."""

    def __init__(self, output, label, n, send=None, error=None):
        self.output, self.label, self.n, self.send, self.error = output, label, n, send, error


def openrgb_names(devices):
    """Display names for OpenRGB devices; duplicates get ' #2', ' #3'..."""
    seen, names = {}, []
    for d in devices:
        seen[d.name] = seen.get(d.name, 0) + 1
        names.append(d.name if seen[d.name] == 1 else f"{d.name} #{seen[d.name]}")
    return names


def discover_openrgb(port=6742):
    """List OpenRGB devices without taking them over (used by the ops menu)."""
    c = OpenRGBClient(port=port, name="SparkCade setup", timeout=2)
    try:
        c.connect(take_control=False)
        return [{"name": n, "leds": d.num_leds} for n, d in zip(openrgb_names(c.devices), c.devices)]
    finally:
        c.close()


# ---------------------------------------------------------------- engine
class LightEngine(threading.Thread):
    """Owns the lighting hardware. The daemon only calls set()."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.rgb_cfg = {"outputs": []}
        self.profile = {"effect": "off"}
        self.version = 0
        self.error = None
        self.status = "No lights configured"
        self.outputs_status = []
        self.preview = {}
        self.audio = AudioMeter()
        self.openrgb = OpenRGBClient()
        self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._wled = {}            # host -> {"count", "addr", "at", "error"}
        self._orgb_retry_at = 0.0
        self._orgb_error = None
        self._applied = None

    # -------------------------------------------------- public
    def set(self, rgb_cfg, profile):
        with self.lock:
            self.rgb_cfg, self.profile = dict(rgb_cfg), dict(profile)
            self.version += 1
            self._orgb_retry_at = 0.0
            for info in self._wled.values():  # new settings: re-check controllers now
                if info.get("error"):
                    info["at"] = 0
        self.wake.set()

    def wait_applied(self, timeout=2.0):
        """Wait until the engine has drawn the latest settings; returns the error, if any."""
        end = time.time() + timeout
        while time.time() < end and self._applied != self.version:
            time.sleep(0.05)
        return self.error

    def live(self):
        snap = self.audio.snapshot()
        return {"level": round(snap["level"], 3), "beats": snap["beats"], "running": snap["running"],
                "audio_error": snap["error"], "status": self.status, "error": self.error,
                "outputs": self.outputs_status, "preview": self.preview}

    # -------------------------------------------------- loop
    def run(self):
        while True:
            with self.lock:
                cfg, prof, version = self.rgb_cfg, self.profile, self.version
            outputs = [o for o in cfg.get("outputs", []) if o.get("enabled", True)]
            effects = {self._profile_for(o, prof).get("effect") for o in outputs}

            if "music" in effects:
                music_prof = prof if prof.get("effect") == "music" else next(
                    self._profile_for(o, prof) for o in outputs if self._profile_for(o, prof)["effect"] == "music")
                self.audio.set_sensitivity(music_prof.get("speed", 50))
                self.audio.ensure_running()
            else:
                self.audio.stop()

            try:
                self._draw(outputs, prof)
            except Exception as e:  # never let lighting take the kiosk down
                self.error, self.status = str(e) or e.__class__.__name__, "Lighting error"
            self._applied = version

            self.wake.wait(1 / FPS if effects & ANIMATED else IDLE_FRAME_S)
            self.wake.clear()

    @staticmethod
    def _profile_for(output, prof):
        return {**prof, **output["override"]} if output.get("override") else prof

    def _draw(self, outputs, prof):
        now = time.time()
        snap = self.audio.snapshot()
        snap = dict(snap, last_beat=snap["last_beat"] - time.monotonic() + now)
        sinks = self._resolve(outputs)

        show = [s for s in sinks if s.n and not s.output.get("override")]
        frame = render(prof, sum(s.n for s in show), now, snap)
        pos, frames = 0, {}
        for s in show:
            frames[s] = frame[pos:pos + s.n]
            pos += s.n
        for s in sinks:
            if s.n and s.output.get("override"):
                frames[s] = render(self._profile_for(s.output, prof), s.n, now, snap)

        preview, status = {}, []
        for s in sinks:
            colors = frames.get(s, [])
            if s.output.get("reverse"):
                colors = colors[::-1]
            if colors and s.send and not s.error:
                try:
                    s.send(colors)
                except OSError as e:
                    s.error = str(e)
                    if s.output["type"] == "openrgb":
                        self._drop_openrgb(f"OpenRGB connection lost: {e}")
            # Preview is in track order (not reversed) so the ops menu shows the flow.
            preview.setdefault(s.output["id"], []).extend(_sample_hex(frames.get(s, [])))
            status.append({"id": s.output["id"], "label": s.label, "leds": s.n, "error": s.error})

        self.preview = preview
        self.outputs_status = status
        errors = [f'{x["label"]}: {x["error"]}' for x in status if x["error"]]
        total = sum(x["leds"] for x in status if not x["error"])
        self.error = errors[0] if errors else None
        if not outputs:
            self.status = "No lights configured"
        else:
            ok = sum(1 for x in status if not x["error"])
            self.status = f"{ok} of {len(status)} light outputs running, {total} LEDs"

    # -------------------------------------------------- resolving outputs to hardware
    def _resolve(self, outputs):
        sinks = []
        want_orgb = any(o["type"] == "openrgb" for o in outputs)
        orgb_devices = self._openrgb_devices() if want_orgb else None
        named = {o["target"] for o in outputs if o["type"] == "openrgb" and o["target"] != "*"}

        for o in outputs:
            if o["type"] == "wled":
                sinks.append(self._wled_sink(o))
                continue
            if orgb_devices is None:
                sinks.append(_Sink(o, self._label(o, o["target"] if o["target"] != "*" else "all OpenRGB devices"),
                                   0, error=self._orgb_error))
                continue
            if o["target"] == "*":
                rest = [(n, d) for n, d in orgb_devices if n not in named]
                if not rest:
                    sinks.append(_Sink(o, self._label(o, "all other OpenRGB devices"), 0,
                                       error="no other OpenRGB devices found"))
                for name, dev in rest:
                    sinks.append(_Sink(o, self._label(o, name), dev.num_leds, self._orgb_sender(dev)))
            else:
                match = next((d for n, d in orgb_devices if n == o["target"]), None)
                if match:
                    sinks.append(_Sink(o, self._label(o, o["target"]), match.num_leds, self._orgb_sender(match)))
                else:
                    sinks.append(_Sink(o, self._label(o, o["target"]), 0, error="device not found in OpenRGB"))

        if not want_orgb and self.openrgb.connected:
            self.openrgb.close()  # release the devices
        return sinks

    @staticmethod
    def _label(o, what):
        role = {"left": "Left side", "right": "Right side", "panel": "Control panel"}.get(o["role"], o["role"].title())
        return f"{role} · {what}"

    # OpenRGB
    def _openrgb_devices(self):
        c = self.openrgb
        if not c.connected:
            if time.time() < self._orgb_retry_at:
                return None
            try:
                c.connect()
                self._orgb_error = None
            except OSError:
                self._drop_openrgb("OpenRGB service not reachable (check: systemctl status sparkcade-openrgb)")
                return None
        try:
            c.poll()
        except OSError as e:
            self._drop_openrgb(f"OpenRGB connection lost: {e}")
            return None
        return list(zip(openrgb_names(c.devices), c.devices))

    def _drop_openrgb(self, why):
        self.openrgb.close()
        self._orgb_error = why
        self._orgb_retry_at = time.time() + 3

    def _orgb_sender(self, dev):
        return lambda colors: self.openrgb.update_leds(dev, colors)

    # WLED
    def _wled_sink(self, o):
        host = o["target"]
        info = self._wled.get(host)
        if info is None or time.time() - info["at"] > (10 if info.get("error") else 60):
            info = self._wled_probe(host)
            self._wled[host] = info
        label = self._label(o, f"WLED {host}")
        if info.get("error"):
            return _Sink(o, label, 0, error=info["error"])
        return _Sink(o, label, info["count"], lambda colors: self._wled_send(info["addr"], colors))

    @staticmethod
    def _wled_probe(host):
        try:
            data = json.loads(urllib.request.urlopen(f"http://{host}/json/info", timeout=1.5).read())
            count = int(data.get("leds", {}).get("count", 0))
            if not count:
                return {"at": time.time(), "error": "WLED reports no LEDs"}
            ip = socket.gethostbyname(host.split(":")[0])
            return {"at": time.time(), "count": count, "addr": (ip, WLED_UDP_PORT), "error": None}
        except Exception as e:
            return {"at": time.time(), "error": f"WLED not reachable ({e.__class__.__name__})"}

    def _wled_send(self, addr, colors):
        """WLED realtime UDP, DNRGB: [4, timeout_s, start_hi, start_lo, r, g, b, ...], 489 LEDs per packet."""
        for start in range(0, len(colors), 489):
            pkt = bytearray([4, WLED_TIMEOUT_S, start >> 8, start & 0xFF])
            for r, g, b in colors[start:start + 489]:
                pkt += bytes((r, g, b))
            self._udp.sendto(pkt, addr)
