"""A second DMX universe sent over the network, as Art-Net, to a node that turns it into DMX.

Art-Net is UDP on port 6454 over IPv4. One ArtDmx packet carries one universe; a node is
found by sending ArtPoll to everyone on the network and reading the ArtPollReply each sends.
Lighting networks normally use fixed addresses, so the node is named by its IP address.
"""
import re
import socket
import struct
import subprocess
import threading
import time

from .pace import Pace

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
    out = {"ip": ip if ip != "0.0.0.0" else sender, "name": text(data[26:44]), "long": text(data[44:108])}
    if len(data) >= 194:        # the universe its first port puts out as DMX, and whether it is set to put DMX out at all
        out["universe"] = ((data[18] & 0x7F) << 8) | ((data[19] & 0x0F) << 4) | (data[190] & 0x0F)
        out["out"] = bool(data[174] & 0x80)
    out["pi"] = out["long"].endswith("(dmxpi)")     # another of these controllers
    return out


def reply_packet(ip, name, universe=0, out_on=True):
    """A minimal ArtPollReply, so lighting software lists this controller as a one-universe node."""
    out = bytearray(239)
    out[0:8] = HEAD
    out[8:10] = struct.pack("<H", 0x2100)
    out[10:14] = bytes(int(x) for x in ip.split("."))
    out[14:16] = struct.pack("<H", PORT)
    out[18], out[19], out[190] = (universe >> 8) & 0x7F, (universe >> 4) & 0x0F, universe & 0x0F
    out[26:44] = name.encode("latin-1", "replace")[:17].ljust(18, b"\0")
    out[44:108] = (name + " (dmxpi)").encode("latin-1", "replace")[:63].ljust(64, b"\0")
    out[173] = 1                # one port
    out[174] = 0x80 if out_on else 0    # which puts out DMX, once it is told to follow
    return bytes(out)


