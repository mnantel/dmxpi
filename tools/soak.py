#!/usr/bin/env python3
"""Do the lights stay smooth with a big rig? Runs the real loops for a while and times the frames.

    python3 tools/soak.py                                       on a development machine
    /opt/dmxpi/venv/bin/python -B soak.py /opt/dmxpi/current    on a Pi (copy this file over first)

tools/bench.py times the scenes alone. This runs what shares the processor with them as well: the
DMX sender (into a stand-in adapter), a kick drum heard and analysed, Art-Net going out, and
three phones watching the live view and changing scenes. A running controller is left alone:
this has its own web port, Art-Net port and settings. Not included: Bluetooth, and the USB work
of a real adapter and microphone.
"""
import json
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "pi"
sys.path.insert(0, str(root))
from dmxpi import artnet, controller as C, scenedata      # noqa: E402
from dmxpi.httpd import make_server                       # noqa: E402

RUNS = [(4, 15), (16, 15), (30, 45)]        # lights, seconds
WEB, ARTNET = 18099, 16454


class Adapter:
    """Takes a frame as long as the real one does before the write returns."""
    def set_break(self, on): pass
    def write_data(self, data): time.sleep(.0115)
    def close(self): pass


def post(**m):
    req = urllib.request.Request("http://127.0.0.1:%d/api/cmd" % WEB, json.dumps(m).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def run(n, seconds):
    C.MAX_FIXTURES = max(C.MAX_FIXTURES, n)
    with tempfile.TemporaryDirectory() as tmp:
        ctl = C.Controller(tmp, dev=True)
        ctl.dmx._open = lambda: setattr(ctl.dmx, "ftdi", Adapter())
        ctl.cfg["units"] = [{"id": 1, "ip": "127.0.0.1", "universe": 1, "name": "", "label": "", "kind": "node"}]
        ctl.artnet.set_targets(ctl.cfg["units"])
        out = ctl.handle({"op": "fixtures.set", "addrs": [1 + 17 * i for i in range(n)]})
        assert out.get("ok"), out
        ctl.handle({"op": "set", "on": True, "master": 1.0, "music": True, "mode": "scene", "scene": "ocean"})
        httpd = make_server(ctl, WEB)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        threading.Thread(target=ctl.audio._fake, daemon=True).start()
        ctl.dmx.start()
        ctl.engine.start()
        stop, slow = threading.Event(), []

        def phone(k):
            keys = [s["key"] for s in scenedata.listing(ctl.cfg.get("scene_lib"))]
            turn = k * 7
            while not stop.wait(.25):
                t = time.monotonic()
                post(op="preview")
                slow.append(time.monotonic() - t)
                turn += 1
                if k == 0 and turn % 8 == 0:
                    post(op="set", scene=keys[turn // 8 % len(keys)])

        phones = [threading.Thread(target=phone, args=(k,), daemon=True) for k in range(3)]
        for p in phones:
            p.start()
        time.sleep(3)
        ctl.engine.pace.reset(), ctl.dmx.pace.reset(), slow.clear()
        cpu = time.process_time()
        time.sleep(seconds)
        cpu = 100 * (time.process_time() - cpu) / seconds
        e, d = ctl.engine.pace.report(), ctl.dmx.pace.report()
        sizes = len(post(op="preview")), len(json.dumps(ctl.state(), separators=(",", ":")))
        stop.set()
        for p in phones:
            p.join()
        beats, sent = ctl.audio.beats, ctl.artnet.sent
        ctl.engine.stop(), ctl.dmx.stop(), ctl.audio.stop()
        httpd.shutdown(), httpd.server_close()
        ctl._save_now()
    print("%2d lights, %d s: %.0f%% of a core | scenes %.1f/s, longest wait %d ms, %d late | DMX %.1f/s, longest %d ms, %d late | "
          "page worst %d ms | live view %d bytes, state %d | %d beats, %d Art-Net frames"
          % (n, seconds, cpu, e["per_second"], e["worst_ms"], e["late"], d["per_second"], d["worst_ms"], d["late"],
             1000 * max(slow), sizes[0], sizes[1], beats, sent), flush=True)


if __name__ == "__main__":
    artnet.PORT = ARTNET            # nowhere a real controller or node is listening
    for lights, secs in RUNS:
        run(lights, secs)
    print("late: a frame more than 60 ms after the one before")
