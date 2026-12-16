"""Lighting tests: OpenRGB SDK client, audio beat detection, light engine, WLED streaming.

Run from the repository root:  python3 -m unittest discover -s tests -v
No hardware needed: OpenRGB and WLED are faked, and music is synthesized.
"""
import array
import json
import math
import os
import random
import shlex
import socket
import socketserver
import struct
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "rootfs", "opt", "sparkcade"))

import audio  # noqa: E402
import openrgb_sdk  # noqa: E402
import rgb  # noqa: E402


# --------------------------------------------------------------------------- fake OpenRGB
def s16(text):
    b = text.encode() + b"\0"
    return struct.pack("<H", len(b)) + b


def describe_controller(name, num_leds, proto, matrix=False):
    """Serialize a controller the way OpenRGB's RGBController::GetDeviceDescriptionData does."""
    d = struct.pack("<i", 4) + s16(name)
    if proto >= 1:
        d += s16("Vendor")
    d += s16("desc") + s16("1.0") + s16("SN123") + s16("HID: /dev/hidraw0")
    modes = [("Direct", 0, []), ("Static", 1, [0x00FF00]), ("Rainbow Wave", 2, [])]
    d += struct.pack("<Hi", len(modes), 0)
    for mname, value, colors in modes:
        d += s16(mname) + struct.pack("<iIII", value, 0x1F, 0, 100)
        if proto >= 3:
            d += struct.pack("<II", 0, 255)
        d += struct.pack("<III", 1, 1, 50)  # colors min/max, speed
        if proto >= 3:
            d += struct.pack("<I", 255)
        d += struct.pack("<II", 0, 1)  # direction, color mode
        d += struct.pack("<H", len(colors)) + b"".join(struct.pack("<I", c) for c in colors)
    zones = [("Strip", num_leds - 4 if matrix else num_leds)] + ([("Matrix", 4)] if matrix else [])
    d += struct.pack("<H", len(zones))
    for zname, count in zones:
        d += s16(zname) + struct.pack("<iIII", 1, 0, 300, count)
        if zname == "Matrix":
            mm = struct.pack("<II", 2, 2) + struct.pack("<4I", 0, 1, 2, 3)
            d += struct.pack("<H", len(mm)) + mm
        else:
            d += struct.pack("<H", 0)
        if proto >= 4:
            d += struct.pack("<H", 0)  # segments
    d += struct.pack("<H", num_leds)
    for i in range(num_leds):
        d += s16(f"LED {i}") + struct.pack("<I", i)
    d += struct.pack("<H", num_leds) + b"\0\0\0\0" * num_leds
    return struct.pack("<I", 4 + len(d)) + d


class FakeOpenRGB:
    def __init__(self, devices, server_proto=4, port=0):
        self.devices = devices  # list of (name, leds, matrix)
        self.server_proto = server_proto
        self.frames = []        # (dev, [(r,g,b)...])
        self.custom_mode = set()
        self.client_name = None
        self.size_errors = 0
        self.conns = []
        fake = self

        class H(socketserver.BaseRequestHandler):
            def handle(self):
                fake.conns.append(self.request)
                proto = 0
                while True:
                    try:
                        hdr = self._exact(16)
                    except ConnectionError:
                        return
                    magic, dev, pid, size = struct.unpack("<4sIII", hdr)
                    assert magic == b"ORGB"
                    data = self._exact(size) if size else b""
                    if pid == 40:
                        if fake.server_proto == 0:
                            continue  # protocol 0 servers ignore this
                        proto = min(struct.unpack("<I", data)[0], fake.server_proto)
                        self._reply(0, 40, struct.pack("<I", fake.server_proto))
                    elif pid == 50:
                        fake.client_name = data.rstrip(b"\0").decode()
                    elif pid == 0:
                        self._reply(0, 0, struct.pack("<I", len(fake.devices)))
                    elif pid == 1:
                        p = struct.unpack("<I", data)[0] if len(data) == 4 else 0
                        name, leds, matrix = fake.devices[dev]
                        self._reply(dev, 1, describe_controller(name, leds, p, matrix))
                    elif pid == 1100:
                        fake.custom_mode.add(dev)
                    elif pid == 1050:
                        dsize, n = struct.unpack("<IH", data[:6])
                        if dsize != size:
                            fake.size_errors += 1
                        cols = [tuple(data[6 + 4 * i: 9 + 4 * i]) for i in range(n)]
                        fake.frames.append((dev, cols))

            def _exact(self, n):
                buf = b""
                while len(buf) < n:
                    c = self.request.recv(n - len(buf))
                    if not c:
                        raise ConnectionError
                    buf += c
                return buf

            def _reply(self, dev, pid, data):
                self.request.sendall(struct.pack("<4sIII", b"ORGB", dev, pid, len(data)) + data)

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", port), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def notify_hotplug(self, new_devices):
        self.devices = new_devices
        for c in self.conns:
            c.sendall(struct.pack("<4sIII", b"ORGB", 0, 100, 0))

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


