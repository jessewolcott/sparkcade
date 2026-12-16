"""Render docs/lights.gif: SparkCade's real light engine playing its sound effects and patterns.

A synthesized drum track goes through the real audio.Analyzer and rgb.LightEngine; only the clock and
the cabinet drawing are simulated. Needs Pillow and numpy:

    python3 -m venv /tmp/gifenv && /tmp/gifenv/bin/pip install Pillow numpy
    /tmp/gifenv/bin/python docs/render-lights-gif.py
"""
import array
import math
import os
import random
import sys
import types

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rootfs", "opt", "sparkcade"))
import audio  # noqa: E402
import rgb  # noqa: E402

FPS, W, H = 15, 720, 400
OUT_W, COLORS = 600, 255
BPM = 125
SCENE_S = 2.4


# ------------------------------------------------------------ simulated world
class Clock:
    t = 0.0


rgb.time = types.SimpleNamespace(time=lambda: Clock.t, monotonic=lambda: Clock.t)


# (effect, colour, panel text). Sound effects first, then patterns that need no sound.
SCENES = [
    ("music", "#00e5ff", "VU meter"), ("spectrum", "#ff2a3a", "bass / mids / treble"),
    ("beatchase", "#00e5ff", "a comet per beat"), ("ripple", "#ff2bd6", "a ring per beat"),
    ("sparkle", "#7a3cff", "bass glow, treble glitter"), ("beatpulse", "#00e5ff", "pulse on the beat"),
    ("spotlight", "#ffd070", "sweeping beam"), ("comet", "#39ff88", "running comet"), ("fire", "#ff6a00", "flicker"),
]
DURATION = SCENE_S * len(SCENES)


def synth(seconds):
    """Kick on the beat, hi-hat on the off-beat, and a melody."""
    rnd, beat, pcm = random.Random(1), 60 / BPM, array.array("h")
    for i in range(int(seconds * audio.RATE)):
        t = i / audio.RATE
        tb, th = t % beat, (t + beat / 2) % beat
        x = 0.75 * math.sin(2 * math.pi * 55 * tb) * math.exp(-tb * 18)
        x += 0.35 * (rnd.random() * 2 - 1) * math.exp(-th * 30)
        x += 0.14 * math.sin(2 * math.pi * 440 * 2 ** (int(t / beat * 2) % 5 * 2 / 12) * t) * math.exp(-(t % (beat / 2)) * 6)
        pcm.append(int(max(-1, min(1, x)) * 30000))
    return pcm


class SongMeter:
    """Feeds the song through the real analyzer up to the current frame."""
    LEAD = 2.0  # seconds of music before the first frame, so the analyzer has settled

    def __init__(self):
        self.analyzer, self.pcm, self.pos = audio.Analyzer(), synth(DURATION + self.LEAD + 1), 0

    def snapshot(self):
        a = self.analyzer
        while self.pos / audio.RATE - self.LEAD < Clock.t:
            a.feed(self.pcm[self.pos:self.pos + audio.CHUNK], self.pos / audio.RATE - self.LEAD)
            self.pos += audio.CHUNK
        return {"level": a.level, "bands": list(a.bands), "last_beat": a.last_beat, "last_flash": a.last_flash,
                "beats": a.beats, "beat_times": list(a.beat_times), "running": True, "error": None}


# Cabinet layout: one track looping left side (up) -> marquee -> right side (down) -> underglow.
SIZES = {"left": 22, "marquee": 34, "right": 22, "underglow": 30, "spot": 2}
CFG = {"outputs": [{"id": k, "type": "openrgb", "target": k, "role": "spotlight" if k == "spot" else k,
                    "reverse": False, "enabled": True, "override": None} for k in SIZES]}


engine = rgb.LightEngine()
engine.audio = SongMeter()
latest = {}
engine._resolve = lambda outs: [rgb._Sink(o, o["id"], SIZES[o["id"]],
                                          lambda c, k=o["id"]: latest.__setitem__(k, c)) for o in outs]


# ------------------------------------------------------------ drawing
def font(size, bold=True, mono=False):
    names = (["/System/Library/Fonts/Menlo.ttc"] if mono else
             ["/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf"])
    for n in names + ["DejaVuSans-Bold.ttf"]:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            pass
    return ImageFont.load_default()


