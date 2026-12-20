"""A second DMX universe sent over the network, as Art-Net, to a node that turns it into DMX.

Art-Net is UDP on port 6454 over IPv4. One ArtDmx packet carries one universe; a node is
found by sending ArtPoll to everyone on the network and reading the ArtPollReply each sends.
Lighting networks normally use fixed addresses, so the node is named by its IP address.
"""
import socket
import struct
import threading
import time

PORT = 6454
HEAD = b"Art-Net\0"


def dmx_packet(universe, seq, data):
    """ArtDmx: opcode 0x5000, protocol 14, the universe (0..32767) low byte first, 512 channels."""
    data = bytes(data[:512]).ljust(512, b"\0")
    return HEAD + struct.pack("<H", 0x5000) + bytes([0, 14, seq & 0xFF, 0]) + struct.pack("<H", universe & 0x7FFF) + struct.pack(">H", 512) + data


def poll_packet():
    return HEAD + struct.pack("<H", 0x2000) + bytes([0, 14, 0, 0])


def read_reply(data, sender):
    """{"ip", "name", "long"} from an ArtPollReply, or None for anything else."""
    if len(data) < 108 or data[:8] != HEAD or struct.unpack("<H", data[8:10])[0] != 0x2100:
        return None
    text = lambda raw: raw.split(b"\0", 1)[0].decode("latin-1", "replace").strip()
    ip = ".".join(str(b) for b in data[10:14])
    return {"ip": ip if ip != "0.0.0.0" else sender, "name": text(data[26:44]), "long": text(data[44:108])}


class ArtNet:
    def __init__(self):
        self.target = ""            # the node's address; "" = not in use
        self.universe = 0           # the Art-Net universe the node listens to
        self.error = ""
        self.sent = 0
        self._seq = 0
        self._sock = None
        self._lock = threading.Lock()

    def _socket(self):
        if self._sock is None:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("", PORT))  # replies to a poll come back to this port
            except OSError:
                pass
            s.setblocking(False)
            self._sock = s
        return self._sock

    def status(self):
        return "off" if not self.target else (self.error or "ok")

    def send(self, data):
        """Send one frame of the universe. Never raises: a missing network is a status, not a crash."""
        if not self.target:
            return
        with self._lock:
            self._seq = self._seq % 255 + 1
            try:
                self._socket().sendto(dmx_packet(self.universe, self._seq, data), (self.target, PORT))
                self.error, self.sent = "", self.sent + 1
            except OSError as e:
                self.error = "cannot reach %s: %s" % (self.target, e.strerror or e)

    def scan(self, wait=1.5):
        """Ask every Art-Net node on the network to say who it is."""
        found = {}
        with self._lock:
            s = self._socket()
            try:
                while True:         # drop anything left over
                    s.recvfrom(1024)
            except OSError:
                pass
            for dest in ("255.255.255.255", "2.255.255.255", "10.255.255.255"):
                try:
                    s.sendto(poll_packet(), (dest, PORT))
                except OSError:
                    pass
        end = time.monotonic() + wait
        while time.monotonic() < end:
            time.sleep(.05)
            with self._lock:
                try:
                    while True:
                        data, (sender, _) = s.recvfrom(1024)
                        r = read_reply(data, sender)
                        if r:
                            found[r["ip"]] = r
                except OSError:
                    pass
        return sorted(found.values(), key=lambda r: r["ip"])
