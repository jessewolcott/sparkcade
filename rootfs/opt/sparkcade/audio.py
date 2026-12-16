"""Sound analysis for music-reactive lighting.

Captures what the kiosk is playing (the default PipeWire/PulseAudio sink's
monitor, via `parec`), and computes:
  * level: loudness 0..1 with automatic gain, so quiet and loud games both work
  * bands: bass / mid / treble energy, each 0..1 with its own automatic gain
  * beats: bass-energy onsets, for flashes and colour changes on the beat
  * last_flash: beats thinned to at most 3 per second, for full-cabinet flashes
    (faster flashing can trigger photosensitive seizures)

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
    TREBLE_HZ = 2000.0
    MIN_FLASH_GAP = 0.34  # seconds; keeps beat flashes under 3 per second
    MIN_BEAT_GAP = 0.12  # seconds; caps detection at ~500 BPM

    def __init__(self):
        self.alpha = 1 - math.exp(-2 * math.pi * self.BASS_HZ / RATE)
        self.alpha_hi = 1 - math.exp(-2 * math.pi * self.TREBLE_HZ / RATE)
        self.lp = 0.0
        self.lp_hi = 0.0
        self.bands = [0.0, 0.0, 0.0]         # bass, mid, treble
        self.band_peaks = [600.0] * 3
        self.last_flash = 0.0
        self.beat_times = deque(maxlen=8)    # recent (beat number, time), for travelling effects
        self.fed_at = 0.0
        self.peak = 2000.0
        self.level = 0.0
        self.history = deque(maxlen=int(RATE / CHUNK))  # ~1 s of bass energy
        self.last_beat = 0.0
        self.beats = 0
        self.sensitivity = 0.5

    def feed(self, samples, now):
        self.fed_at = now
        lp, a, hi, b = self.lp, self.alpha, self.lp_hi, self.alpha_hi
        total = bass = mid = treble = 0.0
        for x in samples:
            lp += a * (x - lp)
            hi += b * (x - hi)
            total += x * x
            mid += (hi - lp) * (hi - lp)
            treble += (x - hi) * (x - hi)
            bass += lp * lp
        self.lp, self.lp_hi = lp, hi
        n = len(samples) or 1
        rms = math.sqrt(total / n)
        bass /= n

        # Automatic gain: follow the loudest recent level, decaying slowly.
        self.peak = max(rms, self.peak * 0.9985, 600.0)
        target = 0.0 if rms < 60 else min(1.0, rms / self.peak)
        # Fast attack, slower release looks musical on LEDs.
        self.level = target if target > self.level else self.level * 0.88 + target * 0.12

        for i, e in enumerate((bass, mid / n, treble / n)):
            r = math.sqrt(e)
            # The floor tied to overall loudness keeps a nearly empty band from being amplified.
            self.band_peaks[i] = max(r, self.band_peaks[i] * 0.9985, 200.0, self.peak * 0.08)
            v = 0.0 if r < 30 else min(1.0, r / self.band_peaks[i])
            self.bands[i] = v if v > self.bands[i] else self.bands[i] * 0.85 + v * 0.15

        # Beat: bass energy jumps well above its recent average.
        if len(self.history) >= 8:
            avg = sum(self.history) / len(self.history)
            factor = 1.25 + (1.0 - self.sensitivity) * 0.9
            if bass > avg * factor and bass > 4e4 and now - self.last_beat > self.MIN_BEAT_GAP:
                self.last_beat = now
                self.beats += 1
                self.beat_times.append((self.beats, now))
                if now - self.last_flash >= self.MIN_FLASH_GAP:
                    self.last_flash = now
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
        live = time.monotonic() - a.fed_at < 0.5  # no samples arriving means silence, not a frozen meter
        return {"level": a.level if live else 0.0, "bands": list(a.bands) if live else [0.0] * 3,
                "last_beat": a.last_beat, "last_flash": a.last_flash, "beats": a.beats,
                "beat_times": list(a.beat_times),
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
        self.analyzer.bands = [0.0] * 3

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