F_TITLE, F_ROW, F_ROW2, F_SCREEN, F_MONO, F_SMALL = font(22), font(16), font(15, False), font(21), font(10, mono=True), font(12, False)
BG, PANEL, LINE, DIM, TXT, CYAN = (11, 13, 20), (20, 23, 34), (40, 45, 64), (128, 134, 160), (236, 238, 245), (0, 229, 255)

# Cabinet geometry
CX0, CX1, CY0, CY1 = 90, 330, 34, 352
LED_POS = {
    "left": [(CX0 - 9, CY1 - 14 - i * (CY1 - CY0 - 28) / (SIZES["left"] - 1)) for i in range(SIZES["left"])],
    "marquee": [(CX0 + 18 + i * (CX1 - CX0 - 36) / (SIZES["marquee"] - 1), CY0 + 54) for i in range(SIZES["marquee"])],
    "right": [(CX1 + 9, CY0 + 14 + i * (CY1 - CY0 - 28) / (SIZES["right"] - 1)) for i in range(SIZES["right"])],
    "underglow": [(CX1 - 10 - i * (CX1 - CX0 - 20) / (SIZES["underglow"] - 1), CY1 + 10) for i in range(SIZES["underglow"])],
}


def base_image():
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((CX0, CY0, CX1, CY1), 14, fill=(22, 25, 38), outline=LINE, width=2)
    d.rounded_rectangle((CX0 + 14, CY0 + 10, CX1 - 14, CY0 + 50), 8, fill=(16, 18, 28))            # marquee
    d.rounded_rectangle((CX0 + 22, CY0 + 70, CX1 - 22, CY0 + 220), 8, fill=(5, 6, 10), outline=LINE)  # screen
    d.polygon([(CX0 + 6, CY0 + 236), (CX1 - 6, CY0 + 236), (CX1 + 4, CY0 + 270), (CX0 - 4, CY0 + 270)], fill=(30, 34, 50))
    for i, x in enumerate([CX0 + 70, CX0 + 120, CX0 + 160, CX0 + 200]):
        d.ellipse((x - 9, CY0 + 245, x + 9, CY0 + 261), fill=[(255, 43, 214), CYAN, (255, 200, 0), (120, 255, 120)][i])
    d.ellipse((CX0 + 26, CY0 + 241, CX0 + 44, CY0 + 259), fill=(60, 64, 84))
    d.line((CX0 + 35, CY0 + 250, CX0 + 35, CY0 + 236), fill=(120, 124, 150), width=4)
    # Right panel
    px = 392
    d.text((px, 22), "Lights that follow the sound", font=F_TITLE, fill=TXT)
    d.text((px, 52), "Works with any game: SparkCade listens to the audio", font=F_SMALL, fill=DIM)
    d.text((px, H - 26), "Real engine output · synthesized music", font=F_SMALL, fill=DIM)
    return im


BASE = base_image()


