"""Moving heads, the room, scenes in Python, backups and AI tools."""
import json
import math
import random
import re
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from test_core import ROOT, FakeDMX

from dmxpi import codehost, mcp, ofl, profiles, scenecode, scenedata, scenes as SC, stage  # noqa: E402
from dmxpi import controller  # noqa: E402
from dmxpi.controller import DEFAULTS, PARTS, Controller  # noqa: E402
from dmxpi.httpd import make_server  # noqa: E402

SPOT = "generic/head-spot"
WASH = "generic/head-wash"
SCENE = "from dmxkit import *\n\n\nclass Mine(Scene):\n    name = 'Mine'\n    group = 'party'\n    desc = 'x'\n\n    def frame(self, t, energy):\n        return [%s] * self.n\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctl = Controller(self.tmp.name, dev=True)
        self.dmx = FakeDMX()
        self.ctl.engine.dmx = self.dmx
        self.now = time.monotonic()

    def tearDown(self):
        self.ctl._save_now()
        self.ctl.host.kill()
        self.ctl.bench.kill()
        self.tmp.cleanup()

    def cmd(self, op, **m):
        return self.ctl.handle(dict(m, op=op))

    def ok(self, op, **m):
        r = self.cmd(op, **m)
        self.assertTrue(r["ok"], r)
        return r

    def run_for(self, seconds, real=False):
        for _ in range(int(seconds * 30)):
            self.now += 1 / 30
            if real:
                time.sleep(1 / 60)
                self.now = max(self.now, time.monotonic())
            self.ctl.engine.tick(self.now, 1 / 30)
        return self.dmx.buf

    def heads(self, *types):
        types = types or (SPOT, WASH)
        addrs, a = [], 1
        for t in types:
            addrs.append(a)
            a += profiles.BUILTIN_BY_ID[t].n
        self.ok("fixtures.set", addrs=addrs, types=list(types))
        self.ok("set", fade=0, master=1)


class HeadTest(Base):
    def test_a_colour_wheel_picks_the_nearest_slot_and_does_not_dither(self):
        p, mem = profiles.BUILTIN_BY_ID[SPOT], {}
        slot = lambda c, lit=1: (p.light(c + (0, 0, 0), None, lit, 0, mem=mem), mem["wheel"])[1]   # noqa: E731
        self.assertEqual(slot((1, 0, 0)), 1)
        self.assertEqual(slot((0, 0, 1)), 3)
        self.assertEqual(slot((0, 1, 0), 0), 3, "a dark light leaves its wheel alone")
        edge = [slot((1, .27 + .02 * (k % 2), 0)) for k in range(10)]      # between red and amber
        self.assertEqual(len(set(edge)), 1)
        self.assertEqual(p.light((.5, 0, 0, 0, 0, 0), None, 1, 0, mem={})[7], 128, "the brightness goes to the dimmer")

    def test_sixteen_bits_flip_and_beam(self):
        d = dict(profiles.BUILTIN_BY_ID[SPOT].data, id="x/y", channels=["pan", "pan_fine", "tilt", "dimmer", "zoom", "gobo", "wheel"], flip=["zoom"])
        d.pop("strobe")
        p = profiles.Profile(d)
        out = p.light((1, 1, 1, 0, 0, 0), None, 1, 0, 1 / 3, 0, beam={"zoom": .25, "gobo": 2})
        self.assertEqual(out[0] * 256 + out[1], round(65535 / 3))
        self.assertEqual((out[4], out[5]), (191, 79))
        self.assertEqual(p.light((1, 1, 1, 0, 0, 0), None, 1, 0)[4], 128)

    def test_cmy_and_cells(self):
        p = profiles.Profile({"id": "x/c", "name": "C", "kind": "light", "channels": ["cyan", "magenta", "yellow", "dimmer"]})
        self.assertEqual(list(p.light((1, 0, 0, 0, 0, 0), None, .5, 0)), [0, 255, 255, 128])
        p = profiles.Profile({"id": "x/b", "name": "B", "kind": "light", "channels": ["red", "green", "blue", "red#2", "green#2", "blue#2"]})
        self.assertEqual(list(p.light((1, .2, 0, 0, 0, 0), None, 1, 0)), [255, 51, 0] * 2)

    def test_bad_extras_are_refused(self):
        ok = dict(profiles.BUILTIN_BY_ID[SPOT].data, id="x/y")
        for bad in ({"slots": {}}, {"slots": dict(ok["slots"], wheel=[{"from": 0, "to": 3, "name": "Red"}])}, {"slots": dict(ok["slots"], **{"4": []})}, {"beam": [20, 10]},
                    {"move": {"pan": 0}}, {"flip": ["zoom"]}, {"body": "duck"}, {"labels": {"0": "Pan"}}, {"channels": ["pan_fine", "wheel"]}, {"rest": {"zoom": 3}}):
            with self.assertRaises(ValueError, msg=str(bad)):
                profiles.Profile(dict(ok, **bad))

    def test_the_library_keeps_new_things_from_old_apps(self):
        import build
        secret = bytes(32)
        stamps = [ROOT / "library" / "serial.json", ROOT / "library" / "serial-v2.json"]
        before = [p.read_bytes() for p in stamps]
        try:
            old, new = (json.loads(json.loads(build.make_library(secret, f)[0])["body"])["fixtures"] for f in (1, 2))
        finally:
            for p, b in zip(stamps, before):
                p.write_bytes(b)
        self.assertTrue(all(profiles.Profile(d).format == 1 and not set(d) & {"slots", "move"} for d in old))
        heads = [d["id"] for d in new if d.get("body") == "head"]
        self.assertGreaterEqual(len(heads), 11)
        self.assertEqual(len(new) - len(old), len([d for d in new if profiles.Profile(d).format == 2]))


class RoomTest(Base):
    def test_aiming_lands_on_the_spot(self):
        rng = random.Random(4)
        for _ in range(400):
            pos, rot = [rng.uniform(0, 8), rng.uniform(1, 3), rng.uniform(0, 6)], [rng.uniform(0, 360), rng.choice([0, 180, 90]), rng.uniform(0, 360)]
            move, flip = {"pan": 540, "tilt": 270}, rng.choice([(), ("pan",), ("tilt",), ("pan", "tilt")])
            want = stage.heading(rot, rng.uniform(.2, .8), rng.uniform(.05, .95), move, flip)
            target = [p + 3 * v for p, v in zip(pos, want)]
            got = stage.heading(rot, *stage.aim(pos, rot, target, move, flip, (rng.random(), rng.random())), move, flip)
            self.assertGreater(sum(a * b for a, b in zip(want, got)), .9999)

    def test_a_head_goes_the_short_way(self):
        move = {"pan": 540, "tilt": 270}
        near, last = (.5, .5), None
        for k in range(200):
            a = k / 200 * 6.283
            import math
            near = stage.aim([4, 3, 3], [0, 180, 0], [4 + math.sin(a), 0, 3.8 + .5 * math.cos(a)], move, (), near)
            if last:
                self.assertLess(abs(near[0] - last[0]) * 540, 25)
            last = near

    def test_place_aim_and_save_positions(self):
        self.heads(SPOT, SPOT, "generic/rgb")
        ids = [x["id"] for x in self.ctl.state()["lights"]]
        self.ok("set", room={"w": 10, "d": 8, "h": 4})
        self.ok("light.set", index=0, pos=[2, 4, 1], rot=[0, 180, 0], home=[.5, .4], zone="Truss")
        self.ok("light.set", sel="heads", at=[5, 0, 4])
        self.run_for(.1)
        got = mcp.look(self.ctl)["lights"]
        for row in got[:2]:
            for a, b in zip(row["beam_lands_at"], (5, 0, 4)):
                self.assertAlmostEqual(a, b, delta=.12)
        self.ok("aim.put", id="centre", name="Centre")
        self.ok("light.set", sel="light:" + ids[0], to="home", beam={"gobo": 3})
        self.assertEqual((self.ctl.state()["lights"][0]["pan"], self.ctl.state()["lights"][0]["tilt"]), (.5, .4))
        self.assertEqual(self.run_for(.1)[8], 3 * 32 + 15)
        far = self.ctl.engine.aims[0]
        self.ok("aim.go", id="centre", over=1)
        self.ctl.engine.glide = (self.ctl.engine.glide[0], self.now, 1)
        self.run_for(.5)
        half = self.ctl.engine.aims[0]
        self.run_for(1)
        end = self.ctl.engine.aims[0]
        self.assertTrue(min(far[1], end[1]) < half[1] < max(far[1], end[1]))
        self.assertEqual(self.ctl.state()["lights"][0]["beam"], {})
        self.ok("light.set", sel="heads", pan=.5, fan={"pan": .1})
        self.assertEqual([round(x["pan"], 2) for x in self.ctl.state()["lights"][:2]], [.4, .6])
        for bad in ({"sel": "zone:nobody", "at": 3}, {"index": 9}, {"index": 0, "pos": [1, 2]}, {"index": 0, "beam": {"nose": 1}}, {"index": 0, "flip": ["roll"]}):
            if bad.get("sel"):
                continue
            self.assertFalse(self.cmd("light.set", **bad)["ok"], bad)
        # ids stay with their light when others go
        self.ok("fixtures.set", addrs=[13, 25], types=[SPOT, "generic/rgb"], order=[1, 2])
        self.assertEqual([x["id"] for x in self.ctl.state()["lights"]], ids[1:])
        self.assertEqual(list(self.ctl.state()["aims"][0]["lights"]), [ids[1]])

    def test_scenes_aim_heads_and_others_ignore_it(self):
        self.heads(SPOT, WASH, "generic/rgb")
        for key in ("ringmaster", "ballyhoo", "fan", "crossfire", "skywave", "searchlight", "huddle"):
            self.ok("set", scene=key)
            seen = set()
            for _ in range(100):
                self.run_for(.1)
                seen.add(self.ctl.engine.aims[0])
            self.assertGreaterEqual(len(seen), 4, key)
        st = self.ok("preview", stage=True)["st"]
        self.assertEqual([len(x) for x in st], [4, 4, 4])

    def test_a_show_step_sends_heads_somewhere(self):
        self.heads(SPOT)
        self.ok("light.set", index=0, pan=.2, tilt=.2)
        self.ok("aim.put", id="a", name="A")
        self.ok("light.set", index=0, pan=.7, tilt=.6)
        self.ok("show.put", show={"id": "s", "name": "S", "fade": 0, "steps": [{"scene": "warmglow", "secs": 2, "aim": "a"}, {"scene": "warmglow", "secs": 2}]})
        self.ok("show.play", id="s")
        self.run_for(1)
        self.assertEqual(self.ctl.engine.aims[0], (.2, .2))
        self.run_for(2)
        self.assertEqual(self.ctl.engine.aims[0], (.7, .6))

    def test_group_levels(self):
        self.ok("light.set", index=1, zone="Left")
        self.ok("set", color=[1, 0, 0, 0, 0, 0], master=1)
        self.run_for(2)
        self.ok("set", zone_level={"zone": "Left", "level": .5})
        self.run_for(1)
        px = self.ok("preview")["px"]
        self.assertAlmostEqual(px[1][0], px[0][0] / 2, delta=2)

    def test_many_lights(self):
        self.ok("set", units=[{"ip": "10.0.0.%d" % k} for k in range(2, 4)])
        self.ok("fixtures.set", addrs=[1 + 7 * k for k in range(64)], types=["generic/rgb"])
        self.run_for(.2)
        self.assertFalse(self.cmd("fixtures.set", addrs=[1 + 7 * k for k in range(65)])["ok"])
        self.assertLess(len(json.dumps(self.ok("hello"))), 65536, "the greeting must fit in one Bluetooth message")


