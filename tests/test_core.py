"""Run with: python3 -m unittest discover -s tests   (from the project root)"""
import hashlib
import io
import json
import os
import random
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pi"))
sys.path.insert(0, str(ROOT / "tools"))

from dmxpi import ed25519, framing, netcfg, scenes as SC  # noqa: E402
from dmxpi.controller import Controller  # noqa: E402
from dmxpi.engine import CHANNELS, Engine  # noqa: E402
from dmxpi.httpd import make_server  # noqa: E402
from dmxpi.updater import MAGIC, UpdateError, Updater  # noqa: E402


class FakeDMX:
    def __init__(self):
        self.buf = bytes(512)

    def set_universe(self, buf):
        self.buf = bytes(buf)

    def status(self):
        return "ok"

    def start(self):
        pass

    def stop(self):
        pass


class Ed25519Test(unittest.TestCase):
    def test_rfc8032_vectors(self):
        vectors = [
            ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
             "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
             "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
             "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
            ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
             "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
             "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
             "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
        ]
        for sk, pk, msg, sig in vectors:
            sk, pk, msg, sig = map(bytes.fromhex, (sk, pk, msg, sig))
            self.assertEqual(ed25519.public_key(sk), pk)
            self.assertEqual(ed25519.sign(sk, msg), sig)
            self.assertTrue(ed25519.verify(pk, msg, sig))
            self.assertFalse(ed25519.verify(pk, msg + b"x", sig))
            bad = bytearray(sig)
            bad[5] ^= 1
            self.assertFalse(ed25519.verify(pk, msg, bytes(bad)))


class FramingTest(unittest.TestCase):
    def test_roundtrip_any_fragmentation(self):
        rng = random.Random(1)
        frames = [(framing.JSON, b'{"op":"hello"}'), (framing.BIN, bytes(rng.randrange(256) for _ in range(5000))),
                  (framing.JSON, b"{}"), (framing.BIN, b"")]
        stream = b"".join(framing.encode(k, b) for k, b in frames)
        for size in (1, 7, 20, 182, 100000):
            dec, got = framing.Decoder(), []
            for i in range(0, len(stream), size):
                got += dec.feed(stream[i:i + size])
            self.assertEqual(got, frames)

    def test_garbage_resyncs(self):
        dec = framing.Decoder()
        self.assertEqual(dec.feed(b"\x09\x00\x00\x01zzzz"), [])
        self.assertEqual(dec.feed(framing.encode(framing.JSON, b"{}")), [(framing.JSON, b"{}")])


class NetTest(unittest.TestCase):
    def test_split_terse(self):
        self.assertEqual(netcfg.split_terse(r"*:72:WPA2:My\:Net\\5G"), ["*", "72", "WPA2", "My:Net\\5G"])
        self.assertEqual(netcfg.split_terse(" :40::"), [" ", "40", "", ""])