class ArtNet:
    def __init__(self):
        self.targets = []           # one per unit: {"ip", "universe", "since"}
        self.base = 0               # the universe this controller takes for its adapter when it follows
        self.name = "DMXPi"
        self.listen = False         # take ArtDmx from other software
        self.error = ""
        self.sent = 0
        self.heard = {}             # universe -> (512 channels, when, who from)
        self.pace = Pace(.06)       # how evenly a leader's frames arrive
        self.on_dmx = None          # (universe, channels): called as each frame arrives, so it need not wait for a turn
        self.seen = {}              # node address -> (its reply, when it last answered a poll)
        self.since = time.monotonic()
        self._replies = {}
        self.skipped, self._last_seq = 0, 0     # frames that did not arrive in order
        self._own = {}              # sender address -> True if it is this machine
        self._seq = 0
        self._sock = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def _socket(self):
        if self._sock is None:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("", PORT))  # polls, replies and DMX from others all arrive on this port
            except OSError:
                pass
            s.settimeout(.5)
            self._sock = s
        return self._sock

    def start(self):
        threading.Thread(target=self._run, name="artnet", daemon=True).start()

    def stop(self):
        self._stop.set()

    @staticmethod
    def _address_towards(host):
        """This machine's own address on the network that reaches host."""
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect((host, PORT))
            return probe.getsockname()[0]
        except OSError:
            return ""
        finally:
            probe.close()

    def _mine(self, sender):
        if sender not in self._own:
            self._own[sender] = self._address_towards(sender) == sender
        return self._own[sender]

    def take(self, data, sender, now):
        """One packet from the network."""
        if len(data) < 10 or data[:8] != HEAD:
            return
        op = struct.unpack("<H", data[8:10])[0]
        if op == 0x2100:
            r = read_reply(data, sender)
            if r and not self._mine(sender):
                self._replies[r["ip"]] = r
                self.seen[r["ip"]] = (r, now)
        elif op == 0x2000 and not self._mine(sender):
            ip = self._address_towards(sender)
            if ip:
                try:
                    self._socket().sendto(reply_packet(ip, self.name, self.base, self.listen), (sender, PORT))
                except OSError:
                    pass
        elif op == 0x5000 and self.listen and len(data) >= 18 and not self._mine(sender):
            n = struct.unpack(">H", data[16:18])[0]
            universe, channels = struct.unpack("<H", data[14:16])[0] & 0x7FFF, bytes(data[18:18 + min(n, 512)]).ljust(512, b"\0")
            self.heard[universe] = (channels, now, sender)
            if universe == self.base:
                self.pace.mark(now)
                seq = data[12]              # 1..255 in order; 0 = not numbered
                if seq and self._last_seq and seq != self._last_seq % 255 + 1:
                    self.skipped += 1
                self._last_seq = seq
            if self.on_dmx:
                self.on_dmx(universe, channels)

    def external(self, universe, now, fresh=2.5):
        """The channels another program is sending for a universe, while it keeps sending; else None."""
        got = self.heard.get(universe) if self.listen else None
        return got[0] if got and now - got[1] < fresh else None

    def source(self, now):
        """Who is sending, or ""."""
        return next((who for _, at, who in self.heard.values() if now - at < 2.5), "") if self.listen else ""

    def poll(self):
        for dest in {"255.255.255.255"} | self.broadcasts():
            try:
                self._socket().sendto(poll_packet(), (dest, PORT))
            except OSError:
                pass

    def named(self, name, now, fresh=40):
        """The address of a node of that name that has answered lately, or None."""
        return next((ip for ip, (r, at) in self.seen.items() if r["name"] == name and now - at < fresh), None)

    def named_all(self, name, now, fresh=40):
        """Every address at which a node of that name has answered lately."""
        return [ip for ip, (r, at) in self.seen.items() if r["name"] == name and now - at < fresh]

    def _run(self):
        next_poll = 0.0
        while not self._stop.is_set():
            if self.targets and time.monotonic() >= next_poll:    # keep asking, to know the node is still there
                next_poll = time.monotonic() + 10
                self.poll()
            try:
                data, (sender, _) = self._socket().recvfrom(1024)
            except OSError:
                continue
            self.take(data, sender, time.monotonic())

    def set_targets(self, units):
        """The units to send to, in order: unit k carries the universe after the adapter's and the k before it."""
        old, now = {t["ip"]: t["since"] for t in self.targets}, time.monotonic()
        self.targets = [{"ip": u["ip"], "universe": u["universe"], "since": old.get(u["ip"], now)} for u in units]

    def status(self, k=0):
        """off | ok (the unit answers) | looking | what is wrong."""
        if k >= len(self.targets):
            return "off"
        t, now = self.targets[k], time.monotonic()
        got = self.seen.get(t["ip"])
        if got and now - got[1] < 40:
            return "ok" if got[0].get("out", True) else "there, but not following"
        if self.error:
            return self.error
        return "looking" if now - t["since"] < 25 else "no answer from " + t["ip"]

    def send(self, k, data):
        """Send one frame of unit k's universe. Never raises: a missing network is a status, not a crash."""
        if k >= len(self.targets):
            return
        t = self.targets[k]
        with self._lock:
            t["seq"] = t.get("seq", 0) % 255 + 1    # each unit counts its own frames: 1, 2, 3 with none missing
            try:
                self._socket().sendto(dmx_packet(t["universe"], t["seq"], data), (t["ip"], PORT))
                self.error, self.sent = "", self.sent + 1
            except OSError as e:
                self.error = "cannot reach %s: %s" % (t["ip"], e.strerror or e)

    @staticmethod
    def broadcasts():
        """The broadcast address of every network this machine is on. A poll sent only to
        255.255.255.255 leaves by one interface, which need not be the one the nodes are on."""
        try:
            out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return set()
        return set(re.findall(r"\bbrd (\d+\.\d+\.\d+\.\d+)", out))

    def scan(self, wait=1.5):
        """Ask every Art-Net node on the network to say who it is."""
        self._replies = {}
        self.poll()
        time.sleep(wait)
        return sorted(self._replies.values(), key=lambda r: r["ip"])
