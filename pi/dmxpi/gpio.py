"""Reads the Pi's pins, for buttons and motion sensors that trigger things.

Uses the kernel's GPIO character device directly, so no extra packages are needed. A pin wired
to a button that connects it to ground is read with the pull-up on ("low" when pressed); a
sensor that drives the pin high is read with the pull-down on.
"""
import fcntl
import os
import struct

PINS = [4, 5, 6, 12, 13, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27]   # free on the 40-pin header (BCM numbers)
_GET_LINE = (3 << 30) | (592 << 16) | (0xB4 << 8) | 0x07       # GPIO_V2_GET_LINE_IOCTL
_GET_VALUES = (3 << 30) | (16 << 16) | (0xB4 << 8) | 0x0E      # GPIO_V2_LINE_GET_VALUES_IOCTL
_INPUT, _PULL_UP, _PULL_DOWN = 1 << 2, 1 << 8, 1 << 9


def chip():
    for name in ("/dev/gpiochip0", "/dev/gpiochip4"):
        if os.path.exists(name):
            return name
    return None


class Pins:
    """Open input lines. want: {pin: "low" | "high"} (the level that means "triggered")."""

    def __init__(self):
        self.lines = {}     # pin -> (file descriptor, level that means triggered)

    def available(self):
        return chip() is not None

    def watch(self, want):
        for pin in [p for p, (fd, when) in self.lines.items() if want.get(p) != when]:
            os.close(self.lines.pop(pin)[0])
        for pin, when in want.items():
            if pin in self.lines or not chip():
                continue
            req = bytearray(592)
            struct.pack_into("I", req, 0, pin)
            req[256:256 + 5] = b"dmxpi"
            struct.pack_into("Q", req, 288, _INPUT | (_PULL_UP if when == "low" else _PULL_DOWN))
            struct.pack_into("I", req, 560, 1)                  # one line
            try:
                fd = os.open(chip(), os.O_RDONLY)
                try:
                    fcntl.ioctl(fd, _GET_LINE, req)
                finally:
                    os.close(fd)
                self.lines[pin] = (struct.unpack_from("i", req, 588)[0], when)
            except OSError as e:
                print("pin %d: %s" % (pin, e), flush=True)

    def read(self):
        """{pin: True while triggered}"""
        out = {}
        for pin, (fd, when) in self.lines.items():
            vals = bytearray(struct.pack("QQ", 0, 1))
            try:
                fcntl.ioctl(fd, _GET_VALUES, vals)
                out[pin] = bool(vals[0] & 1) == (when == "high")
            except OSError:
                out[pin] = False
        return out

    def close(self):
        self.watch({})