class SceneTest(unittest.TestCase):
    def test_every_scene_renders_valid_frames(self):
        for n in (1, 4, 7):
            for cls in SC.SCENES:
                sc = cls(n, random.Random(3))
                for step in range(900):
                    frame = sc.frame(step / 30, (step % 100) / 99)
                    self.assertEqual(len(frame), n, cls.key)
                    for col, sh in frame:
                        self.assertEqual(len(col), 6, cls.key)
                        self.assertTrue(all(-1e-9 <= c <= 1 + 1e-9 for c in col), (cls.key, col))
                        self.assertTrue(sh is None or 0 <= sh <= 255)
        self.assertEqual(len(SC.SCENE_BY_KEY), len(SC.SCENES))


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctl = Controller(self.tmp.name, dev=True)
        self.dmx = FakeDMX()
        self.ctl.dmx = self.dmx
        self.ctl.engine = Engine(self.ctl.cfg, self.dmx, self.ctl.lock)

    def tearDown(self):
        self.ctl._save_now()
        self.tmp.cleanup()

    def cmd(self, **m):
        return self.ctl.handle(m)

    def run_engine(self, seconds):
        for _ in range(int(seconds * 30)):
            self.clock = getattr(self, "clock", 1000.0) + 1 / 30
            self.ctl.engine.tick(self.clock, 1 / 30)

    def test_color_reaches_the_wire(self):
        self.assertTrue(self.cmd(op="set", on=True, master=1.0, color=[1, 0, 0, 0, 0.5, 0])["ok"])
        self.run_engine(3)
        for addr in (1, 21, 41, 61):
            ch = self.dmx.buf[addr - 1:addr - 1 + CHANNELS]
            self.assertEqual(list(ch[:6]), [255, 0, 0, 0, 128, 0])
            self.assertEqual((ch[9], ch[10]), (40, 255))  # shutter open, dimmer full
        self.assertEqual(self.dmx.buf[17:20], bytes(3))  # nothing between fixtures

        self.cmd(op="set", color=[0, 0, 1, 0, 0, 0], targets=[2], strobe=1.0)
        self.run_engine(2)
        self.assertEqual(list(self.dmx.buf[40:46]), [0, 0, 255, 0, 0, 0])
        self.assertEqual(list(self.dmx.buf[0:6]), [255, 0, 0, 0, 128, 0])
        self.assertEqual(self.dmx.buf[9], 95)  # fastest strobe

        self.cmd(op="set", on=False)
        self.run_engine(2)
        self.assertEqual(self.dmx.buf[10], 0)

    def test_scene_and_shuffle(self):
        self.assertEqual(self.cmd(op="set", scene="rainbow", speed=1.0, shuffle=True, master=1.0)["ok"], True)
        st = self.ctl.state()
        self.assertEqual((st["mode"], st["scene"]), ("scene", "rainbow"))
        seen = set()
        for _ in range(60):
            self.run_engine(1)
            seen.add(self.ctl.state()["scene"])
        self.assertGreater(len(seen), 1)  # it moved on from rainbow at least once
        self.assertTrue(all(SC.SCENE_BY_KEY[k].group == "party" for k in seen), seen)
        self.assertNotIn("pstrobe", seen)
        self.assertTrue(any(self.dmx.buf[:6]) or any(self.dmx.buf[20:26]))
        self.assertEqual(len(self.cmd(op="preview")["px"]), 4)

    def test_rejects_bad_input_without_side_effects(self):
        before = self.ctl.state()
        for m in [dict(op="set", master="1"), dict(op="set", on=1), dict(op="set", scene="nope"),
                  dict(op="set", color=[1, 2, 3]), dict(op="set", master=0.1, color=[0] * 6, targets=[9]),
                  dict(op="fixtures.set", addrs=[1, 10]), dict(op="fixtures.set", addrs=[500]),
                  dict(op="fixtures.set", addrs=[]), dict(op="name.set", name="x" * 30),
                  dict(op="__init__"), dict(op="state"), dict(), dict(op=5)]:
            r = self.ctl.handle(m)
            self.assertFalse(r["ok"], m)
            self.assertTrue(r["err"])
        self.assertEqual(self.ctl.handle("junk")["ok"], False)
        after = self.ctl.state()
        self.assertEqual(before, after)

    def test_fixtures_and_persistence(self):
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[100, 1])["ok"])
        self.assertTrue(self.cmd(op="name.set", name="Stage Left")["ok"])
        self.cmd(op="set", color=[0, 1, 0, 0, 0, 0], master=0.25)
        self.assertEqual(len(self.ctl.state()["colors"]), 2)
        self.run_engine(2)
        self.assertEqual(self.dmx.buf[99 + 1], 255)  # green of the fixture at 100
        self.assertEqual(self.dmx.buf[20:40], bytes(20))  # old address is dark
        self.ctl._save_now()
        again = Controller(self.tmp.name, dev=True)
        st = again.state()
        self.assertEqual((st["fixtures"], st["name"], st["master"]), ([100, 1], "Stage Left", 0.25))
        self.assertEqual(st["colors"], [[0, 1, 0, 0, 0, 0]] * 2)

    def test_corrupt_config_falls_back(self):
        (Path(self.tmp.name) / "data" / "config.json").write_text('{"fixtures": [1, 2], "master": "x", "colors": 5}')
        st = Controller(self.tmp.name, dev=True).state()
        self.assertEqual(st["fixtures"], [1, 21, 41, 61])

    def test_wifi_flow_with_fake_network(self):
        nets = self.cmd(op="wifi.scan")["networks"]
        self.assertTrue(any(n["ssid"] == "Venue Guest" for n in nets))
        self.assertFalse(self.cmd(op="wifi.connect", ssid="Venue Guest", psk="wrong")["ok"])
        r = self.cmd(op="wifi.connect", ssid="Venue Guest", id="a1")
        self.assertEqual((r["ok"], r["id"], r["net"]["wifi"]["ssid"]), (True, "a1", "Venue Guest"))
        self.assertIn("Venue Guest", self.cmd(op="wifi.saved")["saved"])

    def test_long_poll_wakes_on_change(self):
        rev = self.ctl.state()["rev"]
        threading.Timer(0.2, lambda: self.cmd(op="set", master=0.33)).start()
        t0 = time.monotonic()
        st = self.ctl.wait_state(rev, 5)
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual(st["master"], 0.33)