class ChannelTest(Base):
    def test_channels_are_held_and_let_go(self):
        self.ok("set", mode="color", color=[1, 0, 0, 0, 0, 0])
        self.ok("dmx.test", addr=300, values=[7, None, 200], secs=.3)
        self.assertEqual(list(self.run_for(.05)[299:302]), [7, 0, 200])
        self.now += 1
        self.assertEqual(list(self.run_for(.05)[299:302]), [0, 0, 0])
        self.ok("dmx.test", addr=300, values=[9])
        self.ok("dmx.test", stop=True)
        self.assertEqual(self.run_for(.05)[299], 0)
        for bad in ({"addr": 0, "values": [1]}, {"addr": 512, "values": [1, 2]}, {"addr": 1, "values": [256]}, {"addr": 1, "values": []}, {"addr": 1, "values": [1], "secs": 999}):
            self.assertFalse(self.cmd("dmx.test", **bad)["ok"], bad)

    def test_the_next_free_address(self):
        self.assertEqual(self.ok("dmx.free", channels=3)["addrs"], [18])
        self.assertEqual(self.ok("dmx.free", channels=20, count=2)["addrs"], [78, 98])

    def test_a_fixture_from_the_open_fixture_library(self):
        fx = {"name": "Mini Spot", "categories": ["Moving Head"], "physical": {"lens": {"degreesMinMax": [12, 12]}},
              "wheels": {"Colour": {"slots": [{"type": "Open"}, {"type": "Color", "name": "Red", "colors": ["#ff0000"]}, {"type": "Color", "name": "Blue", "colors": ["#0000ff"]}]},
                         "Gobos": {"slots": [{"type": "Open"}, {"type": "Gobo", "name": "Dots"}]}},
              "availableChannels": {
                  "Pan": {"fineChannelAliases": ["Pan fine"], "capability": {"type": "Pan", "angleStart": "0deg", "angleEnd": "540deg"}},
                  "Tilt": {"capability": {"type": "Tilt", "angleStart": "0deg", "angleEnd": "200deg"}},
                  "Speed": {"capability": {"type": "PanTiltSpeed", "speedStart": "fast", "speedEnd": "slow"}},
                  "Colour": {"capabilities": [{"dmxRange": [0, 9], "type": "WheelSlot", "slotNumber": 1}, {"dmxRange": [10, 19], "type": "WheelSlot", "slotNumber": 1.5},
                                              {"dmxRange": [20, 29], "type": "WheelSlot", "slotNumber": 2}, {"dmxRange": [30, 255], "type": "WheelSlot", "slotNumber": 3}]},
                  "Gobos": {"capabilities": [{"dmxRange": [0, 9], "type": "WheelSlot", "slotNumber": 1}, {"dmxRange": [10, 255], "type": "WheelSlot", "slotNumber": 2}]},
                  "Shutter": {"capabilities": [{"dmxRange": [0, 9], "type": "ShutterStrobe", "shutterEffect": "Closed"}, {"dmxRange": [10, 19], "type": "ShutterStrobe", "shutterEffect": "Open"},
                                               {"dmxRange": [20, 255], "type": "ShutterStrobe", "shutterEffect": "Strobe", "speedStart": "slow", "speedEnd": "fast"}]},
                  "Dimmer": {"capability": {"type": "Intensity"}},
                  "Program": {"capabilities": [{"dmxRange": [0, 99], "type": "NoFunction"}, {"dmxRange": [100, 255], "type": "Effect", "effectName": "Auto"}]}},
              "modes": [{"name": "9-channel", "shortName": "9ch", "channels": ["Pan", "Pan fine", "Tilt", "Speed", "Colour", "Gobos", "Shutter", "Dimmer", "Program"]}]}
        self.assertEqual(self.ok("type.convert", fixture=fx)["modes"], [{"name": "9-channel", "channels": 9}])
        r = self.ok("type.convert", fixture=fx, mode="9-channel", maker="Acme")
        d = r["type"]
        self.assertEqual(d["channels"], ["pan", "pan_fine", "tilt", "move_speed", "wheel", "gobo", "strobe", "dimmer", 0])
        self.assertEqual((d["id"], d["body"], d["move"], d["strobe"]), ("acme/mini-spot/9ch", "head", {"pan": 540, "tilt": 200}, {"off": 14, "slow": 20, "fast": 255}))
        self.assertEqual([s["name"] for s in d["slots"]["wheel"]], ["Open", "Red", "Blue"])
        self.assertEqual([s["name"] for s in d["slots"]["8"]], ["No Function", "Auto"])
        self.assertEqual(len(r["notes"]), 1)
        self.ok("type.put", type=d)
        bar = {"name": "Bar", "matrix": {"pixelCount": [3, 1, 1]}, "availableChannels": {}, "templateChannels": {c + " $pixelKey": {"capability": {"type": "ColorIntensity", "color": c}} for c in ("Red", "Green", "Blue")},
               "modes": [{"name": "Pixels", "channels": [{"insert": "matrixChannels", "repeatFor": "eachPixelABC", "channelOrder": "perPixel", "templateChannels": ["Red $pixelKey", "Green $pixelKey", "Blue $pixelKey"]}]}]}
        self.assertEqual(ofl.convert(bar, "Pixels")[0]["channels"], ["red", "green", "blue", "red#2", "green#2", "blue#2", "red#3", "green#3", "blue#3"])
        self.assertFalse(self.cmd("type.convert", fixture={"name": 3})["ok"])


