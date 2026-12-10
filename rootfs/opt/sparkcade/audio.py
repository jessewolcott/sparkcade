"""Sound analysis for music-reactive lighting.

Captures what the kiosk is playing (the default PipeWire/PulseAudio sink's
monitor, via `parec`), and computes:
  * level: loudness 0..1 with automatic gain, so quiet and loud games both work
  * beats: bass-energy onsets, for flashes and colour changes on the beat

Pure Python at 11 kHz mono, about 2% of one CPU core.
"""
import array
import math
import os
import shlex
import subprocess
import threading
import time
from collections import deque

RATE = 11025
CHUNK = 256  # samples per analysis frame (~23 ms)
CAPTURE_CMD = ["parec", "--device=@DEFAULT_MONITOR@", f"--rate={RATE}", "--channels=1",
               "--format=s16le", "--raw", "--latency-msec=30"]


class Analyzer:
    """Turns PCM chunks into level and beat events. Separate from capture so it can be tested."""

    BASS_HZ = 150.0
    MIN_BEAT_GAP = 0.12  # seconds; caps detection at ~500 BPM

    def __init__(self):
        self.alpha = 1 - math.exp(-2 * math.pi * self.BASS_HZ / RATE)
        self.lp = 0.0
        self.peak = 2000.0
        self.level = 0.0
        self.history = deque(maxlen=int(RATE / CHUNK))  # ~1 s of bass energy
        self.last_beat = 0.0
        self.beats = 0
        self.sensitivity = 0.5

    def feed(self, samples, now):
        lp, a = self.lp, self.alpha
        total = bass = 0.0
        for x in samples:
            lp += a * (x - lp)
            total += x * x
            bass += lp * lp
        self.lp = lp
        n = len(samples) or 1
        rms = math.sqrt(total / n)
        bass /= n

        # Automatic gain: follow the loudest recent level, decaying slowly.
        self.peak = max(rms, self.peak * 0.9985, 600.0)
        target = 0.0 if rms < 60 else min(1.0, rms / self.peak)
        # Fast attack, slower release looks musical on LEDs.
        self.level = target if target > self.level else self.level * 0.88 + target * 0.12

        # Beat: bass energy jumps well above its recent average.
        if len(self.history) >= 8:
            avg = sum(self.history) / len(self.history)
            factor = 1.25 + (1.0 - self.sensitivity) * 0.9
            if bass > avg * factor and bass > 4e4 and now - self.last_beat > self.MIN_BEAT_GAP:
                self.last_beat = now
                self.beats += 1
        self.history.append(bass)


class AudioMeter:
    """Runs the capture process on demand and exposes the latest analysis."""

    def __init__(self):
        self.analyzer = Analyzer()
        self.lock = threading.Lock()
        self.proc = None
        self.thread = None
        self.wanted = False
        self.error = None

    def snapshot(self):
        a = self.analyzer
        return {"level": a.level, "last_beat": a.last_beat, "beats": a.beats,
                "running": self.proc is not None and self.proc.poll() is None, "error": self.error}

    def set_sensitivity(self, value_0_100):
        self.analyzer.sensitivity = max(0, min(100, value_0_100)) / 100

    def ensure_running(self):
        with self.lock:
            self.wanted = True
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

    def stop(self):
        with self.lock:
            self.wanted = False
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
        self.analyzer.level = 0.0

    def _command(self):
        override = os.environ.get("SPARKCADE_AUDIO_CMD")  # for testing / unusual audio setups
        return shlex.split(override) if override else CAPTURE_CMD

    def _run(self):
        while self.wanted:
            try:
                self.proc = subprocess.Popen(self._command(), stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL)
                self.error = None
                read = self.proc.stdout.read
                while self.wanted:
                    raw = read(CHUNK * 2)
                    if not raw:
                        break
                    samples = array.array("h", raw[: len(raw) // 2 * 2])
                    self.analyzer.feed(samples, time.monotonic())
            except FileNotFoundError:
                self.error = "parec not installed (apt install pulseaudio-utils)"
            except Exception as e:  # keep lighting alive whatever happens
                self.error = str(e)
            finally:
                if self.proc:
                    if self.proc.poll() is None:
                        self.proc.terminate()
                    if self.proc.stdout:
                        self.proc.stdout.close()
            if self.wanted:
                if self.error is None:
                    self.error = "audio capture stopped; retrying"
                time.sleep(2)
        self.proc = None