def bundle(files, version="9.9.9"):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tf:
        for name, data in [("VERSION", version.encode())] + files:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return raw.getvalue()


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.secret = bytes(range(32))
        (self.base / "update.pub").write_text(ed25519.public_key(self.secret).hex())
        self.up = Updater(self.base)

    def tearDown(self):
        self.tmp.cleanup()

    def sig(self, blob, secret=None):
        return ed25519.sign(secret or self.secret, MAGIC + hashlib.sha256(blob).digest()).hex()

    def test_chunked_install_switches_release(self):
        blob = bundle([("dmxpi/__main__.py", b"print('v1')\n"), ("dmxpi/web/index.html", b"<html>")], "1.0.0")
        self.up.begin(len(blob), hashlib.sha256(blob).hexdigest(), self.sig(blob))
        for i in range(0, len(blob), 100):
            self.up.write(blob[i:i + 100])
        res = self.up.commit()
        self.assertEqual(res, {"version": "1.0.0", "restart": True})
        cur = os.readlink(self.base / "current")
        self.assertTrue((self.base / cur / "dmxpi" / "web" / "index.html").is_file())
        self.assertTrue((self.base / "data" / "pending").exists())
        self.assertFalse((self.base / "data" / "update.part").exists())
        self.assertEqual(self.up.install_blob(blob, self.sig(blob)), {"version": "1.0.0", "restart": False})

        blob2 = bundle([("dmxpi/__main__.py", b"print('v2')\n")], "1.0.1")
        self.assertTrue(self.up.install_blob(blob2, self.sig(blob2))["restart"])
        self.assertEqual(os.readlink(self.base / "previous"), cur)
        self.assertNotEqual(os.readlink(self.base / "current"), cur)
        blob3 = bundle([("dmxpi/__main__.py", b"print('v3')\n")], "1.0.2")
        self.up.install_blob(blob3, self.sig(blob3))
        self.assertEqual(len(list((self.base / "releases").iterdir())), 2)  # current + previous only

    def test_rejects_tampering(self):
        blob = bundle([("dmxpi/__main__.py", b"x")])
        with self.assertRaisesRegex(UpdateError, "signature"):
            self.up.install_blob(blob, self.sig(blob, secret=bytes(32)))
        with self.assertRaisesRegex(UpdateError, "checksum"):
            self.up.begin(len(blob), hashlib.sha256(blob).hexdigest(), self.sig(blob))
            self.up.write(blob[:-1] + bytes([blob[-1] ^ 1]))
            self.up.commit()
        with self.assertRaisesRegex(UpdateError, "incomplete"):
            self.up.begin(len(blob), hashlib.sha256(blob).hexdigest(), self.sig(blob))
            self.up.write(blob[:10])
            self.up.commit()
        for bad in [bundle([("../evil.py", b"x")]), bundle([("/abs.py", b"x")]), bundle([("other/file", b"x")]),
                    bundle([("dmxpi/__main__.py", b"x")], version="../../x")]:
            with self.assertRaises(UpdateError):
                self.up.install_blob(bad, self.sig(bad))
        link = io.BytesIO()
        with tarfile.open(fileobj=link, mode="w:gz") as tf:
            ti = tarfile.TarInfo("dmxpi/__main__.py")
            ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tf.addfile(ti)
        with self.assertRaises(UpdateError):
            self.up.install_blob(link.getvalue(), self.sig(link.getvalue()))
        self.assertFalse((self.base / "current").exists())
        self.assertFalse((self.base.parent / "evil.py").exists())

    def test_real_bundle_is_reproducible_and_installs(self):
        import build
        version = "1.2.3"
        a, b = build.make_bundle(version), build.make_bundle(version)
        self.assertEqual(a, b)
        self.assertEqual(self.up.install_blob(a, self.sig(a))["version"], version)
        cur = self.base / os.readlink(self.base / "current")
        self.assertTrue((cur / "dmxpi" / "__main__.py").is_file())
        self.assertTrue((cur / "dmxpi" / "web" / "index.html").is_file())


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctl = Controller(self.tmp.name, dev=True)
        self.srv = make_server(self.ctl, 0)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctl._save_now()
        self.tmp.cleanup()

    def post(self, path, body, ctype="application/json", headers=None):
        req = urllib.request.Request(self.url + path, data=body, headers=dict({"Content-Type": ctype}, **(headers or {})))
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_api(self):
        with urllib.request.urlopen(self.url + "/", timeout=5) as r:
            self.assertIn(b"<!doctype html>", r.read().lower())
        code, hello = self.post("/api/cmd", b'{"op":"hello","id":7}')
        self.assertEqual((code, hello["ok"], hello["id"]), (200, True, 7))
        self.assertEqual(len(hello["scenes"]), len(SC.SCENES))
        code, r = self.post("/api/cmd", b'{"op":"set","master":0.5}')
        self.assertTrue(r["ok"])
        with urllib.request.urlopen(self.url + "/api/state?rev=-1", timeout=5) as r:
            self.assertEqual(json.loads(r.read())["master"], 0.5)
        self.assertEqual(self.post("/api/cmd", b'{"op":"set","master":1}', ctype="text/plain")[0], 415)
        self.assertEqual(self.post("/api/cmd", b"{nope")[0], 400)
        self.assertEqual(self.post("/api/nothing", b"{}")[0], 404)

    def test_update_endpoint(self):
        secret = bytes(range(32))
        (Path(self.tmp.name) / "update.pub").write_text(ed25519.public_key(secret).hex())
        blob = bundle([("dmxpi/__main__.py", b"x")], "2.0.0")
        sig = ed25519.sign(secret, MAGIC + hashlib.sha256(blob).digest()).hex()
        code, r = self.post("/api/update", blob, "application/octet-stream", {"X-Dmxpi-Sig": "00" * 64})
        self.assertEqual((code, r["ok"]), (400, False))
        code, r = self.post("/api/update", blob, "application/octet-stream", {"X-Dmxpi-Sig": sig})
        self.assertEqual((code, r["ok"], r["version"]), (200, True, "2.0.0"))


if __name__ == "__main__":
    unittest.main()