class SceneCodeTest(Base):
    def test_every_scene_is_python_that_runs_apart(self):
        for s in scenedata.listing({}):
            files = self.ok("scene.code", key=s["key"])["files"]
            self.assertIn("class ", files["scene.py"])
            r = self.ok("scene.check", files=files)
            self.assertIsNone(r["problem"], s["key"])
            self.assertEqual(r["scene"]["name"], s["name"])

    def test_change_a_built_in_scene_and_put_it_back(self):
        r = self.ok("scene.save", key="aurora", files={"scene.py": SCENE % "RED"})
        self.assertIsNone(r["problem"])
        row = next(x for x in r["scenes"] if x["key"] == "aurora")
        self.assertTrue(row["edited"] and row["name"] == "Mine")
        self.ok("set", scene="aurora", fade=0, master=1)
        for _ in range(100):
            self.run_for(.1, real=True)
            if self.ctl.engine.preview()[0][:3] == [255, 0, 0]:
                break
        self.assertEqual(self.ctl.engine.preview()[0][:3], [255, 0, 0])
        self.ctl._save_now()
        again = Controller(self.tmp.name, dev=True)      # it is still there after a restart, as files
        self.assertEqual(again.handle({"op": "scene.code", "key": "aurora"})["files"]["scene.py"], SCENE % "RED")
        self.assertNotIn("class Mine", (Path(self.tmp.name) / "data" / "config.json").read_text())
        self.assertIn("Aurora", self.ok("scene.code", key="aurora", original=True)["files"]["scene.py"])
        self.ok("scene.restore", key="aurora")
        self.assertEqual(self.ok("scene.code", key="aurora")["from"], "builtin")
        self.assertFalse(any((Path(self.tmp.name) / "data" / "scenes").iterdir()))

    def test_new_scenes_of_several_files_and_mistakes(self):
        files = {"scene.py": "from dmxkit import *\nfrom .helpers import tint\n\n\nclass Two(Scene):\n    name = 'Two'\n    group = 'party'\n\n    def frame(self, t, energy):\n        print('hi')\n        return [tint(i) for i in range(self.n)]\n",
                 "helpers.py": "def tint(i):\n    return '#ff0000' if i % 2 else (0, 1, 0)\n"}
        r = self.ok("scene.save", id="two", files=files)
        self.assertEqual((r["key"], r["problem"]), ("lib.two", None))
        self.assertIn("hi", r["prints"])
        bad = self.ok("scene.save", id="bad", files={"scene.py": SCENE % "1 / 0"})
        self.assertEqual((bad["problem"]["line"], bad["problem"]["file"]), (10, "scene.py"))
        self.assertNotIn("bad", self.ctl.cfg["scene_lib"])
        for f in ({"scene.py": "x = 1"}, {"other.py": ""}, {"scene.py": "class ("}, {"scene.py": SCENE % "RED", "../x.py": ""}, {"scene.py": "#" * 60000}):
            self.assertTrue(self.ok("scene.check", files=f)["problem"]["err"])
        self.assertFalse(self.cmd("scene.save", id="two", files=files)["ok"], "a new scene does not replace one that is there")
        self.ok("scene.remove", id="two")

    def test_a_layered_scene_becomes_python(self):
        for d in list(scenedata.BUILTIN_BY_KEY.values()) + [json.loads(p.read_text()) for p in sorted((ROOT / "library" / "scenes").glob("*.json"))]:
            cls = scenecode.load("t", {"scene.py": scenedata.as_python(d)})
            cls.key = d["id"]
            a, b = cls(4, random.Random(2)), scenedata.DataScene(4, random.Random(2), scenedata.check(d))
            for k in range(60):
                for x, y in zip(a.frame(k / 10, .5), b.frame(k / 10, .5)):
                    self.assertEqual(x[1], y[1])
                    for v, w in zip(x[0], y[0]):
                        self.assertAlmostEqual(v, w, delta=.01, msg=d["id"])

    def test_a_scene_that_hangs_does_not_stop_the_lights(self):
        slow = SCENE.replace("        return", "        while t > .3:\n            pass\n        return") % "RED"
        entry = {"files": {"scene.py": slow}, "meta": {"name": "Hang", "group": "party", "desc": "", "shuffle": True}}
        self.ctl.cfg["scene_lib"] = {"hang": entry}
        hang, codehost.HANG = codehost.HANG, .5
        try:
            self.ok("set", scene="lib.hang")
            worst, end = 0, time.monotonic() + 12
            while time.monotonic() < end and not self.ctl.engine.scene_err:
                t0 = time.perf_counter()
                self.ctl.engine.tick(time.monotonic(), 1 / 30)
                worst = max(worst, time.perf_counter() - t0)
                time.sleep(.02)
        finally:
            codehost.HANG = hang
        self.assertIn("too long", self.ctl.state()["scene_err"]["err"])
        self.assertLess(worst, .25)
        self.ok("set", scene="warmglow")
        self.run_for(.1)
        self.assertIsNone(self.ctl.state()["scene_err"])


class BackupTest(Base):
    def whole(self, ctl):
        text, at = "", 0
        while True:
            r = ctl.handle({"op": "config.export", "at": at})
            text += r["text"]
            at = len(text)
            if at >= r["size"]:
                return text

    def bring(self, ctl, text, **m):
        for at in range(0, len(text), 1000):
            self.assertTrue(ctl.handle({"op": "config.import", "text": text[at:at + 1000], "at": at})["ok"])
        return ctl.handle(dict(m, op="config.import"))

    def test_from_one_controller_to_another_and_back(self):
        self.heads(SPOT, WASH)
        self.ok("light.set", index=0, pos=[1, 2, 3], name="Left")
        self.ok("aim.put", id="a", name="A")
        self.ok("scene.save", id="mine", files={"scene.py": SCENE % "RED"})
        self.ok("show.put", show={"id": "s", "name": "S", "steps": [{"scene": "lib.mine"}]})
        self.ok("set", board=[{"id": "p", "name": "P", "items": [{"id": "a", "type": "xy", "sel": "heads", "w": 2, "h": 2}]}], room={"w": 12, "d": 9, "h": 5})
        self.ok("mcp.set", on=True)
        self.ok("pin.set", salt="00" * 16, key="11" * 32)
        text = self.whole(self.ctl)
        for secret in (self.ctl.cfg["mcp"]["hash"], "11" * 32):
            self.assertNotIn(secret, text)
        with tempfile.TemporaryDirectory() as tmp:
            other = Controller(tmp, dev=True)
            before = json.loads(json.dumps(other.backup()["settings"]))
            r = self.bring(other, text, apply=False)
            self.assertEqual((r["applied"], r["holds"]["lights"], r["holds"]["shows"]), (False, [2, 2], [1, 1]))
            r = self.bring(other, text, apply=True)
            self.assertTrue(r["applied"], r)
            a, b = json.loads(text)["settings"], other.backup()["settings"]
            self.assertNotEqual(a.pop("name"), None)
            b.pop("name")
            self.assertEqual(a, json.loads(json.dumps(b)))
            other.engine.dmx = FakeDMX()
            other.engine.tick(time.monotonic(), .03)
            other._save_now()
            self.assertEqual(Controller(tmp, dev=True).cfg["shows"], self.ctl.cfg["shows"])
            self.assertTrue(other.handle({"op": "config.undo"})["ok"])
            self.assertEqual(json.loads(json.dumps(other.backup()["settings"])), before)
            self.assertFalse(other.handle({"op": "config.undo"})["ok"])
            r = self.bring(other, text, apply=True, parts=["board"])
            self.assertEqual((len(other.cfg["board"]), len(other.cfg["fixtures"]), other.cfg["shows"]), (1, 4, []))
            for bad in ("{", "[]", '{"dmxpi":"backup","format":9,"settings":{}}', '{"dmxpi":"backup","format":1,"settings":{"fixtures":[1,2]}}'):
                self.assertFalse(self.bring(other, bad, apply=True)["ok"], bad)
            self.assertEqual(len(other.cfg["fixtures"]), 4)
            other.host.kill()
            other.bench.kill()

    def test_every_setting_is_in_a_backup_or_left_out_on_purpose(self):
        kept = {k for keys in PARTS.values() for k in keys}
        self.assertEqual(set(DEFAULTS) - kept, {"on", "mode", "scene", "shuffle", "show", "country", "mcp"})
        self.assertEqual(kept - set(DEFAULTS), set())


class PageTest(unittest.TestCase):
    """The page and the controller must know the same words."""
    PAGE = (Path(__file__).parent.parent / "pi" / "dmxpi" / "web" / "index.html").read_text(encoding="utf-8")

    def test_the_page_asks_only_for_what_there_is(self):
        ops = set(re.findall(r"\bop: '([a-z_.]+)'", self.PAGE))
        self.assertGreater(len(ops), 60)
        missing = [o for o in ops if o not in ("hello", "auth") and not hasattr(controller.Controller, "op_" + o.replace(".", "_"))]
        self.assertEqual(missing, [])

    def test_the_page_can_draw_every_widget(self):
        for w in controller.WIDGETS:
            self.assertIn("w.type === '%s'" % w, self.PAGE)

    def test_nothing_comes_from_elsewhere(self):
        self.assertEqual(re.findall(r"<(?:script|link|img)[^>]+(?:src|href)=.https?:", self.PAGE), [])

    def test_trying_a_fixture_before_it_is_set_up(self):
        with tempfile.TemporaryDirectory() as d:
            c = controller.Controller(d, dev=True)
            t = {"id": "custom/a-4ch", "name": "A", "maker": "Custom", "kind": "light", "channels": ["dimmer", "red", "green", 7]}
            r = c.handle({"op": "dmx.look", "type": t, "addr": 100, "color": [0, 1, 0, 0, 0, 0]})
            self.assertEqual((r["ok"], r["values"][0], r["values"][1], r["values"][3]), (True, 255, 0, 7))
            self.assertTrue(c.handle({"op": "get"})["state"]["testing"])
            self.assertFalse(c.handle({"op": "dmx.look", "type": "no/such", "addr": 1})["ok"])
            self.assertFalse(c.handle({"op": "dmx.look", "type": t, "addr": 600})["ok"])


