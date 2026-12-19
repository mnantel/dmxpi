"""Message framing for the Bluetooth link.

BLE writes and notifications are small (MTU-sized), so both directions carry a byte
stream of frames: [kind:1][length:3 big-endian][body]. The iOS app implements the same.
"""
import time

JSON = 1   # body is a UTF-8 JSON object
BIN = 2    # body is raw bytes (update bundle data)
MAX_BODY = 65536
STALE = 5.0  # a half-received frame older than this is dropped, to resync


def encode(kind, body):
    if len(body) > MAX_BODY:
        raise ValueError("frame too large")
    return bytes([kind]) + len(body).to_bytes(3, "big") + bytes(body)


class Decoder:
    def __init__(self):
        self.buf = bytearray()
        self.last = 0.0

    def reset(self):
        self.buf = bytearray()

    def feed(self, data):
        """Add received bytes; returns the list of completed (kind, body) frames."""
        now = time.monotonic()
        if self.buf and now - self.last > STALE:
            self.buf = bytearray()
        self.last = now
        self.buf += data
        out = []
        while len(self.buf) >= 4:
            kind = self.buf[0]
            n = int.from_bytes(self.buf[1:4], "big")
            if kind not in (JSON, BIN) or n > MAX_BODY:
                self.buf = bytearray()  # garbage: drop and wait for a clean frame
                break
            if len(self.buf) < 4 + n:
                break
            out.append((kind, bytes(self.buf[4:4 + n])))
            del self.buf[:4 + n]
        return out
