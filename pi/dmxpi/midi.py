"""Listens to every MIDI input the Pi has (a USB MIDI cable, or the MIDI socket of a USB audio
interface) for two things:

  the clock   24 ticks a beat from a drum machine, a DJ mixer or a computer. While it runs the
              lights take their beat from it, exactly, instead of from the microphone.
  notes       a note-on can fire a trigger, like a button on the Pi's pins.
  knobs       a control change (a knob or fader) can drive brightness or Energy.

The ports are read as plain files (/dev/snd/midiC*D*), so no extra packages are needed.
"""
import collections
import glob
import os
import select
import threading
import time


class Midi:
    def __init__(self, on_beat=None, on_note=None, on_change=None, on_cc=None):
        self.hits = collections.deque(maxlen=48)    # recent note-ons: (note, velocity, time), for scenes played by notes
        self.played = 0                 # note-ons so far
        self.count = 0                  # bytes received since the controller started
        self.heard = None               # the last thing that came in, in words: (text, time)
        self.on_transport = None        # (True on start or continue, False on stop)
        self.on_pc = None               # (program number): a program change
        self.on_cc = on_cc              # (controller number, value 0..127)
        self.cc = {}                    # knob number -> where it was last turned to, 0..1
        self.last = None                # the last note or knob seen: (kind, number, time), for "learn"
        self.on_beat = on_beat          # (time, seconds per beat)
        self.on_note = on_note          # (note number, velocity)
        self.on_change = on_change
        self.status = "none"            # none | ok (a port is open) | clock (a clock is running)
        self.device = ""
        self.ticks = 0                  # clock ticks since the last beat
        self.times = []                 # when the last ticks came, for the tempo
        self.clock_at = -1e9
        self.period = 0.0               # seconds per beat, from the clock
        self._need = 0                  # data bytes still to come for the message being read
        self._msg = []
        self._stop = threading.Event()
        self._open = {}                 # path -> file descriptor

    # ---- the byte stream (also driven directly by the tests)
    def feed(self, data, now):
        self.count += len(data)
        for b in data:
            if b >= 0xF8:                           # realtime: may arrive in the middle of anything
                if b in (0xFA, 0xFB, 0xFC):
                    self.heard = ({0xFA: "Start", 0xFB: "Continue", 0xFC: "Stop"}[b], now)
                if b == 0xF8:
                    self._tick(now)
                elif b == 0xFA:                     # start: the next tick is a downbeat
                    self.ticks, self.times = 0, []
                if b in (0xFA, 0xFB, 0xFC) and self.on_transport:
                    self.on_transport(b != 0xFC)
            elif b >= 0x80:
                kind = b & 0xF0
                self._msg = [b]
                self._need = 2 if kind in (0x80, 0x90, 0xA0, 0xB0, 0xE0) or b == 0xF2 else 1 if kind in (0xC0, 0xD0) or b in (0xF1, 0xF3) else 0
            elif self._msg:
                if self._need == 0:                 # running status: the same kind of message again
                    kind = self._msg[0] & 0xF0
                    if self._msg[0] >= 0xF0:
                        continue
                    self._msg, self._need = self._msg[:1], 1 if kind in (0xC0, 0xD0) else 2
                self._msg.append(b)
                self._need -= 1
                if self._need == 0 and self._msg[0] < 0xF0:
                    kind, ch = self._msg[0] & 0xF0, (self._msg[0] & 0x0F) + 1
                    what = {0x80: "Note %d off", 0x90: "Note %d, velocity %d", 0xA0: "Pressure on note %d: %d", 0xB0: "Controller %d: %d",
                            0xC0: "Program %d", 0xD0: "Pressure %d", 0xE0: "Pitch bend"}[kind]
                    args = tuple(self._msg[1:1 + what.count("%d")]) if kind != 0xC0 else (self._msg[1] + 1,)
                    self.heard = ("%s (channel %d)" % (what % args, ch), now)
                if self._need == 0 and self._msg[0] & 0xF0 == 0x90 and self._msg[2] > 0:
                    self.last = ("note", self._msg[1], now)
                    self.played += 1
                    self.hits.append((self._msg[1], self._msg[2], now, self.played))
                    if self.on_note:
                        self.on_note(self._msg[1], self._msg[2])
                elif self._need == 0 and self._msg[0] & 0xF0 == 0xC0:
                    if self.on_pc:
                        self.on_pc(self._msg[1])
                elif self._need == 0 and self._msg[0] & 0xF0 == 0xB0 and self._msg[1] < 120:
                    self.last = ("cc", self._msg[1], now)
                    self.cc = dict(self.cc, **{str(self._msg[1]): round(self._msg[2] / 127, 3)})
                    if self.on_cc:
                        self.on_cc(self._msg[1], self._msg[2])

    def _tick(self, now):
        self.clock_at = now
        self.times = (self.times + [now])[-49:]
        if len(self.times) >= 13:                   # tempo over up to the last two beats
            est = (self.times[-1] - self.times[0]) / (len(self.times) - 1) * 24
            steady = self.period and abs(est - self.period) < .06 * self.period     # ticks arrive in bursts over USB: smooth them
            self.period = self.period + (est - self.period) * .15 if steady else est
        if self.ticks == 0 and self.on_beat:
            self.on_beat(now, self.period)
        self.ticks = (self.ticks + 1) % 24

    def running(self, now):
        return now - self.clock_at < .5

    # ---- the ports
    def start(self):
        threading.Thread(target=self._run, name="midi", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _set(self, status, device):
        if (status, device) != (self.status, self.device):
            self.status, self.device = status, device
            print("midi:", status, device, flush=True)
            if self.on_change:
                self.on_change()

    @staticmethod
    def _name(path):
        card = path.split("midiC")[1].split("D")[0]
        try:
            for line in open("/proc/asound/cards"):
                if line.strip().startswith(card + " ["):
                    return line.split(" - ", 1)[1].strip()
        except (OSError, IndexError):
            pass
        return "MIDI input"

    def _run(self):
        next_scan = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if now >= next_scan:
                next_scan = now + 3
                found = sorted(glob.glob("/dev/snd/midiC*D*"))
                for path in [p for p in self._open if p not in found]:
                    os.close(self._open.pop(path))
                for path in found:
                    if path not in self._open:
                        try:
                            self._open[path] = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                        except OSError:
                            pass
            if not self._open:
                self._set("none", "")
                self._stop.wait(3)
                continue
            self._set("clock" if self.running(now) else "ok", self._name(sorted(self._open)[0]))
            try:
                ready = select.select(list(self._open.values()), [], [], .25)[0]
                for fd in ready:
                    self.feed(os.read(fd, 256), time.monotonic())
            except OSError:                         # unplugged
                for fd in self._open.values():
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                self._open = {}