class McpTest(Base):
    def setUp(self):
        super().setUp()
        self.srv = make_server(self.ctl, 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/mcp" % self.srv.server_address[1]
        self.key = None

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def rpc(self, method, params=None, mid=1, **headers):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if mid is not None:
            msg["id"] = mid
        h = dict({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}, **headers)
        if self.key:
            h["Authorization"] = "Bearer " + self.key
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url, json.dumps(msg).encode(), h), timeout=20) as r:
                body = r.read()
                return r.status, json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            return e.code, None

    def use(self, tool, **args):
        r = self.rpc("tools/call", {"name": tool, "arguments": args})[1]["result"]
        text = r["content"][0]["text"]
        return text if r["isError"] else json.loads(text)

    def test_nobody_gets_in_without_the_key(self):
        self.assertEqual(self.rpc("ping")[0], 404)
        key = self.ok("mcp.set", on=True)["key"]
        self.assertEqual(self.rpc("ping")[0], 401)
        self.key = "wrong"
        self.assertEqual(self.rpc("ping")[0], 401)
        self.key = key
        self.assertEqual(self.rpc("ping")[0], 200)
        self.assertEqual(self.rpc("ping", Origin="http://evil.example")[0], 403)
        self.assertNotIn(key, json.dumps(self.ctl.state()) + json.dumps(self.ctl.cfg))
        self.assertNotIn("key", self.ok("mcp.set", on=True))
        self.ok("mcp.set", on=False)
        self.assertEqual(self.rpc("ping")[0], 404)
        self.ok("mcp.set", on=True, new_key=True)
        self.assertEqual(self.rpc("ping")[0], 401)

    def test_an_assistant_sets_up_a_rig_and_writes_a_scene(self):
        self.key = self.ok("mcp.set", on=True)["key"]
        r = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})[1]["result"]
        self.assertEqual((r["protocolVersion"], r["serverInfo"]["name"]), ("2025-06-18", "dmxpi"))
        self.assertEqual(self.rpc("notifications/initialized", mid=None)[0], 202)
        tools = self.rpc("tools/list")[1]["result"]["tools"]
        self.assertEqual(len({t["name"] for t in tools}), len(tools))
        for u in self.rpc("resources/list")[1]["result"]["resources"]:
            self.assertGreater(len(self.rpc("resources/read", {"uri": u["uri"]})[1]["result"]["contents"][0]["text"]), 500, u)
        self.use("set_room", width=10, depth=8, height=4)
        added = self.use("add_fixtures", type=SPOT, count=2, name="Head", group="Truss")["added"]
        self.assertEqual([a["address"] for a in added], [78, 90])
        self.use("update_fixtures", sel="zone:Truss", position=[5, 4, 1], orientation=[0, 180, 0], aim_at=[5, 0, 5])
        self.assertIn("overlap", self.use("update_fixtures", sel="light:" + added[0]["id"], address=80))
        self.assertEqual(self.use("remove_fixtures", sel=[added[1]["id"]])["left"], 5)
        self.assertEqual(self.use("get_rig")["lights"][4]["position"], [5, 4, 1])
        self.assertIsNone(self.use("save_scene", id="ai", files={"scene.py": SCENE % "look(RED, at=(5, 0, 2))"})["problem"])
        self.use("play", scene="lib.ai")
        self.assertEqual(self.use("get_status")["scene"], "lib.ai")
        self.use("set_controls", color="#0000ff", sel="heads", brightness=1)
        self.run_for(2)
        self.assertEqual(self.use("look")["lights"][4]["shows"], "#0000ff")
        self.use("save_boards", pages=[{"id": "a", "name": "Main", "items": [{"id": "x", "type": "scene", "scene": "lib.ai"}]}])
        self.use("save_show", show={"id": "s", "name": "S", "steps": [{"scene": "aurora", "secs": 5}]})
        self.use("save_automation", kind="schedule", entry={"id": "e", "at": "18:30", "do": "show", "show": "s"})
        self.assertEqual(self.use("get_shows_and_automation")["schedule"][0]["show"], "s")
        b = self.use("export_backup")
        self.assertFalse(self.use("import_backup", backup=b)["applied"])
        self.assertTrue(self.use("import_backup", backup=b, apply=True)["applied"])
        self.use("undo_import")
        for op in ("pin.clear", "update.begin", "mcp.set", "auth"):
            self.assertIn("not for AI", self.use("command", message={"op": op}))
        self.assertEqual(self.use("command", message={"op": "dmx.free", "channels": 3})["addrs"], [18])
        self.assertIn("takes", self.use("get_status", nonsense=1))
        self.assertEqual(self.rpc("tools/call", {"name": "nope"})[1]["error"]["code"], -32602)
        self.assertEqual(self.rpc("nope")[1]["error"]["code"], -32601)



class RingTest(unittest.TestCase):
    """The LED ring round the lens of some heads, on the Betopper BSW200 whose channels were tried on a real one."""
    def setUp(self):
        self.d = json.loads((ROOT / "library/fixtures/betopper/bsw200.23ch.json").read_text())
        self.p = profiles.Profile(self.d)

    def ring(self, col, dim=1.0, **beam):
        return list(self.p.light(col, None, dim, 0.0, beam=beam, mem={})[18:21])

    def test_it_follows_the_look_and_the_brightness(self):
        red = (1, 0, 0, 0, 0, 0)
        self.assertEqual(self.ring(red), [255, 0, 0])
        self.assertEqual(self.ring(red, .5), [128, 0, 0])
        self.assertEqual(self.ring(red, 0.0), [0, 0, 0])
        self.assertEqual(self.ring(red, ring=.2), [51, 0, 0])
        self.assertEqual(self.ring(red, .5, ring=(0, 0, 1, 0, 0, 0)), [0, 0, 128])
        self.assertEqual(self.ring((.25, .5, .75, 0, 0, 0)), [64, 128, 191])        # the exact colour, whatever the wheel has

    def test_the_main_beam_still_uses_its_wheel(self):
        out = self.p.light((1, 0, 0, 0, 0, 0), None, 1.0, 0.0, mem={})
        self.assertEqual((out[5], out[6], out[7], out[8]), (255, 255, 11, 59))      # full, shutter open, red, no gobo
        self.assertIn("ring", self.p.can)
        self.assertFalse(self.p.mixes)
        self.assertRaises(ValueError, profiles.Profile, dict(self.d, channels=self.d["channels"][:20] + [0, 0, 0]))

    SWATCHES = {"Warm": (1, .55, .15, .2, 1, 0), "White": (1, 1, 1, 1, 1, 0), "Red": (1, 0, 0, 0, 0, 0), "Orange": (1, .22, 0, 0, 1, 0), "Yellow": (1, .75, 0, .6, .5, 0),
                "Green": (0, 1, 0, 0, 0, 0), "Teal": (0, 1, .6, 0, 0, 0), "Cyan": (0, 1, 1, 0, 0, 0), "Blue": (0, 0, 1, 0, 0, 0), "Purple": (.5, 0, 1, 0, 0, .6), "Magenta": (1, 0, 1, 0, 0, 0)}
    BEAM = {"Warm": "Orange yellow", "White": "Open", "Red": "Red", "Orange": "Orange red", "Yellow": "Yellow", "Green": "Green", "Teal": "Green", "Cyan": "Blue", "Blue": "Blue",
            "Purple": "Rose red", "Magenta": "Rose red"}

    def test_a_picked_colour_is_the_same_whatever_came_before_and_never_half_of_two(self):
        names = [s["name"] for s in self.d["slots"]["wheel"]]
        for name, col in self.SWATCHES.items():
            for start in range(len(names)):
                mem = {"wheel": start}
                for k in range(20):
                    self.p.light(col, None, 1.0, k / 30, mem=mem)
                self.assertEqual(names[mem["wheel"]], self.BEAM[name], "%s after %s" % (name, names[start]))
            far = sorted(profiles._apart([v / 255 for v in self.ring(col)], self.p.wheel[k]) for k in self.p.whole)
            self.assertGreater(far[1] - far[0], .05, "%s is as near to one colour as to another: which it gets would be chance" % name)
        out = self.p.light(self.SWATCHES["Cyan"], None, 1.0, 0.0, beam={"wheel": 10}, mem={})
        self.assertEqual(out[7], 83, "half and half can still be picked by hand")

    def test_its_strobe_stays_in_the_part_of_the_channel_that_flashes(self):
        at = [self.p.light((1, 1, 1, 0, 0, 0), k / 20, 1.0, 0.0, mem={})[6] for k in range(21)]
        self.assertEqual(at, sorted(at), "further up is faster")
        self.assertTrue(32 <= at[0] and at[-1] < 100, "from 100 on the light pulses slowly instead (measured)")
        self.assertEqual(self.p.light((1, 1, 1, 0, 0, 0), None, 1.0, 0.0, mem={})[6], 255)

    def test_white_is_white_on_a_light_without_lime_and_amber(self):
        rgb = profiles.BUILTIN_BY_ID["generic/rgb"]
        self.assertEqual(list(rgb.light(self.SWATCHES["White"], None, 1.0, 0.0)), [255, 255, 255])
        self.assertEqual(self.ring(self.SWATCHES["White"]), [255, 255, 255])

    def test_a_scene_can_give_it_a_colour(self):
        got = SC.tidy([SC.look("#ff0000", ring="#0000ff"), SC.look("#ff0000", ring=.3)], 2)
        self.assertEqual(got[0][2]["ring"], [0, 0, 1, 0, 0, 0])
        self.assertEqual(got[1][2]["ring"], .3)


