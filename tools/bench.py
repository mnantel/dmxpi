#!/usr/bin/env python3
"""How many lights can this computer run? Times the render loop with pretend rigs of growing size.

    python3 tools/bench.py                 on a development machine
    /opt/dmxpi/venv/bin/python bench.py /opt/dmxpi/current      on a Pi (copy this file over first)

Nothing is sent anywhere: no adapter, no network, and the running controller is not touched.
Every built-in scene is played for two seconds of show time at each size, and the time one
frame takes to work out is measured. The loop turns 30 times a second, so a frame has 33 ms;
other work (the web page, Bluetooth, the microphone) shares the processor, so a size counts
as comfortable when the slowest scene needs under 40% of that, and as the limit under 80%.
"""
import json
import platform
import sys
import tempfile
import time
from pathlib import Path

root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "pi"
sys.path.insert(0, str(root))
from dmxpi import controller as C, scenes as SC          # noqa: E402
from dmxpi.engine import Engine, FPS                      # noqa: E402

SIZES = [4, 8, 16, 24, 32, 48, 64, 96, 128]
FRAME = 1000.0 / FPS


class Sink:
    def set_universe(self, buf): self.buf = bytes(buf)
    def status(self): return "ok"
    def start(self): pass
    def stop(self): pass


def model():
    try:
        return Path("/proc/device-tree/model").read_text().strip("\0\n ")
    except OSError:
        return platform.platform()


def rig(n):
    """A controller with n 17-channel lights, 30 to a universe."""
    C.MAX_FIXTURES = max(C.MAX_FIXTURES, n)
    tmp = tempfile.TemporaryDirectory()
    ctl = C.Controller(tmp.name, dev=True)
    ctl.dmx = Sink()
    universes = (n + 29) // 30
    ctl.cfg["units"] = [{"id": k, "ip": "2.0.0.%d" % k, "universe": 0, "name": "", "label": "", "kind": "node"} for k in range(1, universes)]
    addrs = [(i // 30) * 512 + (i % 30) * 17 + 1 for i in range(n)]
    out = ctl.handle({"op": "fixtures.set", "addrs": addrs})
    assert out.get("ok"), out
    ctl.engine = Engine(ctl.cfg, ctl.dmx, ctl.lock)
    ctl.handle({"op": "set", "on": True, "master": 1.0, "fade": 0})
    return tmp, ctl


def measure(n):
    tmp, ctl = rig(n)
    worst, worst_key, total, count, clock = 0.0, "", 0.0, 0, 1000.0
    for cls in SC.SCENES:
        ctl.handle({"op": "set", "scene": cls.key})
        spent = []
        for _ in range(2 * FPS):
            clock += 1.0 / FPS
            t = time.perf_counter()
            ctl.engine.tick(clock, 1.0 / FPS)
            spent.append(1000 * (time.perf_counter() - t))
        mean = sum(spent[5:]) / len(spent[5:])
        total, count = total + mean, count + 1
        if mean > worst:
            worst, worst_key = mean, cls.key
    state = len(json.dumps(ctl.state(), separators=(",", ":")))
    last = (n - 1) // 30 * 512 + ((n - 1) % 30) * 17       # the last light must really have been worked out
    ctl.handle({"op": "set", "color": [1, 1, 1, 0, 0, 0]})
    ctl.engine.tick(clock + 1, 1.0 / FPS)
    assert sum(ctl.dmx.buf[last:last + 17]) > 0, "the last light stayed dark"
    ctl._save_now()
    ctl._stopping.set()
    tmp.cleanup()
    return total / count, worst, worst_key, state


if __name__ == "__main__":
    print("%s, Python %s" % (model(), platform.python_version()))
    print("%7s %10s %10s  %-12s %9s %8s" % ("lights", "typical ms", "slowest ms", "(scene)", "of frame", "state"))
    comfortable = limit = 0
    for n in SIZES:
        typical, worst, key, state = measure(n)
        share = worst / FRAME
        print("%7d %10.2f %10.2f  %-12s %8.0f%% %7.1fk" % (n, typical, worst, key, 100 * share, state / 1024))
        if share <= .4:
            comfortable = n
        if share <= .8:
            limit = n
        else:
            break
    print("comfortable: %d lights; limit: %d lights (at %d frames a second, 17-channel fixtures)" % (comfortable, limit, FPS))