# --------------------------------------------------------------------------- synthetic music
def synth(seconds, bpm=120, rate=audio.RATE, kick=True, volume=1.0, seed=1):
    """Kick drum on every beat plus hi-hat noise, as 16-bit samples."""
    rnd = random.Random(seed)
    out = array.array("h")
    beat_len = 60 / bpm
    for i in range(int(seconds * rate)):
        t = i / rate
        tb = t % beat_len
        x = 0.0
        if kick and tb < 0.15:
            x += 0.8 * math.sin(2 * math.pi * 55 * tb) * math.exp(-tb * 25)
        x += 0.06 * (rnd.random() * 2 - 1)            # hi-hat / noise floor
        x += 0.08 * math.sin(2 * math.pi * 440 * t)    # melody-ish tone
        out.append(int(max(-1, min(1, x * volume)) * 30000))
    return out


def run_analyzer(samples):
    a = audio.Analyzer()
    t = 0.0
    levels = []
    for i in range(0, len(samples), audio.CHUNK):
        chunk = samples[i:i + audio.CHUNK]
        a.feed(chunk, t)
        levels.append(a.level)
        t += len(chunk) / audio.RATE
    return a, levels


# --------------------------------------------------------------------------- tests
class OpenRGBClientTest(unittest.TestCase):
    def test_parse_all_protocol_versions(self):
        for proto in range(0, 4):
            for matrix in (False, True):
                blob = describe_controller("Corsair Lighting Node Core", 40, proto, matrix)
                self.assertEqual(openrgb_sdk.parse_controller(blob, proto),
                                 ("Corsair Lighting Node Core", 40), (proto, matrix))

    def test_connect_enumerate_update(self):
        fake = FakeOpenRGB([("Node Core", 40, False), ("Keyboard", 104, True), ("Empty", 0, False)])
        try:
            c = openrgb_sdk.OpenRGBClient(port=fake.port)
            c.connect()
            self.assertEqual(c.proto, 3)
            self.assertEqual(fake.client_name, "SparkCade")
            self.assertEqual([(d.name, d.num_leds) for d in c.devices], [("Node Core", 40), ("Keyboard", 104)])
            time.sleep(0.1)
            self.assertEqual(fake.custom_mode, {0, 1})  # devices with LEDs put in direct mode
            c.update_leds(c.devices[1], [(255, 0, 10)] * 104)
            time.sleep(0.1)
            dev, cols = fake.frames[-1]
            self.assertEqual((dev, len(cols), cols[0]), (1, 104, (255, 0, 10)))
            self.assertEqual(fake.size_errors, 0)
            # Hotplug: server announces a new device list.
            fake.notify_hotplug([("Node Core", 40, False), ("Keyboard", 104, True), ("Fan Hub", 24, False)])
            time.sleep(0.1)
            c.poll()
            self.assertEqual([d.name for d in c.devices], ["Node Core", "Keyboard", "Fan Hub"])
            c.close()
        finally:
            fake.close()

    def test_protocol_zero_server(self):
        fake = FakeOpenRGB([("Old Device", 8, False)], server_proto=0)
        try:
            c = openrgb_sdk.OpenRGBClient(port=fake.port)
            c.connect()
            self.assertEqual((c.proto, c.devices[0].num_leds), (0, 8))
            c.close()
        finally:
            fake.close()