class RingSceneTest(Base):
    def test_a_scene_drives_the_ring_and_no_strobe_holds_it_steady(self):
        d = json.loads((ROOT / "library/fixtures/betopper/bsw200.23ch.json").read_text())
        self.ok("type.put", type=d)
        self.ok("fixtures.set", addrs=[116], types=[d["id"]])
        r = self.ok("scene.save", id="ring", files={"scene.py": SCENE % "look(RED, ring=(0, 0, 1) if int(t * 10) % 2 else BLACK)"})
        self.assertIsNone(r["problem"])
        self.ok("set", fade=0, master=1, on=True, mode="scene", scene=r["key"])
        ring = lambda: tuple(self.run_for(1 / 30 + .001, real=True)[133:136])       # noqa: E731
        self.run_for(2, real=True)
        seen = [ring() for _ in range(40)]
        self.assertTrue(any(c[2] > 200 for c in seen) and any(c == (0, 0, 0) for c in seen), seen)
        st = self.ok("preview", stage=True)["st"][0]
        self.assertEqual(len(st[3]["ring"]), 3)
        json.dumps(st)
        self.ok("set", no_strobe=True)
        self.run_for(1.5, real=True)
        seen = [ring() for _ in range(40)]
        self.assertTrue(all(c[0] > 200 and c[2] < 30 for c in seen), "it follows the look instead of flashing: %s" % seen)
        self.ok("set", no_strobe=False)
        self.ok("live", blackout=True)
        self.assertEqual(tuple(self.run_for(1, real=True)[133:136]), (0, 0, 0))


class TuneTest(Base):
    """Zoom and focus tuned to the room."""
    def rig(self, key="bsw200.23ch", drop=(), **light):
        d = {k: v for k, v in json.loads((ROOT / ("library/fixtures/betopper/%s.json" % key)).read_text()).items() if k not in drop}
        self.ok("type.put", type=d)
        self.ok("fixtures.set", addrs=[1, 116], types=["generic/rgb", d["id"]])
        self.ok("light.set", index=1, pos=[7.2, .37, 2.25], rot=[0, 0, 0], limit=[45, 270], follow=False, **light)
        self.ok("set", fade=0, master=1, on=True, mode="color", colors=[[1, 1, 1, 0, 0, 0]] * 2)
        self.e = self.ctl.engine

    def chan(self, secs=.3):
        self.run_for(secs)
        b = self.dmx.buf[115:138]
        return {"dimmer": b[5], "gobo": b[8], "gobo2": b[9], "zoom": b[14], "focus": b[15]}

    def test_focus_follows_zoom_and_pattern(self):
        self.rig()
        for beam, focus in (({"gobo": 3, "zoom": 0}, 23), ({"gobo": 3, "zoom": 1}, 189), ({"gobo": 0, "gobo2": 4, "zoom": 0}, 115), ({"gobo2": 4, "zoom": 1}, 255), ({"gobo2": 0, "gobo": 3, "zoom": 128 / 255}, 133)):
            self.ok("light.set", index=1, beam=beam)
            self.assertAlmostEqual(self.chan()["focus"], focus, delta=1, msg=beam)
        self.ok("light.set", index=1, beam={"focus": .2})
        self.assertLess(self.chan()["focus"], 100, "the slider still softens it")

    def test_a_type_without_curves_is_left_alone(self):
        self.rig(drop=("sharp",), beam={"zoom": .5, "focus": .25})
        self.assertAlmostEqual(self.chan()["focus"], 64, delta=1)

    def test_five_stops_and_the_scenes_work_from_them(self):
        self.rig()
        steps = self.ok("tune.plan", index=1)["steps"]
        self.assertEqual([s["name"] for s in steps], ["Straight out", "Front wall", "Back wall", "Left wall", "Right wall"])
        self.assertTrue(all(s["kind"] == "stop" and abs(s["tilt"] - .5) * 270 <= 45.01 for s in steps))
        self.assertEqual([s["short"] for s in steps], [False, True, True, True, False])
        zooms = [.4, .2, .3, .5, .6]
        for s, z in zip(steps, zooms):
            s.update(zoom=z, focus=s["focus"] - .1)
        self.ok("tune.save", index=1, stops=[{k: s[k] for k in ("name", "pan", "tilt", "zoom", "focus", "wheel")} for s in steps])
        for s, z in zip(steps, zooms):
            self.ok("light.set", index=1, pan=s["pan"], tilt=s["tilt"], beam={"gobo": 3, "gobo2": 0, "zoom": None, "focus": None})
            c = self.chan()
            self.assertAlmostEqual(c["zoom"] / 255, z, delta=.02, msg=s["name"])
        self.ok("light.set", index=1, pan=.5, tilt=.5, beam={"zoom": 1})
        self.assertEqual(self.chan()["zoom"], 255, "a scene can still open it all the way")
        self.ok("light.set", index=1, beam={"zoom": 0})
        self.assertEqual(self.chan()["zoom"], 0)
        again = self.ok("tune.plan", index=1)["steps"]
        self.assertEqual([s["zoom"] for s in again], zooms, "tuning again starts from what was set")
        self.ok("light.set", index=1, beam={"zoom": .5})
        self.ok("tune.save", index=1)
        self.assertEqual(self.ctl.state()["lights"][1]["tune"], {})

    def leans(self, side, now=None):
        """How far towards a side of the room the head is told to lean, in degrees."""
        x = self.ctl.cfg["lights"][1]
        d = stage.heading(x["rot"], *(now or self.e.aims[1]), {"pan": 540, "tilt": 270}, x["flip"])
        return math.degrees(math.asin(max(-1, min(1, sum(a * b for a, b in zip(d, stage.SIDES[side]))))))

    def test_which_side_is_which(self):
        self.rig()
        plan = self.ok("tune.plan", index=1)
        self.assertEqual((list(plan["sides"]), [x["side"] for x in plan["leans"]]), (["back", "right", "front", "left"], ["front", "right"]))
        self.assertFalse(self.ok("tune.sides", index=1, seen=["front", "right"])["changed"])
        for seen in (["left", "front"], ["left", "back"], ["back", "right"], ["back", "left"]):
            self.ok("tune.sides", index=1, seen=seen)
            self.assertEqual([x["side"] for x in self.ok("tune.plan", index=1)["leans"]], seen)
            self.ok("light.set", index=1, at=[0, 1.5, 2.25])
            self.run_for(.2)
            self.assertGreater(self.leans("left"), 40, "aimed at the left wall, it leans left")
        for bad in (["left", "right"], ["left", "left"], ["left"], ["left", "ceiling"], None, "left"):
            self.assertFalse(self.cmd("tune.sides", index=1, seen=bad)["ok"], bad)
        self.assertFalse(self.cmd("tune.sides", index=0, seen=["left", "front"])["ok"], "a par has no sides to learn")

    def test_never_towards_a_side_to_avoid(self):
        self.rig()
        self.ok("tune.sides", index=1, seen=["left", "front"])
        self.ok("light.set", index=1, follow=True, avoid=["right", "front"])
        self.assertEqual([s["name"] for s in self.ok("tune.plan", index=1)["steps"]], ["Straight out", "Back wall", "Left wall"])
        self.ok("light.set", index=1, at=[8, 1, 2.25])
        self.run_for(.3)
        self.assertLess(self.leans("right"), .1)
        most = 0
        for scene in ("ballyhoo", "searchlight", "crossfire", "skywave", "disco", "fan"):
            self.ok("set", mode="scene", scene=scene, speed=1)
            for _ in range(24):
                self.run_for(.25)
                for now in (self.e.aims[1], self.e.seen[1]):       # where it is told to go, and where it has got to
                    for side in ("right", "front"):
                        self.assertLess(self.leans(side, now), .2, (scene, side))
                most = max(most, self.leans("left"), self.leans("back"))
        self.assertGreater(most, 15, "it still moves, the other way")
        for bad in ("left", ["up"], [1], {"left": 1}):
            self.assertFalse(self.cmd("light.set", index=1, avoid=bad)["ok"], bad)
        self.ok("light.set", index=1, avoid=[])
        self.assertEqual(self.ctl.state()["lights"][1]["avoid"], [])

    def test_leaning_freely_is_only_a_little(self):
        self.rig(avoid=["front"])
        self.ok("tune.show", index=1, pan=.5, tilt=1, free=True)
        self.run_for(.5)
        self.assertAlmostEqual(self.leans("front"), 20, delta=.5)
        self.ok("tune.show", index=1, pan=.5, tilt=1)
        self.run_for(.5)
        self.assertLess(self.leans("front"), .1)

    def test_every_way_between_two_places_stays_clear(self):
        rng, move = random.Random(4), {"pan": 540, "tilt": 270}
        for rot in ([0, 0, 0], [0, 180, 90], [35, 0, 120], [90, 90, 0]):
            sides = stage.around(rot)
            for avoid in ([sides[0]], sides[1:3], (sides[0], sides[2]), sides[:3], sides):
                for flip in ([], ["pan"], ["tilt"]):
                    f = stage.Fence(rot, move, flip, avoid, (60, 200))
                    for _ in range(30):
                        a, b = (f(rng.random(), rng.random(), rng.random() < .5) for _ in "ab")
                        d = stage.heading(rot, *(x + (y - x) * rng.random() for x, y in zip(a, b)), move, flip)
                        self.assertLess(max(sum(p * q for p, q in zip(d, stage.SIDES[s])) for s in avoid), 1e-6, (rot, avoid, flip))

    def test_showing_a_stop(self):
        self.rig()
        for on in (True, False):
            self.ok("set", on=on)
            self.run_for(2)
            self.ok("tune.show", index=1, pan=.4, tilt=.6, zoom=.3, focus=.7, wheel="gobo", slot=3)
            c = self.chan(3)
            self.assertEqual((c["zoom"], c["focus"], c["gobo"]), (76, 178, 19), "raw, so that what is set is what is seen")
            self.assertGreater(c["dimmer"], 100)
            self.assertEqual(sum(self.dmx.buf[0:3]), 0, "the others are dark")
            self.ok("tune.stop")
        self.assertEqual(self.chan(1)["dimmer"], 0)
        self.ok("set", on=True)
        self.ok("tune.show", index=1, tilt=1, secs=5)
        self.run_for(1)
        self.assertLessEqual((self.e.aims[1][1] - .5) * 270, 45.01, "its limit holds here too")
        self.ok("live", blackout=True)
        self.assertEqual(self.chan(1)["dimmer"], 0, "a blackout wins")
        self.assertIsNone(self.e.tuning)

    def test_a_type_without_curves_learns_them(self):
        self.rig(drop=("sharp",))
        steps = self.ok("tune.plan", index=1)["steps"]
        self.assertEqual([(s["wheel"], s["zoom"]) for s in steps if s["kind"] == "sharp"], [("gobo", 0), ("gobo", .5), ("gobo", 1), ("gobo2", 0), ("gobo2", .5), ("gobo2", 1)])
        up = {"name": "Straight out", "pan": .5, "tilt": .5, "zoom": .5, "focus": .5, "wheel": "gobo"}
        self.ok("tune.save", index=1, stops=[up], sharp={"gobo": [[0, .1], [.5, .5], [1, .8]], "gobo2": [[0, .4], [1, 1]]})
        self.ok("light.set", index=1, beam={"gobo": 3, "zoom": 1})
        self.assertAlmostEqual(self.chan()["focus"], 204, delta=1)
        self.ok("light.set", index=1, beam={"gobo2": 3, "zoom": 0})
        self.assertAlmostEqual(self.chan()["focus"], 102, delta=1)

    def test_it_says_no_to_nonsense(self):
        self.rig()
        for bad in (dict(index=0), dict(index=9)):
            self.assertFalse(self.cmd("tune.plan", **bad)["ok"])
        up = {"name": "Straight out", "pan": .5, "tilt": .5, "zoom": .5, "focus": .5, "wheel": "gobo"}
        for bad in ([dict(up, zoom=2)], [dict(up, name="Moon")], [up, up], [dict(up, wheel="wheel")], ["x"]):
            self.assertFalse(self.cmd("tune.save", index=1, stops=bad)["ok"], bad)
        self.assertFalse(self.cmd("tune.show", index=1, wheel="wheel")["ok"])


