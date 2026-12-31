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
                    for col, sh, *_ in frame:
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
        seen, lit = set(), 0
        for _ in range(60):
            self.run_engine(1)
            seen.add(self.ctl.state()["scene"])
            lit += any(self.dmx.buf[:6]) or any(self.dmx.buf[20:26])
        self.assertGreater(len(seen), 1)  # it moved on from rainbow at least once
        groups = {c["key"]: c["group"] for c in scenedata.listing({})}
        self.assertTrue(all(groups[k] == "party" for k in seen), seen)
        self.assertNotIn("pstrobe", seen)
        self.assertGreater(lit, 20)       # some party scenes go dark between beats; none stays dark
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

    def test_a_full_universe_of_lights(self):
        addrs = [1 + 17 * i for i in range(30)]
        self.assertTrue(self.cmd(op="fixtures.set", addrs=addrs)["ok"])
        self.assertFalse(self.cmd(op="fixtures.set", addrs=addrs + [513])["ok"])
        self.cmd(op="set", color=[1, 1, 1, 0, 0, 0], master=1.0)
        self.run_engine(3)
        self.assertEqual(len(self.ctl.engine.preview()), 30)
        self.assertGreater(sum(self.dmx.buf[493:510]), 0)       # the last light is lit
        self.ctl._save_now()
        self.assertEqual(Controller(self.tmp.name, dev=True).state()["fixtures"], addrs)

    def test_every_scene_has_a_look(self):
        r = self.cmd(op="looks")
        keys = [s["key"] for s in self.cmd(op="hello")["scenes"]]
        self.assertEqual(set(r["looks"]), set(keys))
        self.assertTrue(all(len(v) == 4 * 12 * 6 for v in r["looks"].values()))
        self.assertGreater(max(bytes.fromhex(r["looks"]["rainbow"])), 200)
        self.assertEqual(list(self.cmd(op="looks", keys=["ocean", "nope", 5])["looks"]), ["ocean"])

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


class BeyondTest(ControllerTest):
    """Per-light settings, scene brightness, shows, and scenes that listen."""

    def dimmers(self):
        return [self.dmx.buf[a - 1 + 10] for a in self.ctl.state()["fixtures"]]

    def test_lights_have_names_trims_and_can_sit_scenes_out(self):
        self.cmd(op="set", colors=[[1, 0, 0, 0, 0, 0], [0, 1, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0], [0, 0, 0, 0, 0, 1]], master=1.0)
        lights = [{"name": "Door", "level": .5}, {"name": "Porch", "scenes": "hold"}, {"scenes": "off"}, {}]
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1, 21, 41, 61], lights=lights)["ok"])
        self.run_engine(2)
        self.assertEqual(self.dimmers(), [128, 255, 255, 255])          # the trim applies in colour mode too
        self.cmd(op="set", scene="uvfull")
        self.run_engine(4)
        self.assertEqual(list(self.dmx.buf[0:6]), [0, 0, 0, 0, 0, 255])  # joins the scene
        self.assertEqual(list(self.dmx.buf[20:26]), [0, 255, 0, 0, 0, 0])  # holds its own colour
        self.assertEqual(list(self.dmx.buf[40:46]), [0] * 6)             # stays off
        self.assertEqual(list(self.dmx.buf[60:66]), [0, 0, 0, 0, 0, 255])
        # move the last light to the front and drop the second: colours and settings travel with them
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[61, 1, 41], order=[3, 0, 2])["ok"])
        st = self.ctl.state()
        self.assertEqual([x["name"] for x in st["lights"]], ["", "Door", ""])
        self.assertEqual([x["scenes"] for x in st["lights"]], ["join", "join", "off"])
        self.assertEqual(st["colors"], [[0, 0, 0, 0, 0, 1], [1, 0, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0]])
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[61, 1, 41, 81], order=[0, 1, 2, -1])["ok"])
        self.assertEqual(dict(self.ctl.state()["lights"][3], id="l4"), {"name": "", "level": 1.0, "scenes": "join", "zone": "", "pan": .5, "tilt": .5, "move": "still", "swing": .5, "follow": True, "amount": .7, "limit": [], "avoid": [], "tune": {}, "extra": {},
                                                         "id": "l4", "pos": [], "rot": [], "home": [.5, .5], "flip": [], "beam": {}})
        for bad in (dict(order=[0, 0, 1, 2]), dict(order=[0]), dict(lights=[{"scenes": "dance"}]), dict(lights=[{"level": "3"}])):
            self.assertFalse(self.cmd(op="fixtures.set", addrs=[61, 1, 41, 81], **bad)["ok"], bad)
        self.ctl._save_now()
        self.assertEqual(Controller(self.tmp.name, dev=True).state()["lights"][1]["name"], "Door")

    def test_each_scene_has_its_own_brightness_under_the_master(self):
        self.cmd(op="set", scene="uvfull", master=1.0)
        self.run_engine(3)
        self.assertEqual(self.dimmers()[0], 255)
        self.assertTrue(self.cmd(op="set", scene_level=.5)["ok"])
        self.run_engine(3)
        self.assertEqual((self.dimmers()[0], self.ctl.state()["scene_level"]), (128, .5))
        self.cmd(op="set", master=.5)
        self.run_engine(3)
        self.assertEqual(self.dimmers()[0], 64)                          # master x scene
        self.cmd(op="set", scene="blitz")
        self.run_engine(4)
        self.assertEqual((self.dimmers()[0], self.ctl.state()["scene_level"]), (128, 1.0))   # another scene is not affected
        self.cmd(op="set", scene="uvfull")
        self.assertEqual(self.ctl.state()["scene_level"], .5)            # and it is remembered
        self.cmd(op="set", color=[1, 0, 0, 0, 0, 0])
        self.run_engine(3)
        self.assertEqual(self.dimmers()[0], 128)                         # colours only answer to the master

    def test_a_show_walks_through_its_steps(self):
        show = {"id": "night", "name": "Night", "fade": 0, "steps": [
            {"scene": "uvfull", "secs": 5}, {"scene": "blitz", "secs": 5, "level": .25}, {"scene": "warmglow", "secs": 5, "speed": 1}]}
        r = self.cmd(op="show.put", show=show)
        self.assertEqual((r["ok"], r["shows"][0]["steps"][1], r["shows"][0]["order"]),
                         (True, {"scene": "blitz", "secs": 5.0, "level": .25, "speed": None, "fog": False, "mood": "any"}, "loop"))
        self.cmd(op="set", master=1.0, on=False)
        self.assertTrue(self.cmd(op="show.play", id="night")["ok"])
        seen = []
        for _ in range(17):
            self.run_engine(1)
            st = self.ctl.state()
            seen.append((st["scene"], st["show_step"]))
        self.assertEqual(seen[0], ("uvfull", 0))
        self.assertEqual(seen[6], ("blitz", 1))
        self.assertEqual(self.dimmers()[0], 255)
        self.assertEqual(seen[11], ("warmglow", 2))
        self.assertEqual(seen[16], ("uvfull", 0))                        # and round again
        self.assertTrue(self.ctl.state()["on"])
        self.cmd(op="show.go", to=1)
        self.run_engine(3)
        self.assertEqual((self.ctl.state()["scene"], self.dimmers()[0]), ("blitz", 64))   # the step's own brightness
        self.assertIn("left", self.cmd(op="preview"))
        self.cmd(op="show.go", to="prev")
        self.run_engine(.2)
        self.assertEqual(self.ctl.state()["show_step"], 0)
        self.cmd(op="set", scene="ocean")                                # picking a scene by hand ends the show
        self.run_engine(8)
        st = self.ctl.state()
        self.assertEqual((st["show"], st["scene"], st["show_step"]), ("", "ocean", -1))
        # once: stops on the last look; shuffle: every step gets a turn before any repeats
        self.cmd(op="show.put", show=dict(show, order="once"))
        self.cmd(op="show.play", id="night", step=1)
        self.run_engine(12)
        self.assertEqual((self.ctl.state()["show"], self.ctl.state()["scene"]), ("", "warmglow"))
        self.cmd(op="show.put", show=dict(show, order="shuffle", steps=[{"scene": k, "secs": 2} for k in ("uvfull", "blitz", "ocean", "fade")]))
        self.cmd(op="show.play", id="night")
        order = []
        for _ in range(24):
            self.run_engine(1)
            if not order or order[-1] != self.ctl.state()["show_step"]:
                order.append(self.ctl.state()["show_step"])
        for k in range(0, len(order) - 4, 4):
            self.assertEqual(sorted(order[k:k + 4]), [0, 1, 2, 3], order)
        self.ctl._save_now()
        self.assertEqual(Controller(self.tmp.name, dev=True).handle({"op": "hello"})["shows"][0]["order"], "shuffle")
        for bad in (dict(show, id="No"), dict(show, steps=[]), dict(show, steps=[{"scene": "nope", "secs": 5}]),
                    dict(show, steps=[{"scene": "ocean", "secs": 1}]), dict(show, order="sideways"), dict(show, fade=99)):
            self.assertFalse(self.cmd(op="show.put", show=bad)["ok"], bad)
        self.assertFalse(self.cmd(op="show.play", id="other")["ok"])
        self.assertTrue(self.cmd(op="show.remove", id="night")["ok"])
        self.assertEqual((self.cmd(op="show.list")["shows"], self.ctl.state()["show"]), ([], ""))

    def test_scenes_can_listen(self):
        au = audio.Audio()
        au.status = "ok"
        self.ctl.audio = au
        self.ctl.engine = Engine(self.ctl.cfg, self.dmx, self.ctl.lock, audio=au)
        self.cmd(op="set", scene="basshit", master=1.0)
        self.run_engine(3)
        quiet = sum(self.dmx.buf[0:6])
        peak, snaps, last = 0, 0, None
        for k in range(int(8 / .032)):
            now = 2000 + (k + 1) * .032
            au.feed(audio.synth(int(now * audio.RATE), audio.CHUNK, 124), now)
            self.ctl.engine.tick(now, .032)
            peak = max(peak, sum(self.dmx.buf[0:6]))
            snaps = max(snaps, au.bands[0])
        self.assertGreater(peak, quiet + 200)                            # the kick drum lights it up
        self.assertGreater(snaps, .8)                                    # because the bass band saw it
        snaps = 0
        self.assertAlmostEqual(60 / au.period, 124, delta=12)
        r = self.cmd(op="preview")
        self.assertEqual((len(r["mic"]), r["beat"]), (4, au.beats))
        # with music followed, beat patterns change exactly once per beat heard
        self.cmd(op="set", scene="disco", music=True)
        beats0 = au.beats
        for k in range(int(8 / .032)):
            now = 2010 + (k + 1) * .032
            au.feed(audio.synth(int(now * audio.RATE), audio.CHUNK, 124), now)
            self.ctl.engine.tick(now, .032)
            if k > 60:
                cols = tuple(self.ctl.engine.scene.cols)
                snaps += cols != last and last is not None
                last = cols
        self.assertAlmostEqual(snaps, 124 / 60 * (8 - 61 * .032), delta=2)
        self.assertGreater(au.beats, beats0 + 10)

    def test_layers_can_take_half_the_rig(self):
        d = scenedata.check({"id": "halves", "name": "Halves", "group": "mine", "layers": [
            {"pattern": "solid", "colors": ["#ff0000"], "only": "odd"}, {"pattern": "solid", "colors": ["#0000ff"], "only": "second"}]})
        frame = scenedata.DataScene(4, random.Random(1), d).frame(0, .5)
        self.assertEqual([c[:3] for c, _ in frame], [(1, 0, 0), (0, 0, 0), (1, 0, 1), (0, 0, 1)])
        with self.assertRaises(ValueError):
            scenedata.check(dict(d, layers=[{"pattern": "solid", "colors": ["#ff0000"], "only": "some"}]))
        self.assertTrue(self.cmd(op="scene.put", scene=d)["ok"])
        self.assertEqual(self.cmd(op="scene.get", id="halves")["scene"]["layers"][0]["only"], "odd")
        self.assertIn("sound", self.cmd(op="hello")["scene_spec"]["patterns"])


