"""A leader borrows a follower's ears: its microphone level, its beat and its MIDI clock.

The lights are led from one controller, but the microphone and the MIDI cable may be plugged
into another. While a controller follows a leader it tells that leader what it hears, thirty
times a second, as one small UDP packet; a leader with no microphone or clock of its own uses it.
"""
import json
import socket
import threading
import time

PORT = 6455
HEAD = b"DMXPiEar1"


class Ears:
    def __init__(self, audio, leader, trusted):
        self.audio = audio
        self.leader = leader        # () -> the address this controller is following, or ""
        self.trusted = trusted      # (address) -> True for a unit this controller leads
        self.source = ""            # who this controller last borrowed from
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._tell, name="ears-out", daemon=True).start()
        threading.Thread(target=self._hear, name="ears-in", daemon=True).start()

    def stop(self):
        self._stop.set()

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
        if not data.startswith(HEAD) or not self.trusted(sender):
            return
        try:
            what = json.loads(data[len(HEAD):])
        except ValueError:
            return
        if self.audio.borrow(what, now):
            self.source = sender
