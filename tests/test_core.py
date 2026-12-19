"""Run with: python3 -m unittest discover -s tests   (from the project root)"""
import hashlib
import hmac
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

from dmxpi import audio, ed25519, framing, netcfg, profiles, scenedata, scenes as SC  # noqa: E402
from dmxpi.controller import Controller, Session  # noqa: E402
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


class PinTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctl = Controller(self.tmp.name, dev=True)

    def tearDown(self):
        self.ctl._save_now()
        self.tmp.cleanup()

    def key(self, pin, salt, iters):
        return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), iters)

    def set_pin(self, pin, sess=None):
        salt = os.urandom(16).hex()
        iters = self.ctl.handle({"op": "hello"}, sess)["iters"]
        return self.ctl.handle({"op": "pin.set", "salt": salt, "key": self.key(pin, salt, iters).hex()}, sess)

    def unlock(self, sess, pin):
        h = self.ctl.handle({"op": "hello"}, sess)
        proof = hmac.new(self.key(pin, h["salt"], h["iters"]), bytes.fromhex(h["nonce"]), "sha256").hexdigest()
        return self.ctl.handle({"op": "auth", "nonce": h["nonce"], "proof": proof}, sess), h

    def test_lock_unlock_and_change(self):
        owner, other = Session(), Session()
        self.assertFalse(self.ctl.handle({"op": "hello"}, other)["locked"])
        r = self.set_pin("2468", owner)
        self.assertTrue(r["ok"] and owner.authed and self.ctl.token_ok(r["token"]))
        # the other client is now shut out of everything but hello, and hello gives nothing away
        self.assertEqual(self.ctl.handle({"op": "set", "on": False}, other), {"ok": False, "err": "locked", "locked": True})
        self.assertTrue(self.ctl.cfg["on"])
        h = self.ctl.handle({"op": "hello"}, other)
        self.assertTrue(h["locked"])
        self.assertNotIn("state", h)
        self.assertNotIn("key", json.dumps(self.ctl.state()))
        bad, _ = self.unlock(other, "0000")
        self.assertEqual((bad["ok"], bad["err"], other.authed), (False, "wrong PIN", False))
        good, h = self.unlock(other, "2468")
        self.assertTrue(good["ok"] and other.authed)
        self.assertTrue(self.ctl.handle({"op": "set", "on": False}, other)["ok"])
        # a challenge works once
        proof = hmac.new(self.key("2468", h["salt"], h["iters"]), bytes.fromhex(h["nonce"]), "sha256").hexdigest()
        self.assertFalse(self.ctl.handle({"op": "auth", "nonce": h["nonce"], "proof": proof}, Session())["ok"])
        # changing the PIN drops every web token but the changer's
        r2 = self.set_pin("13579", other)
        self.assertFalse(self.ctl.token_ok(r["token"]) or self.ctl.token_ok(good["token"]))
        self.assertTrue(self.ctl.token_ok(r2["token"]))
        # trusted in-process callers are never locked out
        self.assertTrue(self.ctl.handle({"op": "get"})["ok"])

    def test_wrong_pins_are_slowed_down(self):
        self.set_pin("2468", Session())
        s = Session()
        for _ in range(5):
            self.assertEqual(self.unlock(s, "1111")[0]["err"], "wrong PIN")
        r, _ = self.unlock(s, "2468")
        self.assertIn("too many", r["err"])
        self.assertFalse(s.authed)
        self.ctl.auth_locked_until = 0
        self.assertTrue(self.unlock(s, "2468")[0]["ok"])

    def test_pin_survives_restart_and_reset_file(self):
        self.set_pin("2468", Session())
        self.ctl._save_now()
        again = Controller(self.tmp.name, dev=True)
        self.assertTrue(again.handle({"op": "hello"}, Session())["locked"])
        self.assertTrue(again.state()["pin"])
        flag = Path(self.tmp.name) / "dmxpi-reset-pin"
        flag.write_text("")
        import dmxpi.controller as C
        old, C.RESET_FILES = C.RESET_FILES, [str(flag)]
        try:
            third = Controller(self.tmp.name, dev=True)
        finally:
            C.RESET_FILES = old
        self.assertFalse(third.handle({"op": "hello"}, Session())["locked"])
        self.assertFalse(flag.exists())
        self.assertFalse(Controller(self.tmp.name, dev=True).state()["pin"])

    def test_http_needs_the_token(self):
        srv = make_server(self.ctl, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % srv.server_address[1]

        def post(body):
            req = urllib.request.Request(base + "/api/cmd", json.dumps(body).encode(), {"Content-Type": "application/json"})
            return json.load(urllib.request.urlopen(req, timeout=5))

        def state(token):
            req = urllib.request.Request(base + "/api/state?rev=-1", headers={"X-Dmxpi-Token": token})
            try:
                return urllib.request.urlopen(req, timeout=5).status
            except urllib.error.HTTPError as e:
                return e.code
        try:
            self.assertEqual(state(""), 200)
            token = self.set_pin("2468", Session())["token"]
            self.assertEqual(state(""), 401)
            self.assertEqual(state("0" * 32), 401)
            self.assertEqual(state(token), 200)
            self.assertTrue(post({"op": "get"}).get("locked"))
            self.assertTrue(post({"op": "get", "token": token})["ok"])
            self.assertTrue(post({"op": "hello"})["locked"])
            req = urllib.request.Request(base + "/api/update", b"x", {"Content-Type": "application/octet-stream", "X-Dmxpi-Sig": "00"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(cm.exception.code, 401)
            self.assertTrue(post({"op": "pin.clear", "token": token})["ok"])
            self.assertEqual(state(""), 200)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_country(self):
        self.assertFalse(self.ctl.handle({"op": "wifi.country", "country": "canada"})["ok"])
        self.assertTrue(self.ctl.handle({"op": "wifi.country", "country": "FR"})["ok"])
        self.assertEqual((self.ctl.state()["country"], self.ctl.net.country), ("FR", "FR"))


class FixtureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctl = Controller(self.tmp.name, dev=True)
        self.dmx = FakeDMX()
        self.ctl.dmx = self.dmx
        self.ctl.engine = Engine(self.ctl.cfg, self.dmx, self.ctl.lock)
        self.now = 100.0

    def tearDown(self):
        self.ctl._save_now()
        self.tmp.cleanup()

    def cmd(self, **m):
        return self.ctl.handle(m)

    def run_for(self, seconds):
        for _ in range(int(seconds * 30)):
            self.now += 1 / 30
            self.ctl.engine.tick(self.now, 1 / 30)
        return self.dmx.buf

    def test_definitions_are_checked(self):
        P = profiles.Profile
        ok = {"id": "x/y", "name": "Y", "kind": "light", "channels": ["red", 7, "dimmer"]}
        self.assertEqual((P(ok).n, P(ok).base), (3, bytes([0, 7, 0])))
        for bad in ({"channels": ["red", "red"]}, {"channels": ["pan"]}, {"channels": [0, 0]}, {"channels": []},
                    {"channels": ["red", 256]}, {"channels": ["red", True]}, {"kind": "laser"}, {"id": "Bad Id"},
                    {"name": ""}, {"channels": ["strobe", "red"]}, {"kind": "fog"}, {"channels": ["x"] * 65}):
            with self.assertRaises(ValueError, msg=str(bad)):
                P(dict(ok, **bad))
        self.assertEqual(len({p["id"] for p in profiles.BUILTIN}), len(profiles.BUILTIN))

    def test_library_files_build_into_a_signed_collection(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import build
        secret = bytes(range(32))
        stamp = ROOT / "library" / "serial.json"
        before = stamp.read_bytes()
        try:
            blob, serial, count = build.make_library(secret)
        finally:
            stamp.write_bytes(before)
        env = json.loads(blob)
        self.assertTrue(ed25519.verify(ed25519.public_key(secret), build.LIBRARY_MAGIC + hashlib.sha256(env["body"].encode()).digest(), bytes.fromhex(env["sig"])))
        body = json.loads(env["body"])
        self.assertEqual((body["format"], body["serial"], len(body["fixtures"])), (profiles.FORMAT, serial, count))
        by_id = {f["id"]: f for f in body["fixtures"]}
        for p in profiles.BUILTIN:   # what the controller has built in must agree with the library
            self.assertEqual(by_id[p["id"]], profiles.BUILTIN_BY_ID[p["id"]].data)
        for f in body["fixtures"]:   # and a controller must accept every entry
            self.assertEqual(profiles.Profile(f).data, f)

    def test_a_look_is_translated_for_each_kind_of_light(self):
        by = profiles.BUILTIN_BY_ID
        amber = (0, 0, 0, 0, 1, 0)
        self.assertEqual(by["generic/rgb"].light(amber, None, 1.0, 0), bytes([255, 142, 0]))        # amber mixed from red + green
        self.assertEqual(by["generic/rgb"].light((1, 0, 0, 0, 0, 0), None, .5, 0), bytes([128, 0, 0]))   # no dimmer: colours scaled
        self.assertEqual(by["generic/dimmer-rgb"].light((1, 0, 0, 0, 0, 0), None, .5, 0), bytes([128, 255, 0, 0]))
        self.assertEqual(by["generic/rgbw"].light((1, 1, 1, 0, 0, 0), None, 1.0, 0), bytes([0, 0, 0, 255]))   # white LED does white
        self.assertEqual(by["generic/rgbw"].light((1, .5, .5, 0, 0, 0), None, 1.0, 0), bytes([128, 0, 0, 128]))
        self.assertEqual(by["generic/rgba"].light(amber, None, 1.0, 0), bytes([0, 0, 0, 255]))
        self.assertEqual(by["generic/dimmer"].light((.5, 0, 0, 0, 0, 0), None, 1.0, 0), bytes([128]))
        # no strobe channel: the light blinks instead
        seen = {by["generic/rgb"].light((1, 1, 1, 0, 0, 0), 1.0, 1.0, t / 30)[0] for t in range(30)}
        self.assertEqual(seen, {0, 255})

    def test_mixed_rig_reaches_the_wire(self):
        types = [profiles.DEFAULT_LIGHT, "generic/rgb", "generic/rgbw"]
        r = self.cmd(op="fixtures.set", addrs=[1, 18, 21], types=types, fog=[{"addr": 30, "profile": "generic/fog-1ch"}])
        self.assertTrue(r["ok"], r)
        st = self.ctl.state()
        self.assertEqual((st["profiles"], st["fog"], len(st["colors"])), (types, [{"addr": 30, "profile": "generic/fog-1ch"}], 3))
        self.cmd(op="set", color=[1, 0, 0, 0, 0, 0], master=1.0)
        buf = self.run_for(3)
        self.assertEqual(buf[0:11], bytes([255, 0, 0, 0, 0, 0, 0, 0, 0, 40, 255]))
        self.assertEqual((buf[17:20], buf[20:24], buf[29]), (bytes([255, 0, 0]), bytes([255, 0, 0, 0]), 0))
        # overlaps are refused with a message that says which, and nothing changes
        r = self.cmd(op="fixtures.set", addrs=[1, 17, 21])
        self.assertIn("Light 1 (channels 1-17) overlaps Light 2 (channels 17-19)", r["err"])
        self.assertFalse(self.cmd(op="fixtures.set", addrs=[1, 18, 21], fog=[{"addr": 23}])["ok"])
        self.assertFalse(self.cmd(op="fixtures.set", addrs=[1], types=["generic/fog-1ch"])["ok"])
        self.assertFalse(self.cmd(op="fixtures.set", addrs=[511], types=["generic/rgb"])["ok"])
        self.assertEqual(self.ctl.state()["fixtures"], [1, 18, 21])
        # survives a restart
        self.ctl._save_now()
        again = Controller(self.tmp.name, dev=True).state()
        self.assertEqual((again["fixtures"], again["profiles"], again["fog"]), (st["fixtures"], types, st["fog"]))

    def test_custom_definitions(self):
        bar = {"id": "acme/bar/5ch", "name": "Acme Bar", "maker": "Acme", "kind": "light",
               "channels": ["dimmer", "strobe", "red", "green", "blue"], "strobe": {"off": 0, "slow": 10, "fast": 250}}
        self.assertFalse(self.cmd(op="type.put", type=dict(bar, channels=["tilt"]))["ok"])
        self.assertFalse(self.cmd(op="type.put", type=dict(bar, id=profiles.DEFAULT_LIGHT))["ok"])
        r = self.cmd(op="type.put", type=bar)
        self.assertIn({"id": "acme/bar/5ch", "name": "Acme Bar", "maker": "Acme", "kind": "light", "channels": 5, "custom": True}, r["types"])
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1, 6], types=["acme/bar/5ch"] * 2)["ok"])
        self.cmd(op="set", color=[0, 1, 0, 0, 0, 0], master=1.0, strobe=1.0)
        self.assertEqual(self.run_for(3)[5:10], bytes([255, 250, 0, 255, 0]))
        self.assertIn("in use", self.cmd(op="type.remove", id="acme/bar/5ch")["err"])
        # growing a definition that is in use must not make fixtures collide
        self.assertIn("overlaps", self.cmd(op="type.put", type=dict(bar, channels=bar["channels"] + [0]))["err"])
        self.ctl._save_now()
        again = Controller(self.tmp.name, dev=True)
        self.assertEqual(again.state()["profiles"], ["acme/bar/5ch"] * 2)
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1], types=["generic/rgb"])["ok"])
        self.assertTrue(self.cmd(op="type.remove", id="acme/bar/5ch")["ok"])

    def test_fog(self):
        self.assertIn("no fog machine", self.cmd(op="fog.burst")["err"])
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1], fog=[{"addr": 100}])["ok"])
        self.assertEqual(self.run_for(1)[99], 0)
        self.assertFalse(self.cmd(op="fog.burst", seconds=60)["ok"])
        self.assertTrue(self.cmd(op="fog.burst", seconds=2)["ok"])
        self.assertEqual((self.run_for(1)[99], self.ctl.engine.fogging), (255, True))
        self.assertEqual((self.run_for(1.5)[99], self.ctl.engine.fogging), (0, False))
        # a timer: 3 seconds of fog every 30, at 40% output, only while the lights are on
        for bad in ({"fog_every": 5}, {"fog_for": 0}, {"fog_for": 99}, {"fog_every": True}, {"fog_level": "high"}):
            self.assertFalse(self.cmd(op="set", **bad)["ok"], bad)
        self.assertTrue(self.cmd(op="set", fog_every=30, fog_for=3, fog_level=.4)["ok"])
        levels = [self.run_for(1)[99] for _ in range(70)]
        self.assertEqual(levels[:26], [0] * 26)                       # waits an interval first
        self.assertEqual((levels.count(102), max(levels)), (6, 102))  # two puffs of 3 s
        self.cmd(op="set", on=False)
        self.assertEqual({self.run_for(1)[99] for _ in range(40)}, {0})