class AnalyzerTest(unittest.TestCase):
    def test_detects_beats_at_120_bpm(self):
        a, _ = run_analyzer(synth(10, bpm=120))
        self.assertGreaterEqual(a.beats, 17)   # 20 kicks; first second warms up
        self.assertLessEqual(a.beats, 21)

    def test_quiet_track_still_detected(self):
        a, levels = run_analyzer(synth(10, bpm=100, volume=0.15))
        self.assertGreaterEqual(a.beats, 13)    # ~16 kicks
        self.assertGreater(max(levels[-100:]), 0.6)  # auto gain brings level up

    def test_no_beats_without_kick(self):
        a, levels = run_analyzer(synth(6, kick=False))
        self.assertLessEqual(a.beats, 1)

    def test_silence_is_dark(self):
        a, levels = run_analyzer(array.array("h", [0] * audio.RATE * 2))
        self.assertEqual((a.beats, round(levels[-1], 3)), (0, 0.0))


    def test_bands_separate_bass_from_treble(self):
        def tone(hz):
            return array.array("h", [int(8000 * math.sin(2 * math.pi * hz * i / audio.RATE)) for i in range(audio.RATE)])
        low, _ = run_analyzer(tone(60))
        high, _ = run_analyzer(tone(4500))
        self.assertGreater(low.bands[0], 0.8)
        self.assertLess(low.bands[2], 0.5)
        self.assertGreater(high.bands[2], 0.8)
        self.assertLess(high.bands[0], 0.5)

    def test_flashes_stay_under_three_per_second(self):
        a, flashes, pcm = audio.Analyzer(), set(), synth(10, bpm=300)
        for i in range(0, len(pcm), audio.CHUNK):
            a.feed(pcm[i:i + audio.CHUNK], 1 + i / audio.RATE)
            flashes.add(a.last_flash)
        flashes = sorted(flashes - {0.0})
        self.assertGreater(a.beats, 35)  # the music really is faster than the cap
        self.assertTrue(all(y - x >= 0.34 for x, y in zip(flashes, flashes[1:])))

    def test_meter_reads_silent_when_samples_stop(self):
        m = audio.AudioMeter()
        m.analyzer.level, m.analyzer.fed_at = 0.9, time.monotonic() - 2
        self.assertEqual(m.snapshot()["level"], 0.0)


class RenderTest(unittest.TestCase):
    PROF = {"color": "#ff0000", "brightness": 100, "speed": 100}

    def test_strobe_never_exceeds_three_flashes_per_second(self):
        on = [rgb.render({**self.PROF, "effect": "strobe"}, 1, i / 200, {})[0] != (0, 0, 0) for i in range(2000)]
        self.assertLessEqual(sum(b and not a for a, b in zip(on, on[1:])), 30)  # 10 seconds

    def test_spectrum_bands_light_their_own_zones(self):
        px = rgb.render({**self.PROF, "effect": "spectrum"}, 60, 10, {"level": 0.8, "bands": [1, 0, 0], "last_beat": 9})
        self.assertGreater(sum(px[30]), 5 * sum(px[0]))

    def test_beat_chase_travels(self):
        def head(dt):
            px = rgb.render({**self.PROF, "effect": "beatchase"}, 60, 10 + dt,
                            {"level": 0.5, "last_beat": 10, "beats": 1, "beat_times": [(1, 10)]})
            return max(range(60), key=lambda i: sum(px[i]))
        self.assertLess(head(0.2), head(0.5))
        self.assertLess(head(0.5), head(0.9))

    def test_quiet_menu_keeps_a_glow(self):
        for eff in rgb.SOUND_EFFECTS:
            px = rgb.render({**self.PROF, "effect": eff}, 10, 100, {"level": 0, "last_beat": 10, "beats": 40})
            self.assertTrue(all(0 < sum(p) < 150 for p in px), eff)

    def test_all_effects_render(self):
        for eff in rgb.EFFECTS:
            for n in (1, 3, 60):
                out = rgb.render({"effect": eff, "color": "#00e5ff", "brightness": 80, "speed": 50}, n, 12.3,
                                 {"level": 0.5, "last_beat": 12.25, "beats": 7})
                self.assertEqual(len(out), n, eff)
                self.assertTrue(all(0 <= v <= 255 and isinstance(v, int) for px in out for v in px), eff)

    def test_music_follows_level_and_beat(self):
        prof = {"effect": "music", "color": "#ff0000", "brightness": 100, "speed": 50}
        quiet = rgb.render(prof, 60, 10.0, {"level": 0.05, "last_beat": 0, "beats": 0})
        loud = rgb.render(prof, 60, 10.0, {"level": 0.9, "last_beat": 0, "beats": 0})
        beat = rgb.render(prof, 60, 10.0, {"level": 0.9, "last_beat": 10.0, "beats": 1})
        power = lambda px: sum(sum(p) for p in px)
        self.assertLess(power(quiet), power(loud))
        self.assertLess(power(loud), power(beat))  # beat flash adds white
        self.assertEqual(rgb.render({**prof, "brightness": 0}, 5, 1, {}), [(0, 0, 0)] * 5)