def draw_frame(colors, row):
    im = BASE.copy()
    # LED glow: LEDs on a black layer, blurred, added on top.
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    g = ImageDraw.Draw(glow)
    for k, pts in LED_POS.items():
        for (x, y), c in zip(pts, colors.get(k, [])):
            r = 9 if k != "underglow" else 12
            g.ellipse((x - r, y - r, x + r, y + r), fill=c)
    lamp = colors.get("spot", [(0, 0, 0)])[0]
    for x, lean in ((CX0 - 44, -14), (CX1 + 44, 14)):
        g.polygon([(x - 7, 42), (x + 7, 42), (x + lean + 22, 240), (x + lean - 22, 240)], fill=tuple(int(v * 0.3) for v in lamp))
    # Marquee panel is backlit by its strip; the floor by the underglow.
    mq = colors.get("marquee", [(0, 0, 0)])
    avg = tuple(int(sum(c[i] for c in mq) / len(mq)) for i in range(3))
    g.rounded_rectangle((CX0 + 16, CY0 + 12, CX1 - 16, CY0 + 48), 8, fill=tuple(int(v * 0.55) for v in avg))
    ug = colors.get("underglow", [])
    for (x, y), c in zip(LED_POS["underglow"], ug):
        g.ellipse((x - 18, y + 8, x + 18, y + 30), fill=tuple(int(v * 0.8) for v in c))
    halo = np.asarray(glow.filter(ImageFilter.GaussianBlur(9)), dtype=np.float32)
    out = np.asarray(im, dtype=np.float32) + halo * 1.4 + np.asarray(glow.filter(ImageFilter.GaussianBlur(2)), dtype=np.float32) * 0.6
    im = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    for k, pts in LED_POS.items():  # crisp LED cores
        for (x, y), c in zip(pts, colors.get(k, [])):
            core = tuple(min(255, int(v * 0.6 + 100 * (max(c) > 30))) for v in c)
            d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=core)
    d.text(((CX0 + CX1) / 2, CY0 + 30), "LỘN XỘN", font=font(20), fill=(255, 255, 255), anchor="mm")
    # Spotlights: two lamps above the cabinet.
    lamp = colors.get("spot", [(0, 0, 0)])[0]
    for x in (CX0 - 44, CX1 + 44):
        d.rounded_rectangle((x - 10, 22, x + 10, 40), 4, fill=(60, 64, 84))
        d.ellipse((x - 8, 34, x + 8, 46), fill=lamp)
    # Screen: what the analyzer hears.
    mid, snap = (CX0 + CX1) / 2, engine.audio.snapshot()
    d.text((mid, CY0 + 92), "♪ game audio", font=F_ROW2, fill=DIM, anchor="mm")
    for i, (name, v) in enumerate(zip(("bass", "mids", "treble"), snap["bands"])):
        x = mid - 52 + i * 52
        d.rectangle((x - 14, CY0 + 190 - 80 * v, x + 14, CY0 + 190), fill=(CYAN, (122, 60, 255), (255, 43, 214))[i])
        d.text((x, CY0 + 203), name, font=F_SMALL, fill=DIM, anchor="mm")
    # Panel rows.
    px, y0 = 392, 78
    for i, (effect, _, text) in enumerate(SCENES):
        y, on = y0 + i * 32, i == row
        d.rounded_rectangle((px, y, W - 24, y + 28), 8, fill=(28, 34, 52) if on else PANEL, outline=CYAN if on else LINE)
        d.text((px + 12, y + 14), effect, font=F_ROW, fill=CYAN if on else TXT, anchor="lm")
        d.text((px + 116, y + 14), text, font=F_ROW2, fill=TXT if on else DIM, anchor="lm")
    return im


# ------------------------------------------------------------ run
frames, row = [], None
for f in range(int(DURATION * FPS)):
    Clock.t = f / FPS
    scene = min(len(SCENES) - 1, int(Clock.t / SCENE_S))
    if scene != row:
        row = scene
        engine.set(CFG, {"effect": SCENES[row][0], "color": SCENES[row][1], "brightness": 90, "speed": 75})
    cfg, prof, fx, _, _ = engine.frame_inputs(Clock.t)
    engine._draw(cfg["outputs"], prof, fx)
    frames.append(draw_frame(latest, row))

out = os.path.join(ROOT, "docs", "lights.gif")
small = [im.resize((OUT_W, OUT_W * H // W), Image.LANCZOS) for im in frames]
# One shared palette, so pixels that don't change keep the same index and the GIF only stores what moves.
# Built from every 4th frame, plus the exact UI colours so text and panels stay true.
picks = small[::4]
sample = Image.new("RGB", (OUT_W // 2, (small[0].height // 2) * len(picks)))
for i, im in enumerate(picks):
    sample.paste(im.resize((OUT_W // 2, im.height // 2)), (0, i * (im.height // 2)))
ui = [(255, 255, 255), TXT, DIM, CYAN, BG, PANEL, LINE, (28, 34, 52), (22, 25, 38), (5, 6, 10), (16, 18, 28), (30, 34, 50)]
colors = sample.quantize(colors=COLORS - len(ui), method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).getpalette()[:3 * (COLORS - len(ui))]
palette = Image.new("P", (1, 1))
palette.putpalette(colors + [v for c in ui for v in c] + [0] * (768 - len(colors) - 3 * len(ui)))
pal = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im in small]
pal[0].save(out, save_all=True, append_images=pal[1:], duration=1000 // FPS, loop=0, optimize=True, disposal=1)
print(out, len(frames), "frames", os.path.getsize(out) // 1024, "KB")