class IdeasTest(ControllerTest):
    """Groups, palettes, favourites, snapshots, schedules, triggers, live buttons, tap tempo."""

    def rgb(self, i):
        a = self.ctl.state()["fixtures"][i] - 1
        return list(self.dmx.buf[a:a + 6])

    def test_a_group_can_play_its_own_scene(self):
        lights = [{"zone": "Porch"}, {"zone": "Porch"}, {}, {}]
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1, 21, 41, 61], lights=lights)["ok"])
        self.cmd(op="set", scene="uvfull", master=1.0, fade=0)
        self.assertTrue(self.cmd(op="set", zone_scene={"zone": "Porch", "scene": "blitz"})["ok"])
        self.run_engine(2)
        self.assertEqual(self.rgb(0), [255] * 6)                         # the porch strobes white + UV
        self.assertEqual(self.rgb(2), [0, 0, 0, 0, 0, 255])              # the rest stays on blacklight
        self.assertNotEqual(self.dmx.buf[9], 40)
        self.assertEqual(self.dmx.buf[49], 40)
        self.cmd(op="set", scene_level=.5)                               # the main scene's level leaves the group alone
        self.run_engine(2)
        self.assertEqual((self.dmx.buf[10], self.dmx.buf[50]), (255, 128))
        self.assertEqual(self.ctl.state()["zones"], {"Porch": "blitz"})
        self.cmd(op="set", zone_scene={"zone": "Porch", "scene": ""})
        self.run_engine(2)
        self.assertEqual((self.rgb(0), self.ctl.state()["zones"]), ([0, 0, 0, 0, 0, 255], {}))
        self.assertFalse(self.cmd(op="set", zone_scene={"zone": "Porch", "scene": "nope"})["ok"])

    def test_palette_favourites_and_snapshots(self):
        self.cmd(op="set", scene="rainbow", master=1.0, fade=0)
        self.assertTrue(self.cmd(op="set", palette=["#ff0000", "#00ff00"])["ok"])
        for _ in range(40):
            self.run_engine(.5)
            for i in range(4):
                self.assertEqual(self.rgb(i)[2], 0)                      # a rainbow with no blue in it
        self.cmd(op="set", palette=[])
        self.run_engine(1)
        self.assertTrue(any(self.rgb(i)[2] for i in range(4)))
        self.assertFalse(self.cmd(op="set", palette=["red"])["ok"])
        # favourites: shuffle sticks to them, across groups; hidden scenes are never picked
        self.cmd(op="set", favs=["ocean", "embers", "nope", "ocean"], hidden=["disco"], shuffle_favs=True, shuffle=True, dwell=5)
        st = self.ctl.state()
        self.assertEqual((st["favs"], st["hidden"]), (["ocean", "embers"], ["disco"]))
        seen = set()
        for _ in range(40):
            self.run_engine(1)
            seen.add(self.ctl.state()["scene"])
        self.assertEqual(seen - {"rainbow"}, {"ocean", "embers"})
        # a snapshot: one colour per light, kept as a scene
        snap = {"id": "my-look", "name": "Look", "group": "mine", "layers": [{"pattern": "each", "colors": ["#ff0000", "#00ff00", "#0000ff"]}]}
        self.assertTrue(self.cmd(op="scene.put", scene=snap)["ok"])
        self.cmd(op="set", scene="lib.my-look", shuffle=False)
        self.run_engine(2)
        self.assertEqual([self.rgb(i)[:3] for i in range(4)], [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 0, 0]])

    def test_live_buttons_and_cues(self):
        self.cmd(op="set", scene="uvfull", master=.5, fade=0)
        self.run_engine(1)
        self.assertTrue(self.cmd(op="live", blackout=True)["ok"])
        self.run_engine(1)
        self.assertEqual((self.dmx.buf[10], self.ctl.state()["blackout"], self.ctl.state()["on"]), (0, True, True))
        self.cmd(op="live", blackout=False)
        self.run_engine(1)
        self.assertEqual(self.dmx.buf[10], 128)
        self.ctl.engine.flash_until = self.clock + 1                     # the test's clock, not the wall's
        self.run_engine(.5)
        self.assertEqual((self.rgb(0)[:5], self.dmx.buf[10]), ([255] * 5, 255))
        self.run_engine(1)
        self.assertEqual(self.rgb(0), [0, 0, 0, 0, 0, 255])
        self.assertTrue(self.cmd(op="cue", scene="blitz", secs=2)["ok"])  # a hit, then back to what was playing
        self.run_engine(1)
        self.assertEqual((self.rgb(0), self.ctl.state()["scene"]), ([255] * 6, "uvfull"))
        self.run_engine(3)
        self.assertEqual(self.rgb(0), [0, 0, 0, 0, 0, 255])
        self.assertFalse(self.cmd(op="cue", scene="nope")["ok"])

    def test_extra_channels_and_aim(self):
        head = {"id": "acme/head", "name": "Head", "kind": "light", "channels": ["pan", "tilt", "dimmer", "red", "green", "blue", 0, 10]}
        r = self.cmd(op="type.put", type=head)
        self.assertEqual([(t["held"], t["aim"]) for t in r["types"] if t["id"] == "acme/head"], [([6, 7], True)])
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1], types=["acme/head"])["ok"])
        self.cmd(op="set", color=[1, 0, 0, 0, 0, 0], master=1.0)
        self.run_engine(1)
        self.assertEqual(list(self.dmx.buf[0:8]), [128, 128, 255, 255, 0, 0, 0, 10])
        self.assertTrue(self.cmd(op="light.set", index=0, pan=1, tilt=.25, extra={"6": 200, "3": 9})["ok"])
        self.run_engine(1)
        self.assertEqual(list(self.dmx.buf[0:8]), [255, 64, 255, 255, 0, 0, 200, 10])   # channel 3 is red's: not overridden
        self.assertFalse(self.cmd(op="light.set", index=0, extra={"6": 300})["ok"])
        self.assertFalse(self.cmd(op="light.set", index=4, pan=1)["ok"])

    def test_moving_heads_move_and_switches_switch(self):
        head = {"id": "acme/head", "name": "Head", "kind": "light", "channels": ["pan", "tilt", "dimmer", "red"]}
        self.cmd(op="type.put", type=head)
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1, 10], types=["acme/head", "generic/switch-1ch"])["ok"])
        self.cmd(op="set", color=[1, 0, 0, 0, 0, 0], master=1.0)
        self.assertTrue(self.cmd(op="light.set", index=0, move="circle", swing=1.0)["ok"])
        self.assertFalse(self.cmd(op="light.set", index=0, move="jump")["ok"])
        seen = set()
        for _ in range(40):
            self.run_engine(.25)
            seen.add((self.dmx.buf[0], self.dmx.buf[1]))
        self.assertGreater(max(p for p, _ in seen) - min(p for p, _ in seen), 200)
        self.assertGreater(max(t for _, t in seen) - min(t for _, t in seen), 200)
        self.assertEqual(self.dmx.buf[9], 255)                           # the switch is on with the lights
        # a show step can say how the heads move, whatever each is set to
        self.cmd(op="show.put", show={"id": "m", "name": "M", "steps": [{"scene": "ocean", "secs": 60, "move": "still"}]})
        self.assertFalse(self.cmd(op="show.put", show={"id": "n", "name": "N", "steps": [{"scene": "ocean", "secs": 60, "move": "hop"}]})["ok"])
        self.cmd(op="show.play", id="m")
        self.run_engine(1)
        seen = set()
        for _ in range(20):
            self.run_engine(.25)
            seen.add((self.dmx.buf[0], self.dmx.buf[1]))
        self.assertEqual(seen, {(128, 128)})
        self.cmd(op="show.stop")
        self.cmd(op="set", color=[1, 0, 0, 0, 0, 0])
        self.cmd(op="set", strobe=1.0)
        for _ in range(20):
            self.run_engine(.05)
            self.assertEqual(self.dmx.buf[9], 255)                       # and does not chatter in a strobe
        self.cmd(op="set", on=False)
        self.run_engine(2)
        self.assertEqual(self.dmx.buf[9], 0)

    def test_a_layer_can_play_on_one_group(self):
        self.cmd(op="fixtures.set", addrs=[1, 21, 41, 61], lights=[{"zone": "Porch"}, {}, {"zone": "Porch"}, {}])
        scene = {"id": "split", "name": "Split", "group": "mine", "desc": "x", "layers": [
            {"pattern": "solid", "colors": ["#0000ff"]}, {"pattern": "solid", "colors": ["#ff0000"], "group": "Porch"}]}
        self.assertTrue(self.cmd(op="scene.put", scene=scene)["ok"])
        self.cmd(op="set", scene=scenedata.PREFIX + "split", mode="scene", master=1.0, fade=0)
        self.run_engine(1)
        self.assertEqual([self.rgb(i)[0] > 200 for i in range(4)], [True, False, True, False])
        self.assertEqual([self.rgb(i)[2] > 200 for i in range(4)], [True] * 4)
        self.assertFalse(self.cmd(op="scene.put", scene=dict(scene, layers=[{"pattern": "solid", "colors": ["#ff0000"], "group": "x" * 17}]))["ok"])

    def test_with_a_midi_clock_a_show_changes_on_the_bar(self):
        au = self.ctl.engine.audio = self.ctl.audio
        self.cmd(op="show.put", show={"id": "b", "name": "B", "fade": 0, "steps": [{"scene": "ocean", "secs": 5}, {"scene": "embers", "secs": 5}]})
        self.cmd(op="set", music=True)
        self.cmd(op="show.play", id="b")
        self.clock = 1000.0
        self.ctl.transport(True)
        base, changes, was, beat = au.beats, [], 0, 1000.0
        while self.clock < 1030:
            if self.clock >= beat:                                       # 120 beats a minute
                au.clock_beat(self.clock, .5)
                beat += .5
            self.run_engine(1 / 30)
            step = self.ctl.state()["show_step"]
            if step != was:
                changes.append((au.beats - base) % 4)
                was = step
        self.assertGreaterEqual(len(changes), 4)
        self.assertEqual(set(changes), {1})                              # always on the first beat of a bar

    def test_midi_notes_can_play_the_lights(self):
        self.ctl.engine.midi = md = self.ctl.midi
        self.cmd(op="set", scene="keys", mode="scene", master=1.0, fade=0)
        self.run_engine(1)
        self.assertEqual([max(self.rgb(i)) < 20 for i in range(4)], [True] * 4)           # nothing played: nearly dark
        md.feed(bytes([0x90, 61, 127]), self.clock)                                        # note 61 is light 2 of 4
        self.run_engine(.1)
        self.assertEqual([max(self.rgb(i)) > 100 for i in range(4)], [False, True, False, False])
        self.run_engine(6)
        self.assertLess(max(self.rgb(1)), 20)                                              # and it fades
        self.cmd(op="set", scene="notehit")
        self.run_engine(.5)
        md.feed(bytes([0x90, 61, 127]), self.clock)
        self.run_engine(.1)
        self.assertEqual([max(self.rgb(i)) > 100 for i in range(4)], [True] * 4)
        # and a made scene can put notes over anything else
        own = {"id": "n", "name": "N", "group": "mine", "desc": "x", "layers": [
            {"pattern": "solid", "colors": ["#000040"]}, {"pattern": "notes", "colors": ["#00ff00"], "how": 0, "pitch": 0, "decay": .3}]}
        self.assertTrue(self.cmd(op="scene.put", scene=own)["ok"])
        self.cmd(op="set", scene=scenedata.PREFIX + "n")
        self.run_engine(4)
        self.assertEqual([self.rgb(i)[:3] for i in range(4)], [[0, 0, 64]] * 4)
        md.feed(bytes([0x90, 62, 127]), self.clock)
        self.run_engine(.05)
        self.assertEqual([self.rgb(i)[1] > 150 for i in range(4)], [False, False, True, False])
        self.cmd(op="set", scene="noterun")
        self.run_engine(6)
        lit = []
        for _ in range(3):
            md.feed(bytes([0x90, 61, 127]), self.clock)
            self.run_engine(.1)
            lit.append(max(range(4), key=lambda i: max(self.rgb(i))))
            self.run_engine(6)
        self.assertEqual([(b - a) % 4 for a, b in zip(lit, lit[1:])], [1, 1])              # the same note moves along

    def test_fast_flashing_can_be_ruled_out(self):
        def watch(seconds):
            """(most flashes a second on any light, strobe channel values seen, biggest jump between two frames)"""
            levels, strobes = [[] for _ in range(4)], set()
            for _ in range(int(seconds * 30)):
                self.run_engine(1 / 30)
                for i in range(4):
                    a = self.ctl.state()["fixtures"][i] - 1
                    levels[i].append(max(self.dmx.buf[a:a + 6]) * self.dmx.buf[a + 10] / 255)
                    strobes.add(self.dmx.buf[a + 9])
            ups = max(sum(1 for x, y in zip(v, v[1:]) if x < 128 <= y) for v in levels) / seconds
            return ups, strobes, max(abs(y - x) for v in levels for x, y in zip(v, v[1:]))
        self.cmd(op="set", scene="blitz", mode="scene", master=1.0, speed=1.0, fade=0)
        self.run_engine(1)
        self.assertNotEqual(watch(4)[1], {40})                           # without the guard, the strobe channel is in use
        self.assertTrue(self.cmd(op="set", no_strobe=True)["ok"])
        self.run_engine(1)
        looks = [dict(scene=k, mode="scene") for k in ("blitz", "pstrobe", "strobe", "bouts", "lightning", "disco", "thunder", "possessed")]
        looks += [dict(color=[1, 1, 1, 1, 1, 0], strobe=1.0), dict(color=[1, 0, 0, 0, 0, 0], strobe=.3)]
        for look in looks:
            self.assertTrue(self.cmd(op="set", **look)["ok"], look)
            ups, strobes, jump = watch(6)
            self.assertLessEqual(ups, 3.01, look)
            self.assertEqual(strobes, {40}, look)                        # 40 is this fixture's "strobe off"
            self.assertLessEqual(jump, 255 / 30 / .17 + 2, look)
        for _ in range(6):                                               # hammering Flash and cues cannot beat it either
            self.cmd(op="live", flash=.05)
            self.cmd(op="cue", scene="blitz", secs=1)
            ups, strobes, jump = watch(.5)
            self.assertEqual(strobes, {40})
            self.assertLessEqual(jump, 255 / 30 / .17 + 2)
        self.ctl._save_now()
        self.assertTrue(Controller(self.tmp.name, dev=True).state()["no_strobe"])

    def test_units_on_the_network_each_carry_a_universe(self):
        from dmxpi import artnet
        pkt = artnet.dmx_packet(3, 7, bytes([1, 2, 3]))
        self.assertEqual((pkt[:8], pkt[8:18], len(pkt), pkt[18:21]), (b"Art-Net\0", bytes([0x00, 0x50, 0, 14, 7, 0, 3, 0, 2, 0]), 530, bytes([1, 2, 3])))
        reply = b"Art-Net\0" + bytes([0x00, 0x21, 2, 0, 0, 10]) + bytes(12) + b"CR011R".ljust(18, b"\0") + b"A node".ljust(64, b"\0") + bytes(100)
        self.assertEqual(artnet.read_reply(reply, "9.9.9.9"), {"ip": "2.0.0.10", "name": "CR011R", "long": "A node", "universe": 0, "out": False, "pi": False})
        self.assertIsNone(artnet.read_reply(pkt, "9.9.9.9"))
        sent = []
        art = self.ctl.engine.artnet = self.ctl.artnet
        class Sock:
            def sendto(self, data, to): sent.append((data, to))
        art._sock = Sock()
        # with no units, lights only fit on this controller's own adapter
        self.assertFalse(self.cmd(op="fixtures.set", addrs=[1, 513])["ok"])
        self.assertTrue(self.cmd(op="set", units=[{"ip": "2.0.0.10", "universe": 1, "name": "CR011R", "label": "Porch"}, {"ip": "2.0.0.20", "kind": "pi"}])["ok"])
        units = self.ctl.state()["units"]
        self.assertEqual([(u["id"], u["label"], u["kind"], u["status"]) for u in units], [(1, "Porch", "node", "looking"), (2, "", "pi", "looking")])
        # 513 is channel 1 of the first unit, 1025 of the second; a fixture may not straddle two
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1, 513, 1025])["ok"])
        self.assertFalse(self.cmd(op="fixtures.set", addrs=[1, 500])["ok"])
        self.assertFalse(self.cmd(op="fixtures.set", addrs=[1, 1537])["ok"])
        self.cmd(op="set", color=[1, 0, 0, 0, 0, 0], master=1.0)
        self.run_engine(1)
        last = {to[0]: data for data, to in sent}
        self.assertEqual({ip: (d[14], d[18], d[28], len(d)) for ip, d in last.items()}, {"2.0.0.10": (1, 255, 255, 530), "2.0.0.20": (0, 255, 255, 530)})
        self.assertEqual((self.dmx.buf[0], sum(self.dmx.buf[17:512])), (255, 0))
        # a unit cannot go while lights are on it; when one does go, the lights of the others stay with their unit
        self.assertFalse(self.cmd(op="set", units=[units[1]])["ok"])
        self.assertTrue(self.cmd(op="fixtures.set", addrs=[1, 21, 1025])["ok"])
        self.assertTrue(self.cmd(op="set", units=[units[1]])["ok"])
        self.assertEqual(self.ctl.state()["fixtures"], [1, 21, 513])
        # the status is honest: "ok" only while the unit answers, and a Pi that is not following says so
        now = time.monotonic()
        art._mine = lambda sender: False
        art.take(artnet.reply_packet("2.0.0.20", "Other", 0, False), "2.0.0.20", now)
        self.assertEqual(art.status(0), "there, but not following")
        art.take(artnet.reply_packet("2.0.0.20", "Other", 0, True), "2.0.0.20", now)
        self.assertEqual((art.status(0), art.seen["2.0.0.20"][0]["pi"]), ("ok", True))
        # a unit that comes back at another address is found by name
        self.assertTrue(self.cmd(op="set", units=[dict(units[1], name="Other")])["ok"])
        art.targets[0]["since"], art.seen = now - 100, {"2.0.0.77": (dict(artnet.read_reply(artnet.reply_packet("2.0.0.77", "Other"), "x")), now)}
        self.assertIn("no answer", art.status(0))
        self.ctl.follow_node()
        self.assertEqual((self.ctl.state()["units"][0]["ip"], art.targets[0]["ip"]), ("2.0.0.77", "2.0.0.77"))
        # found on Wi-Fi while its cable was out, it goes back to the cable when it answers there again
        import ipaddress
        self.ctl.wire_net = ipaddress.ip_network("2.0.0.0/8")
        self.cmd(op="set", units=[dict(self.ctl.state()["units"][0], ip="192.168.5.9", status=None) | {"name": "Other"}][:1] and [{k: v for k, v in dict(self.ctl.state()["units"][0], ip="192.168.5.9").items() if k != "status"}])
        other = lambda ip: (dict(artnet.read_reply(artnet.reply_packet(ip, "Other"), "x")), time.monotonic())
        art.seen = {"192.168.5.9": other("192.168.5.9")}
        self.ctl.follow_node()
        self.assertEqual(self.ctl.state()["units"][0]["ip"], "192.168.5.9")      # nothing better: it stays
        art.seen["2.0.0.77"] = other("2.0.0.77")
        self.ctl.follow_node()
        self.assertEqual(self.ctl.state()["units"][0]["ip"], "2.0.0.77")
        for bad in ([{"ip": "nonsense"}], [{"ip": "2.0.0.1", "universe": 40000}], [{"ip": "2.0.0.1"}, {"ip": "2.0.0.1"}], "x"):
            self.assertFalse(self.cmd(op="set", units=bad)["ok"], bad)

    def test_hits_on_the_half_beat_do_not_double_the_tempo(self):
        from dmxpi import audio
        au, now = audio.Audio(), 0.0
        au.status = "ok"
        for k in range(int(20 * audio.RATE / audio.CHUNK)):        # 236 hits a minute: 118 with every half beat sounding
            now = (k + 1) * audio.CHUNK / audio.RATE
            au.feed(audio.synth(k * audio.CHUNK, audio.CHUNK, 236), now)
            au.tick(now)
        self.assertAlmostEqual(60 / au.period, 118, delta=4)

    def test_a_passage_without_drums_does_not_invent_a_tempo(self):
        from dmxpi.audio import Audio
        au = Audio()
        for gap in [.51] * 8:
            au._tempo(gap)
        for gap in [.36, .41, .34, .38, .45]:               # stray hits, as fast as they are allowed to come
            au._tempo(gap)
        self.assertAlmostEqual(60 / au.period, 118, delta=2)
        for gap in [.40] * 7:                               # a new song, though, is followed
            au._tempo(gap)
        self.assertAlmostEqual(60 / au.period, 150, delta=2)

    def test_the_tempo_holds_when_beats_go_unheard(self):
        from dmxpi.audio import Audio
        au = Audio()
        for gap in [.47, .46, .47, .48, .47, .94, .47, 1.41, .46, .30, .47]:     # 128 a minute, with gaps and one stray hit
            au._tempo(gap)
        self.assertAlmostEqual(60 / au.period, 128, delta=2)
        self.assertGreaterEqual(au.locked, 4)
        # the music plays on but the kick drops out: the beat is kept going, in time
        au.status, t = "ok", 100.0
        au.beat_at, n = t, au.beats
        while t < 100.0 + 3.9 * au.period:
            t += 1 / 30
            au.heard_at = t
            au.tick(t)
        self.assertEqual(au.beats - n, 3)
        self.assertLess(abs((au.beat_at - 100.0) / au.period - 3), .01)
        au.heard_at = t - 5                                  # the music stops: so does the beat
        for _ in range(60):
            t += 1 / 30
            au.tick(t)
        self.assertEqual(au.beats - n, 3)

    def test_live_buttons_of_the_users_own(self):
        pads = [{"id": "p1", "name": "Storm", "do": "cue", "scene": "lightning", "secs": 5}, {"id": "p2", "name": "Party", "do": "scene", "scene": "disco"}]
        self.assertTrue(self.cmd(op="set", pads=pads)["ok"])
        self.assertEqual([p["name"] for p in self.ctl.state()["pads"]], ["Storm", "Party"])
        self.cmd(op="pad.run", id="p2")
        self.assertEqual(self.ctl.state()["scene"], "disco")
        self.cmd(op="pad.run", id="p1")
        self.assertEqual(self.ctl.engine.cue_req, ("lightning", 5.0, False))
        self.assertFalse(self.cmd(op="pad.run", id="nope")["ok"])
        for bad in ([{"id": "p1", "name": "", "do": "on"}], [{"id": "p1", "name": "x", "do": "scene", "scene": "nope"}], [pads[0], pads[0]], [dict(pads[0], id="p%d" % k) for k in range(13)], "x"):
            self.assertFalse(self.cmd(op="set", pads=bad)["ok"], bad)
        self.cmd(op="set", knob_a=.2)
        self.assertEqual(self.ctl.state()["knob_a"], .2)

    def test_the_beat_can_be_followed_at_half_or_double(self):
        import types
        self.assertTrue(self.cmd(op="set", beat_mult=2)["ok"])
        self.assertEqual(self.ctl.state()["beat_mult"], 2)
        self.assertFalse(self.cmd(op="set", beat_mult=3)["ok"])
        eng = self.ctl.engine
        au = types.SimpleNamespace(beats=10, beat_at=100.0, period=.5)
        au.position = lambda now: au.beats + min(max(now - au.beat_at, 0.0) / au.period, .97)
        for mult, now, beat, since in ((1, 100.1, 10, .1), (2, 100.1, 20, .1), (2, 100.3, 21, .05), (.5, 100.1, 5, .1)):
            eng.s["beat_mult"] = mult
            pos, ago = eng._beat(au, now)
            self.assertEqual(int(pos), beat, (mult, now))
            self.assertAlmostEqual(ago, since, places=3, msg=str((mult, now)))
        au.beats, au.beat_at = 11, 100.5                    # at half, the odd beat is not one: the last was a beat ago
        pos, ago = eng._beat(au, 100.6)
        self.assertEqual(int(pos), 5)
        self.assertAlmostEqual(ago, .6, places=3)

    def test_a_leader_borrows_a_followers_ears(self):
        from dmxpi.audio import Audio
        from dmxpi.ears import Ears, HEAD
        there, here, now = Audio(), self.ctl.audio, 500.0
        self.assertIsNone(there.share(now))                  # nothing of its own to tell
        there.status, there.level, there.bands = "ok", .6, [.5, .2, .1]
        there.heard_at = now
        self.cmd(op="set", units=[{"ip": "2.0.0.20", "kind": "pi"}])
        ears = Ears(here, lambda: "", lambda ip: any(u["ip"] == ip for u in self.ctl.cfg["units"]))
        pack = lambda t: HEAD + json.dumps(there.share(t)).encode()
        ears.take(pack(now), "9.9.9.9", now)                 # not one of this controller's units
        self.assertFalse(here.active(now))
        ears.take(pack(now), "2.0.0.20", now)
        self.assertEqual((here.level, here.bands, here.active(now), ears.source), (.6, [.5, .2, .1], True, "2.0.0.20"))
        before = here.beats
        for i in range(1, 5):                                # its MIDI clock beats here too, bar and all
            there.clock_beat(now + i * .5, .5)
            ears.take(pack(now + i * .5), "2.0.0.20", now + i * .5)
        t = now + 2
        self.assertEqual((here.beats - before, here.period, t < here.clock_until, (here.beats - here.bar0) % 4), (4, .5, True, (there.beats - there.bar0) % 4))
        self.assertIsNone(here.share(t))                     # and it does not pass on what it borrowed
        self.assertFalse(here.active(t + 5))                 # the follower went quiet
        # MIDI notes and knobs heard by the follower act here, once each
        sent = []
        class Sock:
            def sendto(self, data, to): sent.append((data, to))
        far = Ears(there, lambda: "2.0.0.1", lambda ip: False)
        far._out = Sock()
        far.event("note", 60, 100)
        self.assertEqual((len(sent), sent[0][1]), (2, ("2.0.0.1", 6455)))
        self.ctl.ears.trusted = ears.trusted
        played = self.ctl.midi.played
        for data, _ in sent:
            self.ctl.ears.take(data, "2.0.0.20", t)
        self.ctl.ears.take(sent[0][0], "9.9.9.9", t)
        self.assertEqual((self.ctl.midi.played - played, self.ctl.midi.hits[-1][:2], self.ctl.midi.last[:2]), (1, (60, 100), ("note", 60)))
        Ears(there, lambda: "", lambda ip: False).event("note", 1, 1)     # no leader: nothing is sent
        here.status = "ok"                                   # its own microphone wins
        self.assertFalse(here.borrow(there.share(t), t + 6))
        here.status = "none"

    def test_other_software_can_drive_the_lights_over_art_net(self):
        from dmxpi import artnet
        art = self.ctl.engine.artnet = self.ctl.artnet
        art._mine = lambda sender: False
        art.on_dmx = self.ctl.engine.led                                 # a frame goes out as it arrives, not a turn later
        self.cmd(op="set", color=[1, 0, 0, 0, 0, 0], master=1.0)
        self.run_engine(1)
        frame = bytes([10, 20, 30, 40, 50, 60, 0, 0, 0, 90, 200]).ljust(512, b"\0")
        art.take(artnet.dmx_packet(0, 1, frame), "10.0.0.9", time.monotonic())
        self.run_engine(.1)
        self.assertEqual(self.dmx.buf[0], 255)                           # not listening: ignored
        self.assertTrue(self.cmd(op="set", artnet_in={"on": True, "universe": 0})["ok"])
        art.take(artnet.dmx_packet(0, 2, frame), "10.0.0.9", time.monotonic())
        self.run_engine(.1)
        self.assertEqual(list(self.dmx.buf[0:11]), [10, 20, 30, 40, 50, 60, 0, 0, 0, 90, 200])
        self.assertEqual(self.ctl.state()["taken"], "10.0.0.9")
        quick = bytes([1, 2, 3]) + frame[3:]
        art.take(artnet.dmx_packet(0, 3, quick), "10.0.0.9", time.monotonic())
        self.assertEqual(list(self.dmx.buf[0:3]), [1, 2, 3])
        self.run_engine(.1)                                              # and the loop does not put an older frame back
        self.assertEqual(list(self.dmx.buf[0:3]), [1, 2, 3])
        self.cmd(op="set", no_uv=True, no_strobe=True)                   # the guards hold even then
        art.take(artnet.dmx_packet(0, 4, frame), "10.0.0.9", time.monotonic())
        self.run_engine(.1)
        self.assertEqual((self.dmx.buf[5], self.dmx.buf[9], self.dmx.buf[0]), (0, 40, 10))
        self.assertEqual([artnet.read_reply(artnet.reply_packet("2.0.0.1", "Rig"), "x")[k] for k in ("name", "out")], ["Rig", True])
        art.heard = {0: (frame, time.monotonic() - 10, "10.0.0.9")}      # the sender went quiet: scenes carry on
        self.cmd(op="set", no_strobe=False)
        self.run_engine(.5)
        self.assertEqual((self.dmx.buf[0], self.ctl.state()["taken"]), (255, ""))
        # or, for a unit that only ever follows, the lights stay dark until it is led again
        self.assertTrue(self.cmd(op="set", artnet_in={"on": True, "universe": 0, "alone": "dark"})["ok"])
        self.run_engine(.5)
        self.assertEqual(sum(self.dmx.buf[0:80]), 0)
        self.assertFalse(self.cmd(op="set", artnet_in={"on": True, "universe": 0, "alone": "x"})["ok"])

    def test_a_tapped_flash_lasts_long_enough_to_see(self):
        eng = self.ctl.engine
        self.cmd(op="live", flash=5)
        self.cmd(op="live", flash=0)
        left = eng.flash_until - time.monotonic()
        self.assertTrue(.1 < left < .2, left)
        eng.flash_from -= 1                                  # held for a second, then let go: it ends at once
        eng.flash_until = time.monotonic() + 4
        self.cmd(op="live", flash=0)
        self.assertLessEqual(eng.flash_until, time.monotonic())

    def test_a_cue_plays_over_a_picked_colour_too(self):
        self.cmd(op="set", color=[0, 0, 1, 0, 0, 0], master=1.0)
        self.run_engine(1)
        self.assertEqual([self.rgb(i)[:3] for i in range(4)], [[0, 0, 255]] * 4)
        self.cmd(op="cue", scene="embers", secs=2)
        self.run_engine(1)
        self.assertTrue(any(self.rgb(i)[0] > 30 for i in range(4)) and all(self.rgb(i)[2] < 100 for i in range(4)), [self.rgb(i) for i in range(4)])
        self.run_engine(3)
        self.assertEqual([self.rgb(i)[:3] for i in range(4)], [[0, 0, 255]] * 4)

    def test_uv_can_be_ruled_out(self):
        self.cmd(op="set", scene="uvfull", master=1.0, fade=0)
        self.run_engine(1)
        self.assertEqual(self.rgb(0), [0, 0, 0, 0, 0, 255])
        self.assertTrue(self.cmd(op="set", no_uv=True)["ok"])
        for look in (dict(scene="uvfull"), dict(scene="blitz"), dict(color=[0, 0, 0, 0, 0, 1]), dict(color=[1, 1, 1, 1, 1, 1], strobe=1.0)):
            self.cmd(op="set", **look)
            for _ in range(8):
                self.run_engine(.25)
                self.assertEqual([self.rgb(i)[5] for i in range(4)], [0] * 4, look)
        self.cmd(op="set", color=[0, 0, 0, 0, 0, 1], strobe=0.0)
        self.run_engine(1)
        self.assertGreater(self.rgb(0)[2], 150)                          # violet from blue and red stands in
        self.cmd(op="cue", scene="blitz", secs=1)
        self.run_engine(.5)
        self.assertEqual(self.rgb(0)[5], 0)
        self.ctl._save_now()
        self.assertTrue(Controller(self.tmp.name, dev=True).state()["no_uv"])
        self.cmd(op="set", no_uv=False)
        self.run_engine(1)
        self.assertEqual(self.rgb(0)[5], 255)

    def test_schedule(self):
        import datetime
        when = [datetime.datetime(2026, 12, 21, 23, 29, 30, tzinfo=datetime.timezone.utc)]     # a Monday, 18:29 in Toronto
        self.ctl.clock = lambda: when[0]
        self.assertTrue(self.cmd(op="set", tz="America/Toronto", place=[43.65, -79.38], on=False)["ok"])
        self.assertFalse(self.cmd(op="set", tz="Mars/Olympus")["ok"])
        r = self.cmd(op="schedule.put", entry={"id": "eve", "days": [0], "at": "18:30", "do": "scene", "scene": "ocean"})
        self.assertEqual((r["ok"], r["clock"], r["today"]), (True, "Mon 18:29", {"eve": "18:30"}))
        self.cmd(op="schedule.put", entry={"id": "tue", "days": [1], "at": "18:31", "do": "scene", "scene": "embers"})
        self.cmd(op="schedule.put", entry={"id": "dusk", "sun": "sunset", "offset": 30, "do": "off"})
        self.ctl.schedule_tick()
        self.assertFalse(self.ctl.state()["on"])
        for minute in (30, 31):
            when[0] = when[0].replace(minute=minute)
            self.ctl.schedule_tick()
            self.ctl.schedule_tick()
        st = self.ctl.state()
        self.assertEqual((st["on"], st["scene"]), (True, "ocean"))        # Monday's fired; Tuesday's did not
        dusk = self.cmd(op="show.list")["today"]["dusk"]                 # sunset in Toronto on 21 December is about 16:44
        self.assertTrue("17:10" <= dusk <= "17:18", dusk)
        when[0] = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)   # a Pi that does not know the time
        self.assertIsNone(self.cmd(op="show.list")["clock"])
        for bad in ({"id": "x", "at": "25:00", "do": "on"}, {"id": "x", "at": "10:00", "do": "dance"}, {"id": "x", "at": "10:00", "do": "show", "show": "none"},
                    {"id": "x", "days": [], "at": "10:00", "do": "on"}, {"id": "x", "sun": "noon", "do": "on"}):
            self.assertFalse(self.cmd(op="schedule.put", entry=bad)["ok"], bad)
        self.assertEqual(len(self.cmd(op="schedule.remove", id="tue")["schedule"]), 2)
        self.ctl._save_now()
        self.assertEqual(len(Controller(self.tmp.name, dev=True).handle({"op": "hello"})["schedule"]), 2)

    def test_triggers(self):
        self.cmd(op="set", scene="uvfull", master=1.0, fade=0)
        t = {"id": "bell", "name": "Doorbell", "pin": 17, "quiet": 10, "do": "cue", "scene": "blitz", "secs": 2}
        r = self.cmd(op="trigger.put", trigger=t)
        self.assertEqual((r["ok"], r["triggers"][0]["when"]), (True, "low"))
        self.assertFalse(self.cmd(op="trigger.put", trigger=dict(t, id="two"))["ok"])       # the pin is taken
        self.assertFalse(self.cmd(op="trigger.put", trigger=dict(t, id="two", pin=3))["ok"])
        self.ctl.pins_tick({17: True}, 100.0)                              # held down as it starts: ignored
        self.assertIsNone(self.ctl.engine.cue_req)
        self.ctl.pins_tick({17: False}, 101.0)
        self.ctl.pins_tick({17: True}, 102.0)
        self.assertEqual(self.ctl.engine.cue_req[0], "blitz")
        self.run_engine(1)
        self.assertEqual(self.rgb(0), [255] * 6)
        self.ctl.pins_tick({17: False}, 103.0)
        self.ctl.pins_tick({17: True}, 104.0)                              # too soon after the last one
        self.assertIsNone(self.ctl.engine.cue_req)
        self.ctl.pins_tick({17: False}, 113.0)
        self.ctl.pins_tick({17: True}, 114.0)
        self.assertIsNotNone(self.ctl.engine.cue_req)
        self.assertTrue(self.cmd(op="trigger.test", id="bell")["ok"])
        self.assertEqual(self.cmd(op="trigger.remove", id="bell")["triggers"], [])

    def test_tap_tempo_and_moods(self):
        au = audio.Audio()
        self.ctl.audio = au
        self.ctl.engine = Engine(self.ctl.cfg, self.dmx, self.ctl.lock, audio=au)
        for k in range(4):                                               # four taps half a second apart, no microphone
            au.tap(50 + k * .5)
        self.assertAlmostEqual(au.period, .5, places=3)
        for k in range(300):
            au.tick(51.5 + k / 30)
        self.assertAlmostEqual(au.beats, 4 + 20, delta=1)                # it keeps beating at 120 a minute
        self.assertTrue(au.active(60) and au.lively(60))
        au.tap_stop()
        self.assertFalse(au.active(60))
        # a show prefers the steps that fit the room
        au.status = "ok"
        show = {"id": "mix", "name": "Mix", "fade": 0, "steps": [{"scene": "ocean", "secs": 4, "mood": "calm"}, {"scene": "disco", "secs": 4, "mood": "lively"},
                                                                 {"scene": "embers", "secs": 4, "mood": "calm"}]}
        self.assertTrue(self.cmd(op="show.put", show=show)["ok"])
        self.cmd(op="show.play", id="mix")
        seen = set()
        for _ in range(20):                                              # a silent room: only the calm steps
            self.run_engine(1)
            seen.add(self.ctl.state()["scene"])
        self.assertEqual(seen, {"ocean", "embers"})
        seen = []
        for k in range(int(24 / .032)):                                  # music starts: it moves to the lively step and stays
            now = self.clock + (k + 1) * .032
            au.feed(audio.synth(int(now * audio.RATE), audio.CHUNK, 124), now)
            self.ctl.engine.tick(now, .032)
            seen.append(self.ctl.state()["scene"])
        self.assertEqual(set(seen[-200:]), {"disco"})
        self.assertFalse(self.cmd(op="show.put", show=dict(show, steps=[{"scene": "ocean", "secs": 4, "mood": "sad"}]))["ok"])

    def test_midi_clock_and_notes(self):
        from dmxpi import midi
        au, beats, notes = audio.Audio(), [], []
        m = midi.Midi(on_beat=lambda now, period: (beats.append(now), au.clock_beat(now, period)), on_note=lambda n, v: notes.append((n, v)))
        tick = 60 / 77.9 / 24
        m.feed(bytes([0xFA]), 0)
        for k in range(24 * 8):                                          # eight beats of clock, with notes woven in
            m.feed(bytes([0xF8]) + (bytes([0x90, 60]) if k == 30 else bytes([0xF8 & 0, 100][1:]) if k == 31 else b""), k * tick)
        m.feed(bytes([0x90, 62, 0xF8, 90, 64, 0, 65, 1]), 8 * 24 * tick)   # a tick inside a message; running status; velocity 0 is a note off
        self.assertEqual(len(beats), 9)
        self.assertAlmostEqual(60 / m.period, 77.9, places=1)
        self.assertAlmostEqual(60 / au.period, 77.9, places=1)
        self.assertEqual(notes, [(60, 100), (62, 90), (65, 1)])
        now = 8 * 24 * tick
        self.assertTrue(m.running(now) and au.active(now) and not m.running(now + 2) and not au.active(now + 3))
        # a note can fire a trigger
        self.cmd(op="set", scene="uvfull")
        self.assertTrue(self.cmd(op="trigger.put", trigger={"id": "pad", "note": 36, "quiet": 0, "do": "cue", "scene": "blitz", "secs": 1})["ok"])
        self.ctl.note(40)
        self.assertIsNone(self.ctl.engine.cue_req)
        self.ctl.note(36)
        self.assertEqual(self.ctl.engine.cue_req[0], "blitz")
        self.assertFalse(self.cmd(op="trigger.put", trigger={"id": "bad", "note": 200, "do": "on"})["ok"])
        # a knob can drive the brightness; "learn" sees what came in last
        self.ctl.midi.feed(bytes([0xB0, 21, 64]), 5.0)
        self.assertEqual(self.cmd(op="midi.last")["number"], 21)
        self.assertTrue(self.cmd(op="set", midi_cc={"21": "master", "22": "speed"})["ok"])
        self.ctl.midi.feed(bytes([0xB0, 21, 127, 22, 0]), 6.0)
        st = self.ctl.state()
        self.assertEqual((st["master"], st["speed"], st["mode"]), (1.0, 0.0, "scene"))
        self.assertFalse(self.cmd(op="set", midi_cc={"21": "pin"})["ok"])
        st = self.cmd(op="midi.status")
        self.assertEqual((st["heard"], st["clock"]), ("Controller 22: 0 (channel 1)", False))
        self.assertGreater(st["bytes"], 5)
        # a program change picks a scene: favourites first
        self.ctl.midi.feed(bytes([0xC0, 2]), 7.0)
        self.assertEqual(self.ctl.state()["scene"], self.cmd(op="hello")["scenes"][2]["key"])
        self.cmd(op="set", favs=["ocean", "embers"])
        self.ctl.midi.feed(bytes([0xC0, 1]), 8.0)
        self.assertEqual(self.ctl.state()["scene"], "embers")
        # a scene can keep colours of its own
        self.cmd(op="show.stop")
        self.assertTrue(self.cmd(op="set", scene_palette={"scene": "rainbow", "palette": ["#00ff00"]})["ok"])
        self.cmd(op="set", scene="rainbow", mode="scene", master=1.0, fade=0)
        self.run_engine(3)
        for _ in range(8):
            self.run_engine(.5)
            self.assertEqual([(self.rgb(i)[0], self.rgb(i)[2]) for i in range(4)], [(0, 0)] * 4)
        self.assertFalse(self.cmd(op="set", scene_palette={"scene": "nope", "palette": []})["ok"])
        self.cmd(op="set", scene_palette={"scene": "rainbow", "palette": []})
        self.assertEqual(self.ctl.state()["palettes"], {})
        # a step of a show can bring its own colours
        self.cmd(op="show.put", show={"id": "p", "name": "P", "fade": 0, "steps": [{"scene": "rainbow", "secs": 30, "palette": ["#ff0000", "#00ff00"]}]})
        self.cmd(op="show.play", id="p")
        self.run_engine(2)                                               # the cue from the note above plays out first
        for _ in range(12):
            self.run_engine(.5)
            self.assertEqual([self.rgb(i)[2] for i in range(4)], [0] * 4)
        # MIDI start and stop can run a show
        self.assertTrue(self.cmd(op="set", midi_show="p")["ok"])
        self.assertFalse(self.cmd(op="set", midi_show="zz")["ok"])
        self.ctl.midi.feed(bytes([0xFC]), 20.0)
        self.assertEqual(self.ctl.state()["show"], "")
        self.ctl.midi.feed(bytes([0xFA]), 21.0)
        self.assertEqual(self.ctl.state()["show"], "p")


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
        for bad in ({"channels": ["red", "red"]}, {"channels": ["zoom"]}, {"channels": [0, 0]}, {"channels": []},
                    {"channels": ["red", 256]}, {"channels": ["red", True]}, {"kind": "laser"}, {"id": "Bad Id"},
                    {"name": ""}, {"channels": ["strobe", "red"]}, {"kind": "fog"}, {"channels": ["x"] * 65}):
            with self.assertRaises(ValueError, msg=str(bad)):
                P(dict(ok, **bad))
        self.assertEqual(len({p["id"] for p in profiles.BUILTIN}), len(profiles.BUILTIN))

    def test_library_files_build_into_a_signed_collection(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import build
        secret = bytes(range(32))
        stamp = ROOT / "library" / "serial-v2.json"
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
        self.assertFalse(self.cmd(op="type.put", type=dict(bar, channels=["gobo"]))["ok"])
        self.assertFalse(self.cmd(op="type.put", type=dict(bar, id=profiles.DEFAULT_LIGHT))["ok"])
        r = self.cmd(op="type.put", type=bar)
        self.assertIn({"id": "acme/bar/5ch", "name": "Acme Bar", "maker": "Acme", "kind": "light", "channels": 5, "held": [], "aim": False, "body": "par", "custom": True}, r["types"])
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
        for path in files + list(scenedata.BUILTIN_BY_KEY.values()):
            d = path if isinstance(path, dict) else scenedata.check(json.loads(path.read_text()))
            path = Path(d["id"])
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
        self.assertEqual(used | {"each", "notes", "formula"}, set(scenedata.PATTERNS))    # the library exercises every pattern ("each", "notes" and "formula" have tests of their own)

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
        self.assertIn({"key": "lib.t1", "name": "Test", "group": "party", "desc": "x", "shuffle": False, "custom": True, "mover": True}, r["scenes"])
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

    def test_a_scene_can_be_made_of_formulas_and_nothing_else(self):
        from dmxpi import formula
        env = dict(t=1.0, beat=2.25, i=1.0, n=4.0, x=1 / 3, level=.5, bass=.8, mid=.2, high=.1, energy=.5)
        for text, want in [("1 + 2 * 3", 7), ("2 ^ 3", 8), ("bass > .5", 1), ("pick(x < .2, 5, 6)", 6), ("frac(beat)", .25), ("clamp(9, 0, 1)", 1),
                           ("1 / 0", 0), ("10 ** 10 ** 10", 0), ("(-1) ** .5", 0), ("mix(2, 4, .5)", 3), ("-n + pi - pi", -4), ("tri(.25)", .5)]:
            self.assertAlmostEqual(formula.build(text)(env), want, places=6, msg=text)
        self.assertTrue(0 <= formula.build("noise(t * 3)")(env) <= 1)
        for bad in ["__import__('os')", "open", "t.real", "'a' * 3", "[1, 2]", "lambda: 1", "sin", "sin(1, 2)", "nope(1)", "x if x else 1", "t; t",
                    "(" * 300 + "1" + ")" * 300, "1+" * 70 + "1", "t = 1", "sin(*x)", "max(1, b=2)", "", None, "1e999", "f'{t}'", "t and 1", "not t", "t[0]", "~1"]:
            with self.assertRaises(ValueError, msg=str(bad)[:30]):
                formula.build(bad)
        d = scenedata.check({"id": "f1", "name": "Wave", "group": "mine", "layers": [
            {"pattern": "formula", "colors": ["#ff0000", "#0000ff"], "bright": "pulse(beat - x, 4)", "mix": "x"}]})
        sc = scenedata.DataScene(4, random.Random(1), d)
        sc.frame(0.0, .5)
        cols = [c for c, _ in sc.frame(.1, .5)]
        self.assertGreater(cols[0][0], .3)                          # the first light is red...
        self.assertGreater(cols[3][2], cols[3][0])                  # ...the last one blue
        self.assertTrue(all(0 <= v <= 1 for c in cols for v in c))
        with self.assertRaises(ValueError):
            scenedata.check(dict(d, layers=[dict(d["layers"][0], bright="exec(1)")]))

    def test_a_scene_can_have_sliders_of_its_own(self):
        d = scenedata.check({"id": "k1", "name": "Knobs", "group": "mine", "knobs": {"a": "Width"},
                             "layers": [{"pattern": "formula", "colors": ["#ffffff"], "bright": "a", "mix": "0"}]})
        self.assertEqual(d["knobs"], {"a": "Width"})
        sc = scenedata.DataScene(2, random.Random(1), d)
        sc.knobs = (.25, .5)
        self.assertAlmostEqual(sc.frame(0.0, .5)[0][0][0], .25)
        self.assertEqual(next(x for x in scenedata.listing({"k1": d}) if x["key"] == "lib.k1")["knobs"], {"a": "Width"})
        for bad in ({"c": "x"}, {"a": ""}, {"a": 3}, "a"):
            with self.assertRaises(ValueError):
                scenedata.check(dict(d, knobs=bad))

    def test_shuffle_includes_added_scenes(self):
        cfg = {"scene": "rainbow", "scene_lib": {"t1": scenedata.check(self.GOOD)}}
        eng = Engine(cfg, FakeDMX(), threading.RLock())
        picks = {eng._shuffle_pick() for _ in range(300)}
        self.assertIn("lib.t1", picks)
        self.assertNotIn("rainbow", picks)
        self.assertNotIn("pstrobe", picks)

    def test_scenes_change_on_four_bar_blocks_while_music_is_followed(self):
        import types
        eng = Engine({"scene": "rainbow"}, FakeDMX(), threading.RLock())
        au = types.SimpleNamespace(period=.5, beats=100, bar0=0, locked=6, clock_until=-1, tap_until=-1, lent_until=-1, active=lambda now: True)
        eng.audio, eng.music = au, 1.0

        def run(due, wait, t=0.0):
            """Beats every half second from t = 0; the time and beat count at which the change is made."""
            while t < due + 60:
                au.beats = 100 + int(t / .5)
                if eng._phrase(t, due, wait):
                    return round(t, 2), au.beats
                t += 1 / 30
        eng._phrase_mark()                                  # the last change was on beat 100
        t, beat = run(30.9, 30.9)                           # due just short of 62 beats on: the nearest block is 64
        self.assertEqual(((beat - 100) % 16, beat), (0, 164))
        self.assertAlmostEqual(t, 32.0, delta=.05)          # ...and on the beat itself
        self.assertEqual(run(2.2, 2.2)[1] % 4, 0)           # a short wait keeps to the bar
        au.clock_until, au.bar0 = 1e9, 99                   # a MIDI clock says where bar one is
        self.assertEqual((run(30.9, 30.9)[1] - 99) % 16, 1)
        au.clock_until, au.locked = -1, 0                   # no tempo to go by: the plain timer
        self.assertAlmostEqual(run(30.9, 30.9)[0], 30.9, delta=.05)
        au.locked, frozen = 6, au.beats                     # the beats stop coming: it does not wait for ever
        t = 0.0
        while not eng._phrase(t, 10.0, 30.0):
            t += 1 / 30
        self.assertLess(t, 10 + 4 + 1.6)

    def test_scenes_that_follow_sound_are_marked_and_shuffled_only_with_a_microphone(self):
        import types
        marks = {c["key"]: (c["group"], bool(c.get("mic")), bool(c.get("beat"))) for c in scenedata.listing({})}
        self.assertEqual(marks["organ"], ("party", True, False))
        self.assertEqual(marks["limelight"], ("ambient", True, False))
        self.assertEqual(marks["neon"], ("party", False, True))
        self.assertEqual(marks["riot"][1], False)                       # a glint on the cymbals does not make it a microphone scene
        self.assertNotIn("music", {g for g, _, _ in marks.values()})
        old = scenedata.check({"id": "o1", "name": "Old", "group": "music", "layers": [{"pattern": "sound", "colors": ["#ff0000"]}]})
        self.assertEqual(old["group"], "party")                         # scenes saved under the old section still load
        eng = Engine({"scene": "rainbow"}, FakeDMX(), threading.RLock())
        self.assertNotIn("organ", {eng._shuffle_pick() for _ in range(300)})
        eng.audio = types.SimpleNamespace(status="ok", lent_until=-1)
        self.assertIn("organ", {eng._shuffle_pick() for _ in range(300)})

    def test_shuffle_leaves_out_midi_scenes_when_no_notes_are_played(self):
        import collections, types
        cfg = {"scene": "rainbow", "favs": ["keys", "disco", "fade"], "shuffle_favs": True}
        eng = Engine(cfg, FakeDMX(), threading.RLock())
        self.assertEqual({eng._shuffle_pick() for _ in range(100)}, {"disco", "fade"})
        eng.midi = types.SimpleNamespace(hits=collections.deque([(60, 100, time.monotonic(), 1)]))
        self.assertEqual({eng._shuffle_pick() for _ in range(100)}, {"keys", "disco", "fade"})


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

    def test_any_scene_can_follow_the_loudness_and_the_kick(self):
        import types
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctl = Controller(tmp.name, dev=True)
        self.addCleanup(ctl._save_now)
        dmx = FakeDMX()
        au = types.SimpleNamespace(beats=4, beat_at=0.0, period=.5, level=1.0, bands=[1.0, 0, 0], status="ok", lent_until=-1, clock_until=-1, tap_until=-1, locked=0, gain=None,
                                   device="", loud=.5, active=lambda now: True, tick=lambda now: None, lively=lambda now: False)
        au.position = lambda now: au.beats + .5
        ctl.dmx, ctl.audio = dmx, au
        eng = ctl.engine = Engine(ctl.cfg, dmx, ctl.lock, audio=au)
        self.assertTrue(ctl.handle({"op": "set", "color": [1, 0, 0, 0, 0, 0], "master": 1.0, "music": True, "music_depth": 0.0})["ok"])

        def red(level, bass, **k):
            ctl.cfg.update(dict(music_dyn=0.0, music_kick=0.0), **k)
            au.level, au.bands = level, [bass, 0, 0]
            for i in range(90):
                eng.tick(1000 + i / 30, 1 / 30)
            return dmx.buf[10]      # this fixture's dimmer
        full = red(1.0, 1.0)
        self.assertGreater(full, 200)
        self.assertEqual(red(.1, .1), full)                                 # neither turned up: no difference
        self.assertLess(red(.1, 1.0, music_dyn=1.0), .35 * full)           # dynamics: a quiet passage dims
        self.assertEqual(red(1.0, 0.0, music_dyn=1.0), full)
        self.assertLess(red(1.0, 0.0, music_kick=1.0), .3 * full)          # kick: held back until the bass lands
        self.assertEqual(red(.1, 1.0, music_kick=1.0), full)
        au.status = "none"                                                  # a beat from a MIDI clock, and no microphone: nothing to dim by
        self.assertEqual(red(0.0, 0.0, music_dyn=1.0, music_kick=1.0), full)
        au.status = "ok"
        self.assertTrue(ctl.handle({"op": "set", "music_dyn": .4, "music_kick": .6})["ok"])
        self.assertEqual((ctl.cfg["music_dyn"], ctl.cfg["music_kick"]), (.4, .6))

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
