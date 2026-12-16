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
while without input. For sound effects, "speed" is the beat sensitivity.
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

SOUND_EFFECTS = ["music", "spectrum", "beatpulse", "beatchase", "ripple", "sparkle", "beatflash", "soundmix"]
PATTERNS = ["static", "breathe", "colorloop", "rainbow", "comet", "theater", "twinkle", "fire", "spotlight",
            "blink", "strobe", "off"]
EFFECTS = SOUND_EFFECTS + PATTERNS
ANIMATED = set(EFFECTS) - {"static", "off"}
MIX = ["music", "beatchase", "spectrum", "ripple", "sparkle"]  # "soundmix" rotates through these
MIX_BEATS = 32
ROLES = ["marquee", "left", "right", "top", "panel", "underglow", "speakers", "spotlight", "other"]
OUTPUT_TYPES = ["wled", "openrgb"]
# Game events (off by default: Unity Spark games can't send these yet): a game can post {source: "sparkcade", v: 1, event, value?, color?} to the wrapper page.
GAME_EVENTS = ["start", "score", "hit", "power", "level", "over"]
REACTIONS = ["none", "flash", "pulse", "sweep", "chase", "fade"]
REACTION_S = {"flash": 0.4, "pulse": 0.45, "sweep": 1.1, "chase": 3.0, "fade": 4.0}
GAME_COLOR_FADE_S = 0.5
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


def _game_events(g):
    out = {}
    for k in ("enabled", "follow_color"):
        if k in g:
            out[k] = bool(g[k])
    if "reactions" in g:
        out["reactions"] = {}
        for ev, r in g["reactions"].items():
            if ev not in GAME_EVENTS:
                raise ValueError("unknown game event")
            if r.get("fx") not in REACTIONS:
                raise ValueError("unknown light reaction")
            color = str(r.get("color") or "")
            if color and not HEX_RE.fullmatch(color):
                raise ValueError("color must be #RRGGBB")
            out["reactions"][ev] = {"fx": r["fx"], "color": "#" + color.lstrip("#").lower() if color else ""}
    return out


def validate_event(m):
    """Check a message from the game. Returns {event, value, color} or raises ValueError."""
    ev = m.get("event")
    if ev not in GAME_EVENTS and ev != "color":
        raise ValueError("unknown game event")
    out = {"event": ev, "value": None, "color": None}
    if m.get("value") is not None:
        out["value"] = max(0, min(10**9, int(m["value"])))
    if m.get("color"):
        if not HEX_RE.fullmatch(str(m["color"])):
            raise ValueError("color must be #RRGGBB")
        out["color"] = "#" + m["color"].lstrip("#").lower()
    return out


def validate(patch):
    out = {}
    if "game_events" in patch:
        out["game_events"] = _game_events(patch["game_events"])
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
    if effect in SOUND_EFFECTS:
        return _render_sound(effect, base, bright, n, t, audio or {})
    return _render_pattern(effect, base, bright, n, t, profile.get("speed", 50) / 100)


def _comet(n, head, tail):
    """Yield (index, strength) for a comet whose head is at `head`, fading over `tail` LEDs."""
    for i in range(max(0, math.ceil(head - tail)), min(n, int(head) + 1)):
        yield i, 1 - (head - i) / tail