class SceneDataTest(unittest.TestCase):
    GOOD = {"id": "t1", "name": "Test", "group": "party", "desc": "x",
            "layers": [{"pattern": "pulse", "colors": ["#ff0000", [0, 0, 0, 0, 0, 1]], "rate": 2}]}

    def test_descriptions_are_checked(self):
        d = scenedata.check(self.GOOD)
        self.assertEqual(d["layers"][0]["colors"], [[1, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 1]])
        self.assertEqual((d["layers"][0]["floor"], d["layers"][0]["level"]), (.1, 1.0))
        self.assertEqual(scenedata.check(d), d)          # checking is stable
        layer = self.GOOD["layers"][0]
        for bad in ({"id": "Bad Id"}, {"group": "disco"}, {"name": ""}, {"layers": []}, {"layers": [layer] * 5},
                    {"layers": [dict(layer, pattern="laser")]}, {"layers": [dict(layer, colors=["red"])]},
                    {"layers": [dict(layer, rate=999)]}, {"layers": [dict(layer, wobble=1)]}, {"layers": [dict(layer, colors=[])]},
                    {"layers": [{"pattern": "strike", "colors": ["#ffffff"], "gap": [9, 2]}]},
                    {"strobe": 3}, {"fog": {"every": 30, "for": 20}}, {"fog": {"every": 5, "for": 1}}):
            with self.assertRaises(ValueError, msg=str(bad)):
                scenedata.check(dict(self.GOOD, **bad))

    def test_every_library_scene_and_pattern_plays(self):
        files = sorted((ROOT / "library" / "scenes").glob("*.json"))
        self.assertGreater(len(files), 10)
        used = set()
        for path in files:
            d = scenedata.check(json.loads(path.read_text()))
            used |= {layer["pattern"] for layer in d["layers"]}
            for n in (1, 4, 9):
                sc = scenedata.DataScene(n, random.Random(3), d)
                lit = 0.0
                for k in range(600):                       # 20 seconds at every Energy setting
                    frame = sc.frame(k / 30, (k // 200) / 2)
                    self.assertEqual(len(frame), n)
                    for col, sh in frame:
                        self.assertTrue(len(col) == 6 and all(0 <= v <= 1 for v in col), (path.name, col))
                        self.assertTrue(sh is None or SC.STROBE_SLOW <= sh <= SC.STROBE_FAST)
                        lit += sum(col)
                self.assertGreater(lit, 1, path.name + " stays dark")
        self.assertEqual(used, set(scenedata.PATTERNS))    # the library exercises every pattern

    def test_a_scene_can_be_added_played_and_removed(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctl = Controller(tmp.name, dev=True)
        self.addCleanup(ctl._save_now)
        dmx = FakeDMX()
        ctl.dmx = dmx
        ctl.engine = Engine(ctl.cfg, dmx, ctl.lock)
        solid = dict(self.GOOD, layers=[{"pattern": "solid", "colors": ["#00ff00"]}], strobe=1, fog={"every": 20, "for": 2})
        self.assertFalse(ctl.handle({"op": "scene.put", "scene": dict(solid, group="x")})["ok"])
        self.assertFalse(ctl.handle({"op": "set", "scene": "lib.t1"})["ok"])
        r = ctl.handle({"op": "scene.put", "scene": solid})
        self.assertIn({"key": "lib.t1", "name": "Test", "group": "party", "desc": "x", "shuffle": False, "custom": True}, r["scenes"])
        self.assertTrue(ctl.handle({"op": "fixtures.set", "addrs": [1], "fog": [{"addr": 100}]})["ok"])
        self.assertTrue(ctl.handle({"op": "set", "scene": "lib.t1", "master": 1.0})["ok"])
        now, fog = 50.0, []
        for k in range(30 * 45):
            now += 1 / 30
            ctl.engine.tick(now, 1 / 30)
            fog.append(dmx.buf[99])
            if k == 30 * 22:                                # fog cues are ignored until the user allows them
                self.assertEqual(max(fog), 0)
                ctl.handle({"op": "set", "fog_cues": True})
        self.assertEqual(dmx.buf[0:11], bytes([0, 255, 0, 0, 0, 0, 0, 0, 0, 95, 255]))   # green, strobing fast, full
        self.assertEqual(max(fog), 255)
        self.assertAlmostEqual(fog.count(255) / 30, 2, delta=.2)                         # one 2 second puff since allowed
        # it survives a restart, and removing it while it plays falls back to a built-in scene
        ctl._save_now()
        again = Controller(tmp.name, dev=True)
        self.assertEqual((again.state()["scene"], again.state()["fog_cues"]), ("lib.t1", True))
        self.assertTrue(ctl.handle({"op": "scene.remove", "id": "t1"})["ok"])
        self.assertEqual(ctl.state()["scene"], "warmglow")
        self.assertFalse(ctl.handle({"op": "scene.remove", "id": "t1"})["ok"])

    def test_shuffle_includes_added_scenes(self):
        cfg = {"scene": "rainbow", "scene_lib": {"t1": scenedata.check(self.GOOD)}}
        eng = Engine(cfg, FakeDMX(), threading.RLock())
        picks = {eng._shuffle_pick() for _ in range(300)}
        self.assertIn("lib.t1", picks)
        self.assertNotIn("rainbow", picks)
        self.assertNotIn("pstrobe", picks)


class AudioTest(unittest.TestCase):
    def listen(self, au, seconds, bpm, loud=.5, t0=0.0):
        for k in range(int(seconds * audio.RATE / audio.CHUNK)):
            au.feed(audio.synth(k * audio.CHUNK, audio.CHUNK, bpm, loud), t0 + (k + 1) * audio.CHUNK / audio.RATE)
        return t0 + seconds

    def test_finds_the_beat_at_any_volume(self):
        for bpm, loud in ((90, .5), (124, .5), (124, .02), (170, .9)):
            au = audio.Audio()
            au.status = "ok"
            now = self.listen(au, 10, bpm, loud)
            self.assertAlmostEqual(au.beats, bpm / 6, delta=2, msg="%d bpm at %.2f" % (bpm, loud))
            self.assertTrue(au.active(now))
            self.assertFalse(au.active(now + 5))

    def test_silence_and_steady_noise_have_no_beat(self):
        au = audio.Audio()
        au.status = "ok"
        rng = random.Random(4)
        from array import array
        for k in range(300):
            au.feed(bytes(audio.CHUNK * 2), k * .032)
        self.assertEqual((au.beats, au.active(9.6)), (0, False))
        for k in range(300, 600):   # a loud room with no rhythm, on a DC offset
            au.feed(array("h", [3000 + int(rng.gauss(0, 2500)) for _ in range(audio.CHUNK)]).tobytes(), k * .032)
            if k == 360:
                settled = au.beats   # the noise starting is fair game; what follows must be quiet
        self.assertLessEqual(au.beats - settled, 1)

    def test_music_moves_the_lights_only_when_asked(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctl = Controller(tmp.name, dev=True)
        self.addCleanup(ctl._save_now)
        dmx, au = FakeDMX(), audio.Audio()
        ctl.dmx, ctl.audio = dmx, au
        ctl.engine = Engine(ctl.cfg, dmx, ctl.lock, audio=au)
        self.assertEqual(ctl.state()["mic"], "none")
        au.status = "ok"
        ctl.handle({"op": "set", "color": [1, 0, 0, 0, 0, 0], "master": 1.0})

        def dimmer_range(seconds, t0):
            seen = []
            for k in range(int(seconds / .032)):
                now = t0 + (k + 1) * .032
                au.feed(audio.synth(int(now * audio.RATE), audio.CHUNK, 124), now)
                ctl.engine.tick(now, .032)
                seen.append(dmx.buf[10])
            return min(seen[len(seen) // 2:]), max(seen[len(seen) // 2:])
        self.assertEqual(dimmer_range(4, 0), (255, 255))            # music off: steady
        self.assertFalse(ctl.handle({"op": "set", "music": "yes"})["ok"])
        self.assertTrue(ctl.handle({"op": "set", "music": True})["ok"])
        lo, hi = dimmer_range(6, 4)
        self.assertLess(lo, 150)                                     # dips between beats
        self.assertGreater(hi, 230)                                  # and hits on them
        au.status = "none"                                           # unplugged: back to steady
        self.assertEqual(dimmer_range(4, 10), (255, 255))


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
