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


class RenderTest(unittest.TestCase):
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

    def test_openrgb_music_stream(self):
        fake = FakeOpenRGB([("Strip", 30, False), ("Fan", 8, False)])
        eng = rgb.LightEngine()
        eng.openrgb.port = fake.port
        eng.start()
        try:
            eng.set({"backend": "openrgb"}, {"effect": "music", "color": "#00e5ff", "brightness": 90, "speed": 50})
            self.assertIsNone(eng.wait_applied(3))
            time.sleep(4)
            frames = [f for f in fake.frames if f[0] == 0]
            self.assertGreater(len(frames), 80)              # ~30 fps for 4 s
            self.assertGreaterEqual(eng.audio.analyzer.beats, 4)
            self.assertIn("Strip (30 LEDs)", eng.status)
            powers = [sum(map(sum, cols)) for _, cols in frames]
            self.assertGreater(max(powers), 2 * min(powers))  # lights move with the music
            # Switching to a static colour stops audio capture and paints once.
            eng.set({"backend": "openrgb"}, {"effect": "static", "color": "#ff0000", "brightness": 100, "speed": 50})
            eng.wait_applied(2)
            time.sleep(0.5)
            self.assertEqual(fake.frames[-1][1][0], (255, 0, 0))
            self.assertFalse(eng.audio.snapshot()["running"])
        finally:
            eng.audio.stop()
            fake.close()

    def test_openrgb_service_down(self):
        eng = rgb.LightEngine()
        eng.openrgb.port = 1  # nothing listens here
        eng.start()
        eng.set({"backend": "openrgb"}, {"effect": "static", "color": "#ff0000", "brightness": 100, "speed": 50})
        self.assertIn("sparkcade-openrgb", eng.wait_applied(3) or "")

    def test_wled_music_then_effect(self):
        wled = FakeWLED(leds=600)  # >489 LEDs needs two DNRGB packets per frame
        eng = rgb.LightEngine()
        eng.start()
        try:
            eng.set({"backend": "wled", "wled_host": wled.host},
                    {"effect": "music", "color": "#ff2bd6", "brightness": 80, "speed": 50})
            time.sleep(2)
            self.assertGreater(len(wled.udp), 60)
            starts = {(p[2] << 8) | p[3] for p in wled.udp}
            self.assertEqual(starts, {0, 489})
            self.assertTrue(all(p[0] == 4 and p[1] == 2 for p in wled.udp))
            self.assertEqual(len(wled.udp[0]), 4 + 489 * 3)
            eng.set({"backend": "wled", "wled_host": wled.host},
                    {"effect": "rainbow", "color": "#ff2bd6", "brightness": 50, "speed": 50})
            eng.wait_applied(2)
            self.assertEqual(wled.json_posts[-1]["seg"][0]["fx"], 9)
            self.assertFalse(wled.json_posts[-1]["live"])
        finally:
            eng.audio.stop()
            wled.close()


if __name__ == "__main__":
    unittest.main()