def _rand(a, b):
    """Repeatable pseudo-random 0..1, so twinkles need no stored state."""
    x = (a * 374761393 + b * 668265263) & 0xFFFFFFFF
    x = ((x ^ (x >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((x ^ (x >> 16)) & 0xFFFF) / 65535


def _twinkle(n, t, rate, density):
    """Per-LED brightness 0..1: random LEDs swell and fade, each on its own phase."""
    out = []
    for i in range(n):
        p = t * rate + _rand(i, 7)
        out.append(math.sin(math.pi * (p % 1)) ** 2 if _rand(i, int(p)) < density else 0.0)
    return out


def _render_pattern(effect, base, bright, n, t, speed):
    """Patterns that run on their own clock, without sound."""
    period = 0.6 + (1 - speed) * 6
    if effect == "strobe":
        gap = 1 / (0.5 + 2.5 * speed)  # 0.5 to 3 flashes per second, never faster
        return [_scale(base, bright if t % gap < 0.08 else 0)] * n
    if effect == "twinkle":
        return [_scale(base, bright * (0.06 + 0.94 * k)) for k in _twinkle(n, t, 0.4 + 2 * speed, 0.4)]
    if effect == "fire":
        out = []
        for i in range(n):
            p = t * (4 + 8 * speed) + _rand(i, 3)
            a, b, f = _rand(i, int(p)), _rand(i, int(p) + 1), p % 1
            heat = 0.25 + 0.75 * (a + (b - a) * f)
            out.append(_scale((255, 130 * heat * heat, 12 * heat), bright * heat))
        return out
    if n == 1:  # moving patterns have nowhere to go on a single lamp: breathe instead
        return [_scale(base, bright * (0.15 + 0.85 * (0.5 - 0.5 * math.cos(2 * math.pi * t / period))))]
    if effect == "theater":
        step = int(t * (3 + 12 * speed))
        return [_scale(base, bright if (i - step) % 4 == 0 else bright * 0.04) for i in range(n)]
    if effect == "comet":
        out, tail = [_scale(base, bright * 0.03)] * n, max(3, n * 0.25)
        for i, k in _comet(n, (t / period % 1) * (n + tail), tail):
            out[i] = _scale(base, bright * max(0.03, k * k))
        return out
    # spotlight: a soft beam sweeping back and forth
    centre, width = (0.5 - 0.5 * math.cos(2 * math.pi * t / (period * 1.5))) * (n - 1), max(1.5, n * 0.08)
    return [_mix_white(_scale(base, bright * max(0.03, k)), 0.35 * bright * k * k)
            for k in (math.exp(-((i - centre) / width) ** 2) for i in range(n))]


def _render_sound(effect, base, bright, n, t, audio):
    """Patterns driven by the game's sound."""
    level, beats = audio.get("level", 0.0), audio.get("beats", 0)
    since_beat = t - audio.get("last_beat", -10)
    # Full-cabinet flashes use the thinned beat (at most 3 per second).
    since_flash = t - audio.get("last_flash", audio.get("last_beat", -10))
    pulse = math.exp(-since_flash / 0.14) if since_flash >= 0 else 0.0
    if level < 0.02 and since_beat > 4:  # quiet menu or muted: glow gently rather than go dark
        return [_scale(base, bright * (0.16 - 0.08 * math.cos(t * 1.5)))] * n
    if effect == "soundmix":
        effect = MIX[beats // MIX_BEATS % len(MIX)]

    color = _hue_shift(base, beats * 0.07)  # every beat nudges the colour
    if effect == "beatflash":
        return [_scale((255, 255, 255), bright * pulse) if pulse > 0.25 else _scale(base, bright * 0.06)] * n
    if effect == "beatpulse":
        k = math.exp(-since_flash / 0.25) if since_flash >= 0 else 0.0
        return [_scale(color, bright * (0.08 + 0.92 * k))] * n
    if n == 1:  # a single lamp or spotlight: loudness plus a kick on the beat
        k = 0.12 + 0.88 * max(level, pulse)
        return [_mix_white(_scale(color, bright * k), pulse * 0.35 * bright)]
    if effect == "spectrum":  # bass in the middle, mids around it, treble at both ends
        bands = audio.get("bands", [level] * 3)
        cols = [_scale(_hue_shift(base, h), bright * (0.04 + 0.96 * b * b)) for h, b in zip((0, 0.33, 0.66), bands)]
        return [cols[min(2, int(abs(i - (n - 1) / 2) / (n / 2) * 3))] for i in range(n)]
    if effect in ("beatchase", "ripple"):
        out = [_scale(base, bright * (0.03 + 0.12 * level))] * n
        for num, at in audio.get("beat_times", [(beats, t - since_beat)]):
            dt = t - at
            if not 0 <= dt < 1.2:
                continue
            c = _hue_shift(base, num * 0.07)
            if effect == "beatchase":  # each beat launches a comet along the track
                tail = max(3, n * 0.15)
                hits = _comet(n, dt / 1.2 * (n + tail), tail)
            else:                      # each beat sends a ring out from the middle
                ring, w, fade = dt / 0.9 * (n / 2), max(1.5, n * 0.05), max(0.0, 1 - dt / 1.2)
                hits = ((i, fade * math.exp(-((abs(i - (n - 1) / 2) - ring) / w) ** 2)) for i in range(n))
            for i, k in hits:
                out[i] = _mix(out[i], _scale(c, bright), k)
        return out
    if effect == "sparkle":  # bass glow with treble glitter on top
        bass, _, treble = audio.get("bands", [level] * 3)
        glow = _scale(color, bright * (0.05 + 0.45 * bass))
        white = _scale((255, 255, 255), bright)
        return [_mix(glow, white, k * treble) for k in _twinkle(n, t, 5, 0.1 + 0.4 * treble)]

    # music: VU meter from the centre of the track outward, flash on the beat.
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


def _mix(a, b, k):
    k = max(0.0, min(1.0, k))
    return tuple(int(a[i] + (b[i] - a[i]) * k + 0.5) for i in range(3))


def overlay(frame, fx, now):
    """Draw game-event reactions on top of a track frame. fx: {kind: {t, color, value}}."""
    n = len(frame)
    if not n:
        return frame
    out = list(frame)
    for kind, f in fx.items():
        dt, col, value = now - f["t"], f["color"], f.get("value") or 0
        if dt < 0 or dt > REACTION_S[kind]:
            continue
        if kind == "flash":       # quick full-track flash
            k = 1.0 if dt < 0.06 else math.exp(-(dt - 0.06) / 0.08)
            out = [_mix(px, col, k) for px in out]
        elif kind == "pulse":     # brightness bump, bigger for more points, capped so 20/s doesn't strobe
            k = min(0.55, 0.2 + math.log10(value + 1) * 0.1) * math.exp(-dt / 0.12)
            out = [_mix(px, col, k) for px in out]
        elif kind == "sweep":     # rainbow band running along the track
            w, strength = 0.3, min(1.0, 0.7 + value / 1000)
            head = dt / 1.0 * (1 + w)
            for i in range(n):
                d = head - i / n
                if 0 <= d <= w:
                    out[i] = _mix(out[i], _hsv(i / n + dt), strength * (1 - d / w))
        elif kind == "chase":     # marching dots in the colour, for a win
            env = 1.0 if dt < 2.5 else (3.0 - dt) / 0.5
            step = int(dt * 24)
            for i in range(n):
                out[i] = _mix(out[i], col, 0.95 * env) if (i - step) % 6 < 2 else _scale(out[i], 1 - 0.6 * env)
        elif kind == "fade":      # slow fade to a dim colour and back
            k = 0.85 * (dt / 1.5 if dt < 1.5 else 1.0 if dt < 3.0 else (4.0 - dt))
            out = [_mix(px, col, k) for px in out]
    return out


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
        self._fx = {}              # active game-event reactions
        self._game = {"color": None, "prev": None, "at": 0.0, "last": None, "count": 0}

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

    def game_event(self, m):
        """React to a validated game message (see validate_event)."""
        now = time.time()
        with self.lock:
            g, ge = self._game, self.rgb_cfg.get("game_events", {})
            g["last"], g["count"] = dict(m, at=now), g["count"] + 1
            if not ge.get("enabled", False):
                return
            if m["color"] and ge.get("follow_color", True) and m["color"] != g["color"]:
                g["prev"], g["color"], g["at"] = (self._game_color(now) or self.profile.get("color") or m["color"]), m["color"], now
            r = ge.get("reactions", {}).get(m["event"])
            if r and r["fx"] != "none":
                self._fx[r["fx"]] = {"t": now, "color": r["color"] or None, "value": m["value"]}
        self.wake.set()

    def _game_color(self, now):
        g = self._game
        if not g["color"]:
            return None
        k = min(1.0, (now - g["at"]) / GAME_COLOR_FADE_S)
        return "#%02x%02x%02x" % _mix(hex_rgb(g["prev"]), hex_rgb(g["color"]), k)

    def live(self):
        snap = self.audio.snapshot()
        return {"level": round(snap["level"], 3), "bands": [round(b, 3) for b in snap["bands"]], "beats": snap["beats"], "running": snap["running"],
                "audio_error": snap["error"], "status": self.status, "error": self.error,
                "outputs": self.outputs_status, "preview": self.preview,
                "game": {"count": self._game["count"], "color": self._game["color"],
                         "last": dict(self._game["last"], ago=round(time.time() - self._game["last"]["at"], 1))
                         if self._game["last"] else None}}

    # -------------------------------------------------- loop
    def frame_inputs(self, now):
        """Settings for the frame at `now`: (cfg, profile with game colour, active reactions, version, fading)."""
        with self.lock:
            cfg, prof, version = self.rgb_cfg, self.profile, self.version
            ge = cfg.get("game_events", {})
            if not ge.get("enabled", False):
                self._fx.clear()
            game_color = self._game_color(now) if ge.get("enabled", False) and ge.get("follow_color", True) else None
            if game_color and prof.get("color"):
                prof = dict(prof, color=game_color)
            self._fx = {k: f for k, f in self._fx.items() if now - f["t"] <= REACTION_S[k]}
            fading = game_color is not None and now - self._game["at"] < GAME_COLOR_FADE_S
            return cfg, prof, dict(self._fx), version, fading

    def run(self):
        while True:
            cfg, prof, fx, version, fading = self.frame_inputs(time.time())
            outputs = [o for o in cfg.get("outputs", []) if o.get("enabled", True)]
            effects = {self._profile_for(o, prof).get("effect") for o in outputs}

            if effects & set(SOUND_EFFECTS):
                music_prof = prof if prof.get("effect") in SOUND_EFFECTS else next(
                    p for p in (self._profile_for(o, prof) for o in outputs) if p["effect"] in SOUND_EFFECTS)
                self.audio.set_sensitivity(music_prof.get("speed", 50))
                self.audio.ensure_running()
            else:
                self.audio.stop()

            try:
                self._draw(outputs, prof, fx)
            except Exception as e:  # never let lighting take the kiosk down
                self.error, self.status = str(e) or e.__class__.__name__, "Lighting error"
            self._applied = version

            self.wake.wait(1 / FPS if effects & ANIMATED or fx or fading else IDLE_FRAME_S)
            self.wake.clear()

    @staticmethod
    def _profile_for(output, prof):
        return {**prof, **output["override"]} if output.get("override") else prof

    def _draw(self, outputs, prof, fx=None):
        now = time.time()
        snap = self.audio.snapshot()
        to_wall = now - time.monotonic()  # the analyzer uses the monotonic clock
        snap = dict(snap, last_beat=snap["last_beat"] + to_wall, last_flash=snap["last_flash"] + to_wall,
                    beat_times=[(num, at + to_wall) for num, at in snap["beat_times"]])
        sinks = self._resolve(outputs)

        # Spotlights are lamps, not strips: each shows one colour and stays out of the track.
        def is_spot(s):
            return s.output.get("role") == "spotlight"
        show = [s for s in sinks if s.n and not s.output.get("override") and not is_spot(s)]
        frame = render(prof, sum(s.n for s in show), now, snap)
        if fx:
            base = hex_rgb(prof.get("color", "#ffffff"))
            fx = {k: dict(f, color=hex_rgb(f["color"]) if f["color"] else base) for k, f in fx.items()}
            frame = overlay(frame, fx, now)
        pos, frames = 0, {}
        for s in show:
            frames[s] = frame[pos:pos + s.n]
            pos += s.n
        for s in sinks:
            if s.n and is_spot(s):
                frames[s] = render(self._profile_for(s.output, prof), 1, now, snap) * s.n
            elif s.n and s.output.get("override"):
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