class FakeWLED:
    def __init__(self, leds=150):
        self.json_posts, self.udp = [], []
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({"leds": {"count": leds}}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                fake.json_posts.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", rgb.WLED_UDP_PORT))
        self.sock.settimeout(0.2)

        def rx():
            while True:
                try:
                    self.udp.append(self.sock.recv(2000))
                except socket.timeout:
                    continue
                except OSError:
                    return
        threading.Thread(target=rx, daemon=True).start()
        self.host = f"127.0.0.1:{self.http.server_address[1]}"

    def close(self):
        self.http.shutdown()
        self.sock.close()



def out(id, type, target, **kw):
    return {"id": id, "type": type, "target": target, "role": kw.get("role", "other"),
            "reverse": kw.get("reverse", False), "enabled": kw.get("enabled", True),
            "override": kw.get("override")}


RAINBOW = {"effect": "rainbow", "color": "#ff0000", "brightness": 100, "speed": 50}


def hue(px):
    import colorsys
    return colorsys.rgb_to_hsv(*(c / 255 for c in px))[0]


class LayoutDrawTest(unittest.TestCase):
    """Drive one frame through the layout with recording sinks (no hardware, no timing)."""

    def draw(self, sizes, outputs, prof=RAINBOW):
        eng = rgb.LightEngine()
        got = {}

        def make(o, n):
            return rgb._Sink(o, o["id"], n, lambda colors, k=o["id"]: got.setdefault(k, colors))
        eng._resolve = lambda outs: [make(o, n) for o, n in zip(outs, sizes)]
        eng._draw(outputs, prof)
        return got, eng

    def assert_continuous(self, colors, n_total):
        step = 1 / n_total
        for a, b in zip(colors, colors[1:]):
            self.assertAlmostEqual((hue(b) - hue(a)) % 1.0, step, delta=0.006)

    def test_track_flows_across_outputs(self):
        outs = [out("a", "openrgb", "Strip"), out("b", "wled", "10.0.0.5"), out("c", "openrgb", "Fan")]
        got, eng = self.draw([30, 60, 8], outs)
        self.assertEqual([len(got[k]) for k in "abc"], [30, 60, 8])
        self.assert_continuous(got["a"] + got["b"] + got["c"], 98)  # one rainbow around the cabinet
        self.assertEqual(eng.status, "3 of 3 light outputs running, 98 LEDs")
        self.assertEqual(len(eng.preview["b"]), rgb.PREVIEW_SAMPLES)

    def test_reverse_flips_only_that_output(self):
        outs = [out("a", "wled", "h1"), out("b", "wled", "h2", reverse=True)]
        got, _ = self.draw([20, 20], outs)
        self.assert_continuous(got["a"] + got["b"][::-1], 40)

    def test_override_leaves_the_track(self):
        outs = [out("a", "wled", "h1"), out("m", "wled", "h2", role="marquee",
                                           override={"effect": "static", "color": "#ffffff"}),
                out("c", "wled", "h3")]
        got, _ = self.draw([25, 40, 25], outs)
        self.assertEqual(set(got["m"]), {(255, 255, 255)})          # steady white marquee
        self.assert_continuous(got["a"] + got["c"], 50)             # the rest still flows as one track

    def test_override_follows_profile_brightness(self):
        dim = dict(RAINBOW, brightness=50)
        got, _ = self.draw([4], [out("m", "wled", "h", override={"effect": "static", "color": "#ffffff"})], dim)
        self.assertEqual(got["m"][0], (128, 128, 128))


    def test_spotlight_is_one_lamp_outside_the_track(self):
        outs = [out("a", "wled", "h1"), out("s", "wled", "h2", role="spotlight"), out("c", "wled", "h3")]
        got, _ = self.draw([25, 12, 25], outs)
        self.assertEqual(len(got["s"]), 12)
        self.assertEqual(len(set(got["s"])), 1)
        self.assert_continuous(got["a"] + got["c"], 50)


class LayoutConfigTest(unittest.TestCase):
    def test_migrate_old_configs(self):
        self.assertEqual(rgb.migrate({"backend": "wled", "wled_host": "10.0.0.5", "idle_after_s": 60})["outputs"][0]["target"], "10.0.0.5")
        self.assertEqual(rgb.migrate({"backend": "openrgb", "wled_host": ""})["outputs"][0]["target"], "*")
        self.assertEqual(rgb.migrate({"backend": "none", "wled_host": "", "outputs": []})["outputs"], [])
        new = {"outputs": [out("a", "wled", "x")], "idle_after_s": 60}
        self.assertIs(rgb.migrate(new), new)
        self.assertNotIn("backend", rgb.migrate({"backend": "wled", "wled_host": "h", "outputs": []}))

    def test_validate(self):
        ok = rgb.validate({"outputs": [out("a", "wled", "192.168.1.50:80"), out("b", "openrgb", "*")]})
        self.assertEqual(len(ok["outputs"]), 2)
        bad = [
            [out("a", "hue", "x")], [out("a", "wled", "evil host;")], [out("a", "openrgb", "")],
            [out("a", "wled", "x", role="ceiling")], [out("a", "wled", "x"), out("a", "wled", "y")],
            [out("bad id!", "wled", "x")], [out("a", "wled", "x", override={"color": "#fff000"})],
            [out(f"o{i}", "wled", "x") for i in range(17)],
        ]
        for outputs in bad:
            with self.assertRaises(ValueError, msg=outputs[0]):
                rgb.validate({"outputs": outputs})


class GameEventTest(unittest.TestCase):
    GE = {"enabled": True, "follow_color": True, "reactions": {
        "hit": {"fx": "flash", "color": "#ff2a3a"}, "score": {"fx": "pulse", "color": ""},
        "power": {"fx": "sweep", "color": ""}, "level": {"fx": "chase", "color": ""},
        "over": {"fx": "fade", "color": "#003a40"}, "start": {"fx": "none", "color": ""}}}
    STATIC = {"effect": "static", "color": "#0000ff", "brightness": 100, "speed": 50}

    def engine(self, ge=None):
        eng = rgb.LightEngine()
        eng.set({"outputs": [out("a", "wled", "h")], "game_events": ge or self.GE}, self.STATIC)
        got = []
        eng._resolve = lambda outs: [rgb._Sink(o, "a", 20, got.append) for o in outs]
        return eng, got

    def frame(self, eng, got, at):
        """Run one engine frame at a fixed time (monkeypatching time for the overlay maths)."""
        real = rgb.time.time
        rgb.time.time = lambda: at
        try:
            cfg, prof, fx, _, _ = eng.frame_inputs(at)
            eng._draw(cfg["outputs"], prof, fx)
        finally:
            rgb.time.time = real
        return got[-1]

    def send(self, eng, at, **m):
        real = rgb.time.time
        rgb.time.time = lambda: at
        try:
            eng.game_event(rgb.validate_event(m))
        finally:
            rgb.time.time = real

    def test_validate_event(self):
        self.assertEqual(rgb.validate_event({"event": "score", "value": 1250}),
                         {"event": "score", "value": 1250, "color": None})
        self.assertEqual(rgb.validate_event({"event": "color", "color": "#00E5FF"})["color"], "#00e5ff")
        for bad in ({"event": "explode"}, {"event": "hit", "color": "red"}, {"event": "score", "value": "lots"}, {}):
            with self.assertRaises((ValueError, TypeError)):
                rgb.validate_event(bad)

    def test_hit_flashes_red_then_returns(self):
        eng, got = self.engine()
        self.send(eng, 1000.0, event="hit")
        self.assertEqual(set(self.frame(eng, got, 1000.03)), {(255, 42, 58)})
        self.assertEqual(set(self.frame(eng, got, 1000.5)), {(0, 0, 255)})

    def test_game_colour_fades_in_and_sticks(self):
        eng, got = self.engine()
        self.send(eng, 1000.0, event="start", color="#ff2bd6")
        mid = self.frame(eng, got, 1000.25)[0]
        self.assertTrue(0 < mid[0] < 255 and 0 < mid[2] < 255)          # halfway between blue and pink
        self.assertEqual(self.frame(eng, got, 1001.0)[0], (255, 43, 214))
        self.assertEqual(self.frame(eng, got, 1100.0)[0], (255, 43, 214))  # holds until the next colour

    def test_score_pulse_is_capped(self):
        eng, got = self.engine()
        self.send(eng, 1000.0, event="score", value=10**9)
        px = self.frame(eng, got, 1000.0)[0]
        self.assertLess(px[0], 0.6 * 255)   # a pulse brightens, never a full white strobe
        self.assertEqual(px[2], 255)

    def test_sweep_and_chase_move(self):
        eng, got = self.engine()
        self.send(eng, 1000.0, event="power", value=100)
        a, b = self.frame(eng, got, 1000.2), self.frame(eng, got, 1000.6)
        self.assertNotEqual(a, b)
        self.send(eng, 1000.0, event="level")
        c = self.frame(eng, got, 1001.0)
        self.assertGreater(len(set(c)), 1)                                # dots, not a solid colour

    def test_disabled_ignores_but_records(self):
        eng, got = self.engine(dict(self.GE, enabled=False))
        self.send(eng, 1000.0, event="hit", color="#ff0000")
        self.assertEqual(set(self.frame(eng, got, 1000.03)), {(0, 0, 255)})
        self.assertEqual(eng.live()["game"]["count"], 1)

    def test_validate_reactions(self):
        ok = rgb.validate({"game_events": self.GE})["game_events"]
        self.assertEqual(ok["reactions"]["hit"], {"fx": "flash", "color": "#ff2a3a"})
        for bad in ({"reactions": {"jump": {"fx": "flash"}}}, {"reactions": {"hit": {"fx": "explode"}}},
                    {"reactions": {"hit": {"fx": "flash", "color": "red"}}}):
            with self.assertRaises(ValueError):
                rgb.validate({"game_events": bad})


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.audio_script = os.path.join(os.path.dirname(__file__), "_fake_parec.py")
        with open(self.audio_script, "w") as f:
            f.write("import sys, time\n"
                    f"sys.path.insert(0, {os.path.dirname(__file__)!r})\n"
                    "from test_lighting import synth\n"
                    "pcm = synth(8, bpm=120).tobytes()\n"
                    "step = 512\n"
                    "for i in range(0, len(pcm), step):\n"
                    "    sys.stdout.buffer.write(pcm[i:i+step]); sys.stdout.flush(); time.sleep(256/11025)\n")
        os.environ["SPARKCADE_AUDIO_CMD"] = f"{shlex.quote(sys.executable)} -I {shlex.quote(self.audio_script)}"

    def tearDown(self):
        os.environ.pop("SPARKCADE_AUDIO_CMD", None)
        os.remove(self.audio_script)

    def engine(self, orgb_port=None):
        eng = rgb.LightEngine()
        if orgb_port:
            eng.openrgb.port = orgb_port
        eng.start()
        return eng

    def test_openrgb_music_stream(self):
        fake = FakeOpenRGB([("Strip", 30, False), ("Fan", 8, False)])
        eng = self.engine(fake.port)
        try:
            eng.set({"outputs": [out("all", "openrgb", "*")]},
                    {"effect": "music", "color": "#00e5ff", "brightness": 90, "speed": 50})
            self.assertIsNone(eng.wait_applied(3))
            time.sleep(4)
            frames = [f for f in fake.frames if f[0] == 0]
            self.assertGreater(len(frames), 80)               # ~30 fps for 4 s
            self.assertGreaterEqual(eng.audio.analyzer.beats, 4)
            powers = [sum(map(sum, cols)) for _, cols in frames]
            self.assertGreater(max(powers), 2 * min(powers))   # lights move with the music
            eng.set({"outputs": [out("all", "openrgb", "*")]},
                    {"effect": "static", "color": "#ff0000", "brightness": 100, "speed": 50})
            eng.wait_applied(2)
            time.sleep(0.6)
            self.assertEqual(fake.frames[-1][1][0], (255, 0, 0))
            self.assertFalse(eng.audio.snapshot()["running"])  # capture stops without music
        finally:
            eng.audio.stop()
            fake.close()

    def test_openrgb_service_down(self):
        eng = self.engine(orgb_port=1)  # nothing listens here
        eng.set({"outputs": [out("all", "openrgb", "*")]}, {"effect": "static", "color": "#ff0000", "brightness": 100})
        self.assertIn("sparkcade-openrgb", eng.wait_applied(3) or "")

    def test_mixed_wled_and_openrgb_layout(self):
        fake = FakeOpenRGB([("Strip", 30, False), ("Fan", 8, False), ("Fan", 12, False)])
        wled = FakeWLED(leds=60)
        eng = self.engine(fake.port)
        try:
            outputs = [out("strip", "openrgb", "Strip", role="left"),
                       out("wled", "wled", wled.host, role="marquee"),
                       out("rest", "openrgb", "*", role="right"),
                       out("ghost", "openrgb", "Missing Device"),
                       out("off", "wled", "10.255.255.1", enabled=False)]
            eng.set({"outputs": outputs}, {"effect": "static", "color": "#ff0000", "brightness": 100})
            eng.wait_applied(3)
            time.sleep(0.8)
            # Every real device lit; duplicate names told apart; missing device reported.
            self.assertEqual({d for d, _ in fake.frames}, {0, 1, 2})
            self.assertTrue(wled.udp and len(wled.udp[-1]) == 4 + 60 * 3)
            self.assertEqual(wled.udp[-1][4:7], bytes((255, 0, 0)))
            labels = {s["label"]: s for s in eng.outputs_status}
            self.assertIn("Right side · Fan #2", labels)
            self.assertEqual(labels["Right side · Fan #2"]["leds"], 12)
            self.assertIn("device not found", labels["Other · Missing Device"]["error"])
            self.assertNotIn("off", {s["id"] for s in eng.outputs_status})  # disabled outputs aren't driven
            self.assertIn("Missing Device", eng.error)
            self.assertEqual(eng.status, "4 of 5 light outputs running, 110 LEDs")
            self.assertEqual(set(eng.preview), {"strip", "wled", "rest", "ghost"})
            # Removing all OpenRGB outputs releases the OpenRGB connection.
            eng.set({"outputs": [outputs[1]]}, {"effect": "static", "color": "#00ff00", "brightness": 100})
            eng.wait_applied(2)
            self.assertFalse(eng.openrgb.connected)
        finally:
            fake.close()
            wled.close()

    def test_wled_music_large_strip(self):
        wled = FakeWLED(leds=600)  # >489 LEDs needs two DNRGB packets per frame
        eng = self.engine()
        try:
            eng.set({"outputs": [out("w", "wled", wled.host)]},
                    {"effect": "music", "color": "#ff2bd6", "brightness": 80, "speed": 50})
            time.sleep(2)
            self.assertGreater(len(wled.udp), 60)
            self.assertEqual({(p[2] << 8) | p[3] for p in wled.udp}, {0, 489})
            self.assertTrue(all(p[0] == 4 and p[1] == rgb.WLED_TIMEOUT_S for p in wled.udp))
            self.assertEqual(len(wled.udp[0]), 4 + 489 * 3)
        finally:
            eng.audio.stop()
            wled.close()


if __name__ == "__main__":
    unittest.main()
