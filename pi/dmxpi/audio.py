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
NOISE = 0.004               # the most (of full scale) that can still count as a silent room
TAP_HOLD = 300              # seconds a tapped tempo carries on for
REFRACTORY = 0.24           # shortest time between two beats: 250 beats a minute
QUICKEST = 0.33             # ...for beats heard by microphone: 180 a minute. Bass and hi-hats on the half
                            # beat would otherwise be taken for the beat and the tempo read at double;
                            # the price is that faster music than this is followed at half its tempo


class Audio:
    def __init__(self, on_change=None):
        self.on_change = on_change
        self.status = "none"        # none | ok
        self.device = ""
        self.level = 0.0            # loudness 0..1, relative to the loudest recent sound
        self.loud = 0.0             # loudness as the microphone gives it, 0..1 of full scale
        self.beats = 0              # count of beats heard
        self.beat_at = -1e9
        self.period = 0.5           # seconds between beats, as far as it can tell
        self.bands = [0.0, 0.0, 0.0]   # bass, mids, highs: 0..1, each against its own recent peak
        self._tops = [0.0, 0.0, 0.0]
        self.noise = NOISE          # what counts as silence here: follows the room's own floor
        self._floor = None
        self._recent = collections.deque(maxlen=24)   # when the last beats fell
        self.taps = []              # tap tempo: when the user tapped
        self.tap_until = -1e9       # ...and until when their tempo stands in for the microphone
        self._tap_next = 0.0
        self.clock_until = -1e9     # a MIDI clock is giving the beat until then
        self.bar0 = 0               # the beat count when the clock last started: bars are counted from there
        self._onset_at = -1e9       # when a beat was last heard, as against worked out
        self._gaps = collections.deque(maxlen=9)    # recent times between beats, each brought down to one beat
        self.locked = 0             # how many of those agree: four or more and the tempo is known
        self._coast = 0             # beats kept going by the tempo alone since one was last heard
        self._kick = 0.0            # the strongest bass of late, fading over 20 seconds
        self._ever = False          # a tempo has been found at least once
        self.lent_until = -1e9      # another controller is doing the listening until then
        self._lent_beats = None
        self.inputs = []            # names of every input found
        self.want = ""              # the input to listen to ("" = the first one)
        self.card = None            # ALSA card being listened to
        self.gain_ctl = None        # its capture volume control, if it has one
        self.gain = None            # 0..100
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
        self.loud = loud
        # a quiet microphone in a quiet room still deserves to be heard: the gate sits a little
        # above the quietest the input has been lately (it drops at once, and creeps back up)
        self._floor = loud if self._floor is None else min(loud, self._floor * math.exp(dt / 4) + 1e-5)
        noise = self.noise = min(max(4 * self._floor, NOISE / 6), NOISE)
        runs = [sum(a[i:i + 16]) - 16 * mean for i in range(0, n - 15, 16)]
        bass = math.sqrt(sum(x * x for x in runs) / len(runs)) / (16 * 32768)

        # three rough bands, cheaply: the bass above, the mids as what runs of 4 samples keep beyond
        # that (to about 2 kHz), and the highs as how much the signal changes from sample to sample
        runs4 = [a[i] + a[i + 1] + a[i + 2] + a[i + 3] - 4 * mean for i in range(0, n - 3, 4)]
        mid = math.sqrt(max(sum(x * x for x in runs4) / len(runs4) / (16 * 32768 * 32768) - bass * bass, 0.0))
        high = math.sqrt(sum((a[i] - a[i - 1]) ** 2 for i in range(1, n)) / (n - 1)) / 65536
        for k, v in enumerate((bass, mid, high)):
            self._tops[k] = max(v, self._tops[k] * math.exp(-dt / 6))
            top = max(self._tops[k], noise)
            x = min(max((v - noise / 4) / (top - noise / 4), 0.0), 1.0) if loud > 2 * noise else 0.0
            self.bands[k] += (x - self.bands[k]) * (1.0 if x > self.bands[k] else 1 - math.exp(-dt / .18))

        self._peak = max(loud, self._peak * math.exp(-dt / 8))
        top = max(self._peak, 4 * noise)
        level = min(max((loud - noise) / (top - noise), 0.0), 1.0)
        k = 1.0 if level > self.level else 1 - math.exp(-dt / .25)
        self.level += (level - self.level) * k
        if loud > 2 * noise:
            self.heard_at = now

        avg = sum(self._bass) / len(self._bass) if self._bass else 0.0
        # How hard the kick has been hitting lately. In a passage with no drums almost anything
        # stands out from the quiet, and would be taken for a beat: it has to be a fair part of this.
        self._kick = max(bass, self._kick * math.exp(-dt / 20))
        if (bass > .3 * self._kick and len(self._bass) >= 8 and bass > 1.5 * avg and bass > self._prev and bass > noise / 2
                and loud > 2 * noise and now - self._onset_at >= QUICKEST and now >= self.tap_until and now >= self.clock_until):
            gap, self._onset_at = now - self._onset_at, now
            if QUICKEST <= gap <= 2.5:
                self._tempo(gap)
            since = now - self.beat_at
            if self._coast and since < .35 * self.period:
                self.beat_at = now              # the tempo got there a moment before the sound: it was this beat
            elif self.locked >= 4 and .3 * self.period < since < .8 * self.period:
                pass                            # a hit between beats (a snare, a syncopated kick): not a beat
            elif since >= QUICKEST:
                self._beat(now)
            self._coast = 0
        self._bass.append(bass)
        self._prev = bass

    def _tempo(self, gap):
        """Take in the time between two heard beats. Not every beat is heard (a quiet bar, a missed
        kick), so a gap of two, three or four beats counts as that many; and the tempo is the middle
        of the recent gaps, not their average, so one odd gap does not move it."""
        if self._gaps:
            n = max(1, round(gap / self.period))
            if n <= 4 and abs(gap / n - self.period) <= .12 * self.period:
                gap /= n
        if gap > 1.5:
            return
        self._gaps.append(gap)
        mid = sorted(self._gaps)[len(self._gaps) // 2]
        near = [g for g in self._gaps if abs(g - mid) <= .08 * mid]
        was, self.locked = self.locked, len(near)
        want = sum(near) / len(near)
        if self.locked >= 4:
            if abs(want - self.period) <= .08 * self.period:
                self.period += (want - self.period) * .3    # agreed on: settle towards it, so the figure does not flutter
            elif not self._ever or self.locked >= 6:
                self.period = want          # another tempo: a known one is only given up when most recent beats say so
        elif len(self._gaps) <= 3 and not self._ever:
            self.period = want              # the very first beats: nothing better to go on
        if self.locked >= 4:
            self._ever = True               # after that, a tempo stands until four beats agree on another

    def _beat(self, now):
        self.beat_at = now
        self.beats += 1
        self._recent.append(now)

    def lively(self, now):
        """True while there is a steady beat: six or more in the last eight seconds."""
        return self.active(now) and sum(1 for t in self._recent if now - t < 8) >= 6

    # ---- tap tempo: the user's own beat, for when the microphone cannot find it
    def tap(self, now):
        self.taps = [t for t in self.taps if now - t < 2.5][-5:] + [now]
        self._beat(now)
        if len(self.taps) >= 2:
            self.period = (self.taps[-1] - self.taps[0]) / (len(self.taps) - 1)
            self.tap_until = now + TAP_HOLD
        self._tap_next = now + self.period

    def clock_beat(self, now, period):
        """A beat from a MIDI clock: exact, so it wins over the microphone and over taps."""
        if period:
            self.period = period
        self.clock_until = now + 2 * max(self.period, REFRACTORY)
        self.tap_until = -1e9
        self._beat(now)

    def tap_stop(self):
        self.taps, self.tap_until = [], -1e9

    def tick(self, now):
        """Called every frame: keeps a tapped tempo beating, and a known tempo through beats that go unheard."""
        if (self.locked >= 4 and self.status == "ok" and now >= self.tap_until and now >= self.clock_until
                and now - self.heard_at < 1.0 and now - self.beat_at >= 1.12 * self.period):
            if self._coast >= 16:               # four bars with nothing to confirm it: the tempo is no longer known
                self.locked, self._coast = 0, 0
                self._gaps.clear()
            else:
                self._coast += 1
                self._beat(self.beat_at + self.period)
        if now < self.tap_until and now >= self._tap_next:
            self._tap_next += self.period
            if self._tap_next < now:
                self._tap_next = now + self.period
            self._beat(now)

    def active(self, now):
        """True while there is something to follow."""
        return now < self.tap_until or now < self.clock_until or ((self.status == "ok" or now < self.lent_until) and now - self.heard_at < 2.5)

    # ---- one controller listening for another
    def share(self, now):
        """What this controller hears, for the one leading it; None when it hears nothing of its own."""
        if now < self.lent_until or not (self.status == "ok" or now < self.clock_until):
            return None
        return {"l": round(self.level, 3), "b": [round(v, 3) for v in self.bands], "n": self.beats, "p": round(self.period, 4),
                "c": now < self.clock_until, "a": self.active(now), "bar": (self.beats - self.bar0) % 4}

    def borrow(self, d, now):
        """Take in what a follower hears. This controller's own microphone, clock or tapped tempo wins."""
        own_clock = now < self.clock_until and now >= self.lent_until
        if self.status == "ok" or now < self.tap_until or own_clock:
            return False
        try:
            level, bands, beats, period = float(d["l"]), [float(v) for v in d["b"]][:3], int(d["n"]), float(d["p"])
        except (KeyError, TypeError, ValueError):
            return False
        if len(bands) != 3 or not REFRACTORY / 2 <= period <= 4:
            return False
        fresh = now >= self.lent_until
        self.lent_until = now + 1.5
        self.level, self.bands = min(max(level, 0.0), 1.0), [min(max(v, 0.0), 1.0) for v in bands]
        if d.get("a"):
            self.heard_at = now
        if fresh or self._lent_beats is None:
            self._lent_beats = beats
        elif beats != self._lent_beats:
            self._lent_beats = beats
            self.period = period
            self._beat(now)
        if d.get("c"):
            self.clock_until = now + 2 * max(self.period, REFRACTORY)
            self.bar0 = self.beats - int(d.get("bar", 0))
        return True

    def position(self, now):
        """Beats heard so far as a number that keeps rising: whole on each beat, gliding in between."""
        return self.beats + min(max(now - self.beat_at, 0.0) / max(self.period, REFRACTORY), .97)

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
                self.bands = [0.0, 0.0, 0.0]
            print("microphone:", device or "none", flush=True)
            if self.on_change:
                self.on_change()

    def find(self):
        """(alsa device, name) of the capture device to use (the chosen one, else the first), or None."""
        try:
            out = subprocess.run(["arecord", "-l"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        found = [("plughw:%s,%s" % (c, d), name) for c, name, d in re.findall(r"^card (\d+): .*?\[(.*?)\], device (\d+):", out, re.M)]
        names = [name for _, name in found]
        if names != self.inputs:
            self.inputs = names
            if self.on_change:
                self.on_change()
        return next((f for f in found if f[1] == self.want), found[0] if found else None)

    def choose(self, name):
        """Listen to another input from now on."""
        self.want = name
        p = self._proc
        if p and name != self.device:
            p.terminate()

    # ---- the sound card's own capture volume, where it has one
    def _mixer(self, *args):
        return subprocess.run(["amixer", "-c", self.card] + list(args), capture_output=True, text=True, timeout=5).stdout

    def find_gain(self):
        self.gain_ctl = self.gain = None
        try:
            for block in re.split(r"\n(?=Simple mixer control)", self._mixer()):
                m = re.match(r"Simple mixer control '([^']+)',(\d+)", block)
                got = re.search(r"Capture \d+ \[(\d+)%\]", block)
                if m and got and "cvolume" in block:
                    self.gain_ctl, self.gain = "%s,%s" % (m.group(1), m.group(2)), int(got.group(1))
                    return
        except (OSError, subprocess.SubprocessError):
            pass

    def set_gain(self, percent):
        if not self.gain_ctl:
            raise ValueError("this microphone has no gain control")
        try:
            self._mixer("-q", "sset", self.gain_ctl, "%d%%" % percent, "cap")
        except (OSError, subprocess.SubprocessError) as e:
            raise ValueError("could not set the gain: %s" % e)
        self.gain = percent

    def _run(self):
        if os.environ.get("DMXPI_FAKE_MIC"):
            return self._fake()
        while not self._stop.is_set():
            found = self.find()
            if found:
                self.card = found[0].split(":")[1].split(",")[0]
                self.find_gain()
                self._capture(*found)
                self.gain_ctl = self.gain = None
            self._set("none")
            self._stop.wait(.5 if found and self.want and self.want != found[1] else 3)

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