class PartTest(Base):
    """Moving heads take part in scenes that were made for pars."""
    def rig(self, scene, **light):
        d = json.loads((ROOT / "library/fixtures/betopper/bsw200.23ch.json").read_text())
        self.ok("type.put", type=d)
        self.ok("fixtures.set", addrs=[1, 21, 116], types=["generic/rgb", "generic/rgb", d["id"]])
        self.ok("light.set", index=2, pos=[4, .37, 3], rot=[0, 0, 0], **light)
        self.ok("set", fade=0, master=1, on=True, mode="scene", scene=scene, shuffle=False)
        self.prof, self.e = profiles.Profile(d), self.ctl.engine

    def watch(self, seconds):
        out = []
        for _ in range(int(seconds * 30)):
            self.run_for(1 / 30 + .001)
            ch = bytes(self.dmx.buf[115:138])
            out.append((self.e.aims[2], ch[5], ch[7], ch[9], sum(ch[18:21])))
        return out

    def test_a_scene_for_pars_moves_the_head_and_leaves_the_pars_as_they_were(self):
        self.rig("disco")
        seen = self.watch(20)
        self.assertGreater(len({s[0] for s in seen}), 3)
        self.assertTrue(any(s[1] > 200 for s in seen))
        self.assertTrue(any(sum(self.dmx.buf[0:3]) for _ in seen))

    def test_it_is_dark_while_a_wheel_turns_and_the_ring_stays_lit(self):
        self.rig("disco")
        seen = self.watch(40)
        far = lambda a, b: abs(a[0] - b[0]) * 540 > 14 or abs(a[1] - b[1]) * 270 > 8        # noqa: E731  a smaller step is made with the light on
        turns = [k for k in range(30, len(seen) - 10) if seen[k][2:4] != seen[k - 1][2:4] or far(seen[k][0], seen[k - 1][0])]
        self.assertGreater(len(turns), 4)
        for k in turns:
            self.assertTrue(all(s[1] == 0 for s in seen[k:k + 8]), seen[k:k + 8])
        self.assertTrue(any(seen[k][4] > 100 for k in turns))

    def test_a_pattern_picked_by_hand_is_covered_too_but_not_a_flash(self):
        self.rig("disco")
        self.ok("set", mode="color", colors=[[1, 1, 1, 0, 0, 0]] * 3)
        self.assertGreater(self.watch(2)[-1][1], 200)
        self.ok("light.set", index=2, beam={"gobo2": 3})
        seen = [s[1] for s in self.watch(2.5)]
        self.assertTrue(max(seen[1:22]) == 0 and seen[-1] > 200, seen)
        self.ok("light.set", index=2, beam={"gobo2": 5})
        self.ok("identify", index=2)
        self.assertGreater(max(s[1] for s in self.watch(.5)), 100)

    def test_a_head_that_is_stopped_stops_moving(self):
        moving = list(range(115, 120)) + [122, 123, 124, 125, 126, 127, 129, 130]            # aim, wheels, prism, zoom, focus
        ways = [(dict(on=False), dict(on=True)), (dict(master=0), dict(master=1))]
        ways = [("set", a, "set", b) for a, b in ways] + [("live", dict(blackout=True), "live", dict(blackout=False)), ("light.set", dict(index=2, level=0), "light.set", dict(index=2, level=1)),
                                                        ("light.set", dict(index=2, scenes="off"), "light.set", dict(index=2, scenes="join"))]
        for scene in ("disco", "ballyhoo"):
            self.rig(scene, beam={"gobo2_rot": .6, "prism_rot": .6})
            for op, stop, back, go in ways:
                self.watch(3)
                before = self.e.aims[2]
                self.ok(op, **stop)
                self.watch(.1)
                self.assertEqual(self.e.aims[2], before, (scene, stop, "it stays where it was"))
                still = [self.dmx.buf[k] for k in moving]
                self.assertEqual((self.dmx.buf[125], self.dmx.buf[127]), (0, 0), "nothing keeps turning")
                for _ in range(240):
                    self.run_for(1 / 30 + .001)
                    self.assertEqual([self.dmx.buf[k] for k in moving], still, (scene, stop))
                self.assertEqual(self.dmx.buf[120], 0)
                self.ok(back, **go)
                self.assertGreater(len({x[0] for x in self.watch(12)}), 2, (scene, go, "it moves again"))

    def test_a_stopped_head_can_still_be_aimed_by_hand(self):
        self.rig("disco")
        self.watch(3)
        self.ok("set", on=False)
        self.watch(1)
        self.ok("light.set", index=2, pan=.6, tilt=.55)
        self.watch(.2)
        self.assertEqual(self.e.aims[2], (.6, .55))
        self.ok("light.set", index=2, beam={"gobo": 3})
        self.watch(.2)
        self.assertEqual((self.e.aims[2], self.dmx.buf[123]), ((.6, .55), 19))
        self.now = time.monotonic()                 # a move by hand runs on the real clock
        self.ok("light.set", index=2, pan=.4, over=1)
        self.run_for(.4, real=True)
        self.assertTrue(.4 < self.e.aims[2][0] < .6, self.e.aims[2])
        self.run_for(.9, real=True)
        self.assertAlmostEqual(self.e.aims[2][0], .4, places=3)

    def test_a_light_can_be_told_not_to_follow_and_never_leaves_its_limits(self):
        self.rig("disco", follow=False, pan=.4, tilt=.6)
        self.assertEqual({tuple(round(v, 3) for v in s[0]) for s in self.watch(10)}, {(.4, .6)})
        self.ok("light.set", index=2, follow=True, amount=1, limit=[20, 90])
        for scene in ("disco", "pinball", "ballyhoo"):
            self.ok("set", scene=scene)
            for s in self.watch(12):
                self.assertTrue(abs(s[0][1] - .5) * 270 <= 20.01 and abs(s[0][0] - .5) * 540 <= 90.01, s)
        self.ok("set", scene="disco")
        self.assertGreater(len({round(abs(s[0][1] - .5) * 270) for s in self.watch(40)}), 3, "it moves about inside them, and is not stuck at the edge")
        self.ok("light.set", index=2, tilt=.95, pan=.95)
        self.ok("set", mode="color")
        self.run_for(1)
        self.assertTrue(abs(self.e.aims[2][1] - .5) * 270 <= 20.01, "aiming by hand stops there as well")
        self.assertFalse(self.cmd("light.set", index=2, limit=[20])["ok"])
        self.assertFalse(self.cmd("light.set", index=2, limit=["a", 3])["ok"])

    def test_the_live_view_shows_where_the_head_has_got_to(self):
        self.rig("disco", follow=False)
        self.ok("set", mode="color")
        self.run_for(3)
        lean = lambda: (self.ok("preview", stage=True)["st"][2][1] - .5) * 270       # noqa: E731
        self.assertAlmostEqual(lean(), 0, delta=.5)
        self.ok("light.set", index=2, tilt=.5 + 40 / 270)
        self.run_for(.3)
        self.assertAlmostEqual((self.e.aims[2][1] - .5) * 270, 40, delta=.1, msg="it is told at once")
        self.assertTrue(5 < lean() < 28, "under way, and not there yet: a real one was filmed to need .85 s for 50 degrees")
        self.run_for(2.5)
        self.assertAlmostEqual(lean(), 40, delta=.5)

    def test_a_light_on_the_floor_plays_on_the_ceiling_and_heads_keep_up(self):
        from dmxpi import scenes, stage
        for s in [x for x in scenes.SCENES if x.group == "moving"]:
            self.rig(s.key)
            self.ok("set", speed=.8)
            leans, told, real = [], [], []
            for _ in range(900):
                self.run_for(1 / 30 + .001)
                leans.append(abs(self.e.aims[2][1] - .5) * 270)
                told.append(self.e.aims[2][1])
                real.append(self.e.seen[2][1])
            self.assertLess(max(leans), 88, "%s sends a beam level or down from the floor" % s.key)
            span = lambda v: max(v[90:]) - min(v[90:])            # noqa: E731
            self.assertGreater(span(real), .75 * span(told), "%s asks for more than motors can do" % s.key)
        up, low = (stage.Light(pos=(4, y, 3), head=True) for y in (2.7, .3))
        self.assertEqual((up.lands, low.lands), (0.0, stage.ROOM["h"]))

    def test_scenes_use_all_the_lean_they_are_allowed_and_no_more(self):
        for limit, most in (([], 60), ([65, 270], 65), ([30, 270], 30)):
            self.rig("wildfire", limit=limit)
            leans = [abs(s[0][1] - .5) * 270 for s in self.watch(12)]
            self.assertLessEqual(max(leans), most + .1)
            self.assertGreater(max(leans), most * .9)

    def test_the_mix_goes_through_all_its_movements_and_keeps_clear_of_a_side(self):
        from dmxpi import parts
        self.rig("disco", limit=[65, 270], avoid=["front"])
        self.ok("set", speed=1)
        kinds = set()
        for _ in range(110 * 15):
            self.run_for(1 / 15 + .001)
            kinds.add(self.e.scene.player.kind)
            self.assertLess(stage.heading([0, 0, 0], *self.e.aims[2], {"pan": 540, "tilt": 270})[2], .01)
        self.assertEqual(kinds, set(parts.MIX))

    def test_every_built_in_scene_moves_the_heads_but_the_still_ones(self):
        from dmxpi import scenedata
        still = {x["key"] for x in scenedata.listing({}) if not x.get("mover")}
        self.assertEqual(still, {"uv", "uvfull", "limelight", "warmglow"})

    def test_smooth_parts_never_ask_more_than_motors_can_do(self):
        self.rig("sunburst", amount=1)
        seen = self.watch(40)
        for a, b in zip(seen[2:], seen[3:]):
            self.assertLessEqual(abs(a[0][0] - b[0][0]) * 540, 170 * .04 + .1)

    def test_only_scenes_that_move_the_heads_from_every_group(self):
        from dmxpi import scenedata
        self.rig("disco")
        text = 'from dmxkit import *\n\n\nclass Mine(Scene):\n    name = "%s"\n    group = "party"\n%s\n    def frame(self, t, energy):\n        return [RED for _ in self.lights]\n'
        self.ok("scene.save", id="goes", files={"scene.py": text % ("Goes", "")})
        r = self.ok("scene.save", id="stays", files={"scene.py": text % ("Stays", "    heads = False\n")})
        movers = {x["key"] for x in r["scenes"] if x.get("mover")}
        self.assertTrue({"disco", "sunset", "ballyhoo", "lib.goes"} <= movers)
        self.assertFalse({"uvfull", "limelight", "lib.stays"} & movers)
        self.ok("set", movers=True, shuffle=True)
        self.run_for(.1)
        groups = {x["key"]: x["group"] for x in scenedata.listing(self.ctl.cfg["scene_lib"])}
        picks = {self.e._shuffle_pick() for _ in range(80)}
        self.assertTrue(picks <= movers, picks - movers)
        self.assertTrue({"ambient", "party", "spooky", "moving"} <= {groups[k] for k in picks})
        self.ok("set", favs=["sunset", "uvfull", "ghosts"], shuffle_favs=True)
        self.assertEqual({self.e._shuffle_pick() for _ in range(20)}, {"sunset", "ghosts"})
        self.ok("set", shuffle_favs=False)
        self.ok("fixtures.set", addrs=[1, 21], types=["generic/rgb", "generic/rgb"])
        self.run_for(.1)
        self.assertEqual({groups[self.e._shuffle_pick()] for _ in range(20)}, {"party"}, "without a head in the rig it changes nothing")

    def test_every_part_is_sound_and_survives_the_trip_to_python_and_back(self):
        from dmxpi import parts, scenedata, scenes
        with_part = [s for s in scenes.SCENES if s.heads]
        self.assertGreaterEqual(len(with_part), 13)
        for s in with_part:
            self.assertEqual(eval(parts.text(s.heads), {"part": parts.part}), s.heads)
        d = {"id": "x", "name": "X", "group": "party", "layers": [{"pattern": "pulse", "colors": ["#ff0000"], "rate": 2}], "heads": {"kind": "fan", "size": .3}}
        cls = scenecode.load("x", {"scene.py": scenedata.as_python(d)})
        cls.key = "x"
        self.assertEqual(cls.definition()["heads"], scenedata.check(d)["heads"])
        for bad in ({"kind": "dance"}, {"kind": "fan", "size": 2}, {"kind": "fan", "ring": "loud"}, {"kind": "fan", "speed": 1}):
            with self.assertRaises(ValueError):
                parts.check(bad)

    def test_a_scene_of_ones_own_gets_a_part_and_can_name_or_refuse_one(self):
        for k, (heads, moves_it) in enumerate((("", True), ("    heads = False\n", False), ('    heads = part("jump", every=1)\n', True))):
            text = 'from dmxkit import *\n\n\nclass Mine(Scene):\n    name = "Mine"\n    group = "party"\n' + heads + "\n    def frame(self, t, energy):\n        return [RED if int(t * 2) % 2 else BLUE_ for _ in self.lights]\n"
            r = self.ok("scene.save", id="mine%d" % k, files={"scene.py": text.replace("BLUE_", "rgb('#0000ff')")})
            self.assertIsNone(r["problem"], r)
            self.rig(r["key"])
            self.run_for(.2, real=True)
            player = self.e.scene.player
            self.assertEqual(player and player.s["every"], {"": 4, "    heads = False\n": None}.get(heads, 1))
            aims = set()
            for _ in range(60):
                self.run_for(.1, real=True)
                aims.add(self.e.aims[2])
            self.assertEqual(len(aims) > 1, moves_it, heads)


