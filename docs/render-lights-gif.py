"""Render docs/lights.gif: SparkCade's real light engine reacting to a scripted LỘN XỘN session.

The colours come from rgb.LightEngine itself (layout, music effect, game-event reactions). Only the
clock, the audio meter and the game are simulated. Needs Pillow and numpy:

    python3 -m venv /tmp/gifenv && /tmp/gifenv/bin/pip install Pillow numpy
    /tmp/gifenv/bin/python docs/render-lights-gif.py
"""
import math
import os
import sys
import types

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rootfs", "opt", "sparkcade"))
import rgb  # noqa: E402

FPS, W, H = 15, 720, 400
OUT_W, COLORS = 600, 255
BPM_GAP = 60 / 125


# ------------------------------------------------------------ simulated world
class Clock:
    t = 0.0


rgb.time = types.SimpleNamespace(time=lambda: Clock.t, monotonic=lambda: Clock.t)


class FakeAudio:
    """Kick drum at 125 BPM while a song plays."""
    song = None

    def snapshot(self):
        t = Clock.t
        if self.song is None or t < self.song[0] or t > self.song[1]:
            return {"level": 0.0, "beats": 0, "last_beat": -10, "running": True, "error": None}
        n = int((t - self.song[0]) / BPM_GAP)
        last = self.song[0] + n * BPM_GAP
        level = 0.3 + 0.5 * math.exp(-(t - last) / 0.22) + 0.05 * math.sin(t * 7.3)
        return {"level": level, "beats": n, "last_beat": last, "running": True, "error": None}

    def set_sensitivity(self, *_):
        pass

    ensure_running = stop = set_sensitivity


# Cabinet layout: one track looping left side (up) -> marquee -> right side (down) -> underglow.
SIZES = {"left": 22, "marquee": 34, "right": 22, "underglow": 30}
CFG = {
    "outputs": [{"id": k, "type": "openrgb", "target": k, "role": k if k != "left" else "left",
                 "reverse": False, "enabled": True, "override": None} for k in SIZES],
    "game_events": {"enabled": True, "follow_color": True, "reactions": {
        "start": {"fx": "none", "color": ""}, "score": {"fx": "pulse", "color": ""},
        "hit": {"fx": "flash", "color": "#ff2a3a"}, "power": {"fx": "sweep", "color": ""},
        "level": {"fx": "chase", "color": ""}, "over": {"fx": "fade", "color": "#003a40"}}},
}
IDLE = {"effect": "rainbow", "color": "#ff00aa", "brightness": 70, "speed": 40}
ACTIVE = {"effect": "music", "color": "#00e5ff", "brightness": 90, "speed": 50}

engine = rgb.LightEngine()
engine.audio = FakeAudio()
engine.set(CFG, IDLE)
latest = {}
engine._resolve = lambda outs: [rgb._Sink(o, o["id"], SIZES[o["id"]],
                                          lambda c, k=o["id"]: latest.__setitem__(k, c)) for o in outs]

# (time, message or profile switch, caption, panel row)
START, END = 2.0, 11.6
SCRIPT = [(0.0, None, ("attract", "no game events: idle rainbow"), 0)]
SCRIPT.append((START, {"event": "start", "color": "#ff2bd6"}, ("song starts", '{event:"start", color:"#ff2bd6"}'), 1))
for i, t in enumerate([START + BPM_GAP * k for k in range(1, 6)]):
    SCRIPT.append((t, {"event": "score", "value": 250 * (i + 1)}, (f"score +{250 * (i + 1)}", f'{{event:"score", value:{250 * (i + 1)}}}'), 2))
SCRIPT += [
    (5.2, {"event": "hit"}, ("miss!", '{event:"hit"}'), 3),
    (5.75, {"event": "score", "value": 300}, ("score +300", '{event:"score", value:300}'), 2),
    (6.3, {"event": "hit"}, ("miss!", '{event:"hit"}'), 3),
    (7.0, {"event": "power", "value": 100}, ("PEAK ×100", '{event:"power", value:100}'), 4),
    (8.5, {"event": "level", "value": 1009670}, ("song cleared", '{event:"level", value:1009670}'), 5),
    (END, {"event": "over"}, ("game over", '{event:"over"}'), 6),
    (END + 0.1, {"event": "color", "color": "#00e5ff"}, None, None),
    (15.6, "idle", ("attract", "back to the idle rainbow"), 0),
]
DURATION = 17.2
engine.audio.song = (START, END)

ROWS = [("attract", "rainbow wave"), ("start", "fade to the song colour"), ("score", "pulse"),
        ("hit", "red flash"), ("power", "rainbow sweep"), ("level", "chase"), ("over", "slow fade")]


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
    d.text((px, 30), "Game events → lights", font=F_TITLE, fill=TXT)
    d.text((px, 60), "LỘN XỘN posts an event, SparkCade's engine reacts", font=F_SMALL, fill=DIM)
    d.text((px, H - 26), "Real engine output · simulated game and audio", font=F_SMALL, fill=DIM)
    return im


BASE = base_image()


def draw_frame(t, colors, caption, row):
    im = BASE.copy()
    # LED glow: LEDs on a black layer, blurred, added on top.
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    g = ImageDraw.Draw(glow)
    for k, pts in LED_POS.items():
        for (x, y), c in zip(pts, colors.get(k, [])):
            r = 9 if k != "underglow" else 12
            g.ellipse((x - r, y - r, x + r, y + r), fill=c)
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
    # Screen: what the game just sent.
    title, msg = caption
    d.text(((CX0 + CX1) / 2, CY0 + 130), title, font=F_SCREEN, fill=TXT, anchor="mm")
    d.text(((CX0 + CX1) / 2, CY0 + 168), msg, font=F_MONO, fill=CYAN, anchor="mm")
    # Panel rows.
    px, y0 = 392, 92
    for i, (ev, fx) in enumerate(ROWS):
        y = y0 + i * 38
        on = i == row
        d.rounded_rectangle((px, y, W - 24, y + 32), 8, fill=(28, 34, 52) if on else PANEL, outline=CYAN if on else LINE)
        d.text((px + 12, y + 16), ev, font=F_ROW, fill=CYAN if on else TXT, anchor="lm")
        d.text((px + 92, y + 16), "→ " + fx, font=F_ROW2, fill=TXT if on else DIM, anchor="lm")
    return im


# ------------------------------------------------------------ run
frames, script = [], list(SCRIPT)
caption, row = None, 0
for f in range(int(DURATION * FPS)):
    Clock.t = t = f / FPS
    while script and script[0][0] <= t + 1e-9:
        _, what, cap, r = script.pop(0)
        if what == "idle":
            engine.set(CFG, IDLE)
        elif isinstance(what, dict):
            if what["event"] == "start":
                engine.set(CFG, ACTIVE)  # the daemon switches to the playing profile on activity
            engine.game_event(rgb.validate_event(what))
        if cap:
            caption, row = cap, r
    cfg, prof, fx, _, _ = engine.frame_inputs(t)
    engine._draw([o for o in cfg["outputs"] if o["enabled"]], prof, fx)
    frames.append(draw_frame(t, latest, caption, row))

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
