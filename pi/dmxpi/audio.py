"""Listens to a USB microphone (or a USB sound card's line input) and finds the beat.

Nothing here is required: with no capture device plugged in the status is "none" and the
lights behave as before. Any USB audio class device works; it is read through `arecord`
so no extra Python packages are needed.
"""
import collections
import math
import os
import re
import subprocess
import threading
import time
from array import array

RATE = 16000
CHUNK = 512                 # samples per analysis step: 32 ms
NOISE = 0.004               # below this (of full scale) the room counts as silent
REFRACTORY = 0.24           # shortest time between two beats: 250 beats a minute


class Audio:
    def __init__(self, on_change=None):
        self.on_change = on_change
        self.status = "none"        # none | ok
        self.device = ""
        self.level = 0.0            # loudness 0..1, relative to the loudest recent sound
        self.beats = 0              # count of beats heard
        self.beat_at = -1e9
        self.heard_at = -1e9
        self._peak = 0.0
        self._bass = collections.deque(maxlen=44)   # about 1.4 s of history
        self._prev = 0.0
        self._last = None
        self._proc = None
        self._stop = threading.Event()

    # ---- analysis (also driven directly by the tests)
    def feed(self, data, now):
        a = array("h")
        a.frombytes(data[:len(data) & ~1])
        n = len(a)
        if n < 32:
            return
        dt = min(now - self._last, .2) if self._last is not None else n / RATE
        self._last = now
        mean = sum(a) / n               # cheap microphones sit on a DC offset
        loud = math.sqrt(max(sum(x * x for x in a) / n - mean * mean, 0.0)) / 32768
        # summing runs of 16 samples keeps what is below about 500 Hz: kick drum and bass
        runs = [sum(a[i:i + 16]) - 16 * mean for i in range(0, n - 15, 16)]
        bass = math.sqrt(sum(x * x for x in runs) / len(runs)) / (16 * 32768)

        self._peak = max(loud, self._peak * math.exp(-dt / 8))
        top = max(self._peak, 4 * NOISE)
        level = min(max((loud - NOISE) / (top - NOISE), 0.0), 1.0)
        k = 1.0 if level > self.level else 1 - math.exp(-dt / .25)
        self.level += (level - self.level) * k
        if loud > 2 * NOISE:
            self.heard_at = now

        avg = sum(self._bass) / len(self._bass) if self._bass else 0.0
        if (len(self._bass) >= 8 and bass > 1.5 * avg and bass > self._prev and bass > NOISE / 2
                and loud > 2 * NOISE and now - self.beat_at >= REFRACTORY):
            self.beat_at = now
            self.beats += 1
        self._bass.append(bass)
        self._prev = bass

    def active(self, now):
        """True while there is something to follow."""
        return self.status == "ok" and now - self.heard_at < 2.5

    def pulse(self, now):
        """1 on a beat, fading to 0."""
        return math.exp(-max(now - self.beat_at, 0.0) / .18)

    # ---- capture
    def start(self):
        threading.Thread(target=self._run, name="audio", daemon=True).start()

    def stop(self):
        self._stop.set()
        p = self._proc
        if p:
            p.terminate()

    def _set(self, status, device=""):
        if (status, device) != (self.status, self.device):
            self.status, self.device = status, device
            if status != "ok":
                self.level = 0.0
            print("microphone:", device or "none", flush=True)
            if self.on_change:
                self.on_change()

    @staticmethod
    def find():
        """(alsa device, name) of the first capture device, or None."""
        try:
            out = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"^card (\d+): .*?\[(.*?)\], device (\d+):", out, re.M)
        return ("plughw:%s,%s" % (m.group(1), m.group(3)), m.group(2)) if m else None

    def _run(self):
        if os.environ.get("DMXPI_FAKE_MIC"):
            return self._fake()
        while not self._stop.is_set():
            found = self.find()
            if found:
                self._capture(*found)
            self._set("none")
            self._stop.wait(3)

    def _capture(self, dev, name):
        try:
            self._proc = p = subprocess.Popen(
                ["arecord", "-q", "-D", dev, "-f", "S16_LE", "-c", "1", "-r", str(RATE), "-t", "raw", "--buffer-time=100000"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            return
        try:
            while not self._stop.is_set():
                data = p.stdout.read(CHUNK * 2)
                if len(data) < CHUNK * 2:
                    break               # unplugged
                self._set("ok", name)
                self.feed(data, time.monotonic())
        finally:
            p.kill()
            p.wait()
            self._proc = None

    def _fake(self):
        """Development: a 124 beats-a-minute kick drum, so the feature can be tried without hardware."""
        self._set("ok", "Pretend microphone")
        t = 0
        while not self._stop.wait(CHUNK / RATE):
            self.feed(synth(t, CHUNK, 124), time.monotonic())
            t += CHUNK


def synth(start, count, bpm, loud=.5):
    """Raw 16-bit audio: a decaying 60 Hz thump on every beat over a quiet hiss."""
    period = RATE * 60 / bpm
    out = array("h")
    for i in range(start, start + count):
        ph = (i % period) / RATE
        v = loud * math.exp(-ph / .06) * math.sin(6.283 * 60 * ph) + .01 * math.sin(i * 2.1)
        out.append(int(max(-1.0, min(1.0, v)) * 32767))
    return out.tobytes()