class CapabilityTest(unittest.TestCase):
    """A scene in Python can do what the platform can, and the guide says how."""
    def scene(self, text, n=4):
        cls = scenecode.load("t", {"scene.py": text})
        cls.key = "t"
        return cls(n, random.Random(3))

    def test_the_guide_covers_everything_and_its_examples_run(self):
        from dmxpi import guide, kit, moves, scenes
        page = guide.markdown()
        shown = json.dumps(guide.SECTIONS)
        for name in kit.__all__:
            if name not in ("colorsys", "STROBE_FAST", "STROBE_SLOW"):
                self.assertTrue(re.search(r"\b%s\b" % name, shown), "the guide does not mention " + name)
        for name in [k for k in vars(scenes.Scene) if not k.startswith("_") and k not in ("key", "asked")] + [k for k in vars(scenes.Now) if not k.startswith("_")]:
            self.assertTrue(re.search(r"\b%s\b" % name, shown), "the guide does not mention " + name)
        for name in list(stage.Light.__slots__) + list(stage.Light.KIND) + list(profiles.BEAM) + sorted(scenes.AIMS) + list(moves.KINDS) + list(scenedata.PATTERNS):
            if name != "kind":
                self.assertTrue(re.search(r"\b%s\b" % name, shown), "the guide does not mention " + name)
        ran = 0
        for s in guide.SECTIONS:
            if s.get("code"):
                sc, ran = self.scene(s["code"]), ran + 1
                for k in range(200):
                    sc.sound = None if k < 50 else [.5, 1.0 if k % 15 < 3 else .1, .4, .3]
                    scenes.tidy(sc.frame(k / 30, .5), 4)
                self.assertIn(s["code"], page)
        self.assertGreaterEqual(ran, 4)

    def test_every_movement_stays_in_the_room_and_only_moves_heads(self):
        from dmxpi import moves
        for kind in moves.KINDS:
            for hear in (None, "bass"):
                sc = self.scene("from dmxkit import *\n\nclass A(Layers):\n    name = 'A'\n    layers = [layer('solid', colors=['#ff0000'])]\n    moves = [move(%r, size=1, rate=1, hear=%r)]\n" % (kind, hear))
                seen = set()
                for k in range(300):
                    sc.sound = [.5, 1.0 if k % 30 < 4 else .05, .2, .2]
                    out = sc.frame(k / 30, .5)
                    self.assertFalse(out[0][2], "a par is left alone")
                    x, y, z = out[1][2]["at"]
                    self.assertTrue(0 <= x <= 8 and y == 0 and 0 <= z <= 6)
                    seen.add((round(x, 1), round(z, 1)))
                self.assertGreater(len(seen), 4, kind)

    def test_a_light_on_the_floor_leans_the_way_it_is_told(self):
        from dmxpi import moves
        for rot in ([0, 0, 0], [90, 0, 0], [0, 180, 0]):
            x, y, z = stage.over(rot, (1, 0), 60)
            self.assertAlmostEqual(x, math.sin(math.radians(60)))
            self.assertAlmostEqual(abs(y), .5)
        low, high = (stage.Light(pos=(4, y, 3), head=True) for y in (.3, 2.7))
        self.assertEqual((low.to(.5, -1), high.to(.5, -1)), ({"lean": (.5, -1)}, {"at": (6.0, 0.0, 0.0)}))
        for kind in moves.KINDS:
            sc = self.scene("from dmxkit import *\n\nclass A(Scene):\n    name = 'A'\n    def frame(self, t, e):\n        return [RED] * self.n\n", 1)
            sc.lights = [low]
            go, far = moves.Mover(sc, kind, size=1, rate=.3), []
            for k in range(900):
                far.append(math.hypot(*go(k / 30, .5)[0]["lean"]))
            self.assertLessEqual(max(far), 1.2, kind)
            self.assertGreater(max(far), .7, kind)

    def test_hearing_and_hits(self):
        sc = self.scene("from dmxkit import *\n\nclass A(Scene):\n    name = 'A'\n    def frame(self, t, e):\n        return [RED] * self.n\n")
        self.assertEqual((sc.hear(0, "bass"), sc.hit(0, "bass")), (0.0, False))
        hits, last, worst = 0, 0, 0
        for k in range(1, 301):                 # ten seconds, two kicks a second
            sc.sound = [.5, 1.0 if k % 15 < 3 else .05, .3, .3]
            hits += sc.hit(k / 30, "bass")
            self.assertEqual(sc.hear(k / 30, "bass", .8), sc.hear(k / 30, "bass", .8))
            v = sc.hear(k / 30, "bass", .8)
            worst, last = max(worst, abs(v - last)), v
        self.assertEqual(hits, 21, "one at once, then one for each kick")
        self.assertLess(worst, .2, "smooth enough for a motor")

    def test_layers_with_movement_keep_their_python_and_refuse_nonsense(self):
        d = {"id": "a", "name": "A", "group": "mine", "layers": [{"pattern": "solid", "colors": ["#ff0000"]}], "moves": [{"kind": "fan", "hear": "bass", "size": .8}], "beam": {"zoom": .3, "gobo": "Dots"}}
        text = scenedata.as_python(scenedata.check(d))
        cls = scenecode.load("t", {"scene.py": text})
        cls.key = "a"
        self.assertEqual(cls.definition()["moves"], scenedata.check(d)["moves"])
        self.assertEqual(cls.definition()["beam"], {"zoom": .3, "gobo": "Dots"})
        for bad in ({"moves": [{"kind": "spin"}]}, {"moves": [{"kind": "fan", "size": 3}]}, {"moves": [{"kind": "fan", "hear": "drums"}]}, {"beam": {"pan": .2}}):
            with self.assertRaises(ValueError):
                scenedata.check(dict(d, **bad))

    def test_lights_survive_the_trip_to_the_other_process(self):
        a = stage.lineup(3)
        a[1].spots = {"Drums": {"pan": .2, "tilt": .3}}
        b = stage.unpack(json.loads(json.dumps(stage.pack(a))))
        for x, y in zip(a, b):
            for k in list(stage.Light.__slots__) + list(stage.Light.KIND):
                p, q = getattr(x, k), getattr(y, k)
                self.assertEqual(json.dumps(p), json.dumps(q), k)


