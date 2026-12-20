"""A leader borrows a follower's ears: its microphone level, its beat and its MIDI clock.

The lights are led from one controller, but the microphone and the MIDI cable may be plugged
into another. While a controller follows a leader it tells that leader what it hears, thirty
times a second, as one small UDP packet; a leader with no microphone or clock of its own uses it.
MIDI notes, knobs, program changes and start/stop are passed on as they happen, each sent twice
with a serial number, since a lost packet would be a lost note.
"""
import json
import socket
import threading
import time

PORT = 6455
HEAD = b"DMXPiEar1"
EVENT = b"DMXPiEvt1"
KINDS = ("note", "cc", "pc", "transport")


class Ears:
    def __init__(self, audio, leader, trusted):
        self.audio = audio
        self.leader = leader        # () -> the address this controller is following, or ""
        self.trusted = trusted      # (address) -> True for a unit this controller leads
        self.source = ""            # who this controller last borrowed from
        self.on_event = None        # (kind, a, b): a follower's MIDI message, on the leader
        self._serial = int(time.time() * 1000) & 0xFFFFFF
        self._done = {}             # sender -> serials already acted on
        self._out = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._tell, name="ears-out", daemon=True).start()
        threading.Thread(target=self._hear, name="ears-in", daemon=True).start()

    def stop(self):
        self._stop.set()

    def event(self, kind, a, b=0):
        """Pass a MIDI message on to the leader, if there is one."""
        to = self.leader()
        if not to:
            return
        with self._lock:
            self._serial += 1
            data = EVENT + json.dumps({"k": kind, "a": int(a), "b": int(b), "i": self._serial}, separators=(",", ":")).encode()
            try:
                if self._out is None:
                    self._out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                for _ in (0, 1):
                    self._out.sendto(data, (to, PORT))
            except OSError:
                pass

    def _tell(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        while not self._stop.wait(1 / 30):
            to, now = self.leader(), time.monotonic()
            what = self.audio.share(now) if to else None
            if what:
                try:
                    sock.sendto(HEAD + json.dumps(what, separators=(",", ":")).encode(), (to, PORT))
                except (OSError, ValueError):
                    pass

    def _hear(self):
        sock = None
        while not self._stop.is_set():
            if sock is None:
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind(("", PORT))
                    sock.settimeout(.5)
                except OSError:
                    sock = None
                    self._stop.wait(5)
                    continue
            try:
                data, (sender, _) = sock.recvfrom(600)
            except OSError:
                continue
            self.take(data, sender, time.monotonic())

    def take(self, data, sender, now):
        if data.startswith(EVENT) and self.trusted(sender):
            try:
                d = json.loads(data[len(EVENT):])
                kind, a, b, serial = d["k"], int(d["a"]), int(d["b"]), int(d["i"])
            except (ValueError, KeyError, TypeError):
                return
            done = self._done.setdefault(sender, [])
            if kind in KINDS and serial not in done and 0 <= a <= 127 and 0 <= b <= 127:
                done.append(serial)
                del done[:-64]
                if self.on_event:
                    self.on_event(kind, a, b)
            return
        if not data.startswith(HEAD) or not self.trusted(sender):
            return
        try:
            what = json.loads(data[len(HEAD):])
        except ValueError:
            return
        if self.audio.borrow(what, now):
            self.source = sender