class SizeTest(unittest.TestCase):
    def test_no_part_of_a_light_leaves_the_room(self):
        rng, room = random.Random(5), {"w": 8.0, "d": 6.0, "h": 3.0}
        for body, (lo, hi) in stage.SIZES.items():
            prof = type("P", (), {"where": {"pan": 0} if body == "head" else {}, "body": body})
            for k in range(200):
                rot = [rng.choice((0, 30, 90, 200)), rng.choice((0, 45, 90, 150, 180)), rng.uniform(0, 360)]
                pos, _ = stage.place(0, 1, room, {"pos": [rng.uniform(-1, 9), rng.uniform(-1, 4), rng.uniform(-1, 7)], "rot": rot}, prof)
                for c in range(8):
                    at = [p + q for p, q in zip(pos, stage.to_room([(lo, hi)[c >> a & 1][a] for a in range(3)], rot))]
                    self.assertTrue(all(-1e-3 <= v <= top + 1e-3 for v, top in zip(at, (8, 3, 6))), (body, rot, at))
        head = type("P", (), {"where": {"pan": 0}, "body": "head"})
        self.assertEqual(stage.place(0, 1, room, {"pos": [4, 0, 3], "rot": [0, 0, 0]}, head)[0], [4, .37, 3], "it stands on the floor")
        self.assertEqual(stage.place(0, 1, room, {"pos": [4, 2, 3], "rot": [0, 0, 0]}, head)[0], [4, 2, 3], "and is left alone elsewhere")

    def test_the_page_has_the_same_sizes(self):
        page = (ROOT / "pi" / "dmxpi" / "web" / "index.html").read_text()
        text = re.search(r"const SIZES = (\{.*?\});", page).group(1)
        sizes = json.loads(re.sub(r"(-?)(?<!\d)\.(\d)", r"\g<1>0.\2", re.sub(r"(\w+):", r'"\1":', text)))
        for body, box in stage.SIZES.items():
            self.assertEqual([list(x) for x in box], sizes[body], body)


class ReachTest(Base):
    """The same through the engine: names, special channels, fog and the world outside, for a scene in the sandbox."""
    def test_a_scene_reaches_the_rig(self):
        t = {"id": "test/spot", "name": "Spot", "maker": "T", "kind": "light", "channels": ["pan", "tilt", "dimmer", "red", "green", "blue", "gobo", 0],
             "slots": {"gobo": [{"from": 0, "to": 9, "name": "Open"}, {"from": 10, "to": 19, "name": "Dots"}], "7": [{"from": 100, "to": 109, "name": "Sound"}]}, "labels": {"7": "Function"}}
        self.ctl.cfg["library"] = {"test/spot": t}
        self.ok("fixtures.set", addrs=[1, 20], types=["test/spot", "generic/rgb"], fog=[{"addr": 100, "profile": "generic/fog-1ch"}])
        self.ok("aim.put", id="drums", name="Drums", sel="heads")
        code = SCENE.split("def frame")[0] + """def frame(self, t, energy):
        n, l = self.now, self.lights[0]
        ok = l.slots.get("gobo") == ["Open", "Dots"] and l.channels == ["Function"] and "Drums" in l.spots and 0 <= n.hour < 24 and n.cc.get(21) == .5 and n.no_uv
        if t > .2:
            self.puff(2, .5)
        return [look(GREEN if ok else RED, gobo="dots", ch={"Function": "Sound"}, **l.spots.get("Drums", {})) for l in self.lights]
""".replace("GREEN", "(0, 1, 0)")
        self.ctl.engine.midi = type("M", (), {"cc": {"21": .5}, "hits": []})()
        r = self.ok("scene.save", id="reach", files={"scene.py": code})
        self.assertIsNone(r["problem"], r["problem"])
        self.ok("set", no_uv=True, fog_cues=True, on=True, master=1, scene=r["key"], mode="scene")
        eng, fogged = self.ctl.engine, 0
        end = time.monotonic() + 10
        while time.monotonic() < end and not (fogged and eng.out[0][0][1] > .9):
            eng.tick(time.monotonic(), 1 / 30)
            fogged = max(fogged, self.dmx.buf[99])
            time.sleep(.02)
        self.assertIsNone(eng.scene_err)
        self.assertGreater(eng.out[0][0][1], .9, "the scene saw what it was looking for")
        self.assertEqual((self.dmx.buf[6], self.dmx.buf[7]), (14, 104))
        self.assertAlmostEqual(fogged, 128, delta=2)
        self.assertGreater(eng.puff[1] - eng.puff[0], 9.9, "the machine rests")

if __name__ == "__main__":
    unittest.main()
