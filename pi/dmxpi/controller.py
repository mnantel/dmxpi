"""The controller: settings, persistence and the command protocol.

Every client (web UI over HTTP, iOS app over Bluetooth) sends the same JSON commands
to Controller.handle() and gets a JSON reply: {"ok": true, ...} or {"ok": false, "err": "..."}.
"""
import collections
import hashlib
import hmac
import ipaddress
import json
import urllib.request
import math
import os
import random
import re
import secrets
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path

import datetime

from . import gpio, netcfg, scenes as SC
from .dmx import OpenDMX
from .artnet import ArtNet
from .ears import Ears
from .audio import Audio
from .midi import Midi
from . import profiles
from . import codehost, ofl, parts, scenecode, scenedata, stage, tune
from .engine import FPS, Engine
from .updater import UpdateError, Updater
from .version import __version__

PROTO = 2
KDF_ITERS = 20000    # PBKDF2-HMAC-SHA256 rounds the clients use to turn a PIN into a key
MAX_FIXTURES = 64       # what a Pi 3 keeps up with easily, with units on the network for the channels; see tools/soak.py
MAX_UNITS = 7
MAX_FOG = 8
MAX_LIBRARY = 64
MAX_SCENES = 40           # scenes stored on the controller, beyond the built-in ones
MAX_SHOWS = 12
MAX_STEPS = 40
STEP_SECS = (2, 3600)     # how long a step of a show may last
DWELL = (5, 3600)         # shuffle: seconds per scene (0 = decide from the Energy slider)
FADE_MAX = 10.0
ROLES = ("join", "hold", "off")   # what a light does while a scene plays
FEATURES = ["music_more", "beat_mult", "pads", "scene_knobs", "scene_share", "lights", "levels", "shows", "editor", "meter", "groups", "palette", "favs", "live", "plan", "tap", "extras", "moods", "midi", "no_uv", "knobs", "moves", "scene_pal", "step_move", "midi_mon", "note_scenes", "no_strobe", "peek", "artnet_in", "units", "ears", "looks", "fixtures2", "dmx_test", "room", "aims", "group_levels", "scene_code", "backup", "mcp", "board", "scene_moves", "scene_help", "heads", "movers", "tune", "sides"]
MAX_PLAN = 16             # schedule entries, and triggers
MAX_PALETTE = 6
MAX_PADS = 12             # buttons of the user's own on the Live screen
MAX_AIMS = 24             # saved positions of the moving heads
MAX_PAGES, MAX_WIDGETS = 8, 40     # boards: pages of controls laid out by the user
WIDGETS = ("scene", "show", "aim", "color", "level", "xy", "beam", "pad", "fader", "stage", "lights", "text", "play")
TEST_SECS = 20            # a channel being tried out by hand goes back to normal after this, unless it is asked for again
CHUNK = 30000             # a backup travels in pieces that fit in one Bluetooth message
MAX_BACKUP = 6000000
PARTS = {                 # what a backup holds, by the names the user ticks
    "rig": ("fixtures", "profiles", "fog", "library", "lights", "colors", "units", "room", "aims", "fog_level", "fog_every", "fog_for", "fog_cues", "zones", "zone_levels"),
    "scenes": ("scene_lib", "levels", "palettes", "favs", "hidden", "shuffle_favs", "movers", "palette"),
    "shows": ("shows", "midi_show"),
    "plan": ("schedule", "triggers", "tz", "place", "midi_cc"),
    "board": ("board", "pads"),
    "settings": ("master", "speed", "strobe", "dwell", "fade", "music", "music_depth", "music_dyn", "music_kick", "beat_mult", "mic_pick", "no_strobe", "no_uv", "knob_a", "knob_b", "artnet_in"),
    "name": ("name",),
}
KNOBS = ("master", "speed", "scene_level", "fog_level", "knob_a", "knob_b", "music_depth", "music_dyn", "music_kick")   # what a MIDI knob can drive
DOES = ("on", "off", "toggle", "scene", "show", "cue", "fog")   # what a schedule entry or a trigger can do   # what this controller can do beyond the first protocol
FOG_EVERY = (30, 3600)   # automatic fog: seconds between puffs
FOG_FOR = (1, 20)        # seconds per puff, and the longest manual burst
DEFAULTS = {
    "name": "",
    "on": True,
    "master": 0.8,
    "mode": "color",          # color | scene
    "colors": [],             # one 6-tuple per fixture
    "strobe": 0.0,
    "scene": "warmglow",
    "speed": 0.5,             # the Energy slider
    "shuffle": False,
    "music": False,           # follow the music, when a microphone is plugged in
    "fixtures": [1, 21, 41, 61],   # start address of each light
    "profiles": [],                # fixture definition id of each light
    "fog": [],                     # fog machines: [{"addr": 100, "profile": "generic/fog-1ch"}]
    "library": {},                 # fixture definitions sent to this controller, by id
    "fog_level": 1.0,              # how hard fog machines pump
    "fog_every": 0,                # automatic fog: seconds between puffs, 0 = off
    "fog_for": 5,                  # seconds per puff
    "fog_cues": False,             # let scenes that ask for fog use the fog machine
    "scene_lib": {},               # scenes sent to this controller, by id (see scenedata.py)
    "country": "",            # Wi-Fi regulatory country chosen in the UI ("" = as installed)
    "lights": [],             # per light: {"name": "", "level": 1.0, "scenes": "join"} (see ROLES)
    "levels": {},             # scene key -> that scene's own brightness (absent = full)
    "shows": [],              # sequences of scenes (see check_show)
    "show": "",               # id of the show that is playing
    "dwell": 0,               # shuffle: seconds per scene, 0 = automatic
    "fade": 1.2,              # seconds to crossfade from one look to the next
    "music_depth": 0.7,       # how far the brightness dips between beats when following music
    "music_dyn": 0.0,         # ...how far it follows the loudness: quiet passages dim, loud ones are full
    "music_kick": 0.0,        # ...and how far it waits for the bass: dim until the kick lands
    "zones": {},              # group of lights -> scene it plays instead of the main one
    "palette": [],            # colours every scene is played in ([] = its own)
    "palettes": {},           # scene key -> colours that scene is always played in
    "midi_show": "",          # the show that MIDI start plays and MIDI stop ends ("" = none)
    "favs": [],               # favourite scenes
    "hidden": [],             # scenes kept out of the way
    "shuffle_favs": False,    # shuffle among the favourites rather than the group
    "movers": False,          # show and shuffle only the scenes that move the heads, from every group
    "schedule": [],           # see check_plan
    "triggers": [],
    "pads": [],               # the user's own Live buttons: {"id", "name", "do", ...} (see check_pad)
    "knob_a": 0.5,            # two sliders that a scene's formulas can read, as a and b
    "knob_b": 0.5,
    "beat_mult": 1.0,         # follow the music at half (.5) or double (2) the tempo found
    "tz": "",                 # time zone for the schedule, e.g. "America/Toronto" (set by the page)
    "place": [],              # [latitude, longitude], for sunrise and sunset
    "mic_pick": "",           # which sound input to listen to, by name ("" = the first)
    "midi_cc": {},            # MIDI knobs: controller number -> what it drives (see KNOBS)
    "artnet_in": {"on": False, "universe": 0, "alone": "carry"},   # let other lighting software drive the lights over Art-Net
    "units": [],          # the other units this one leads, each a universe: [{"id", "ip", "universe", "name", "label", "kind": node | pi}]
    "room": dict(stage.ROOM),  # the room the lights are in, in metres: {"w", "d", "h"} (see stage.py)
    "aims": [],               # saved positions: [{"id", "name", "lights": {light id: {"pan", "tilt", "beam"}}}]
    "zone_levels": {},        # group of lights -> its brightness (absent = full)
    "board": [],              # pages of controls: [{"id", "name", "items": [widget]}] (see check_board)
    "mcp": {},                # AI tools: {"on", "hash": of the key they must show} (see mcp.py)
    "no_strobe": False,       # safety: no strobing, and no flashing faster than about three times a second
    "no_uv": False,           # safety: never light a UV emitter, whatever a scene or a colour asks for
}
# Commands that can take seconds: transports run these off their event loop.
SLOW = {"wifi.scan", "wifi.connect", "wifi.saved", "wifi.forget", "update.commit", "sys.logs", "scene.check", "scene.save", "scene.try", "config.import", "config.undo"}
SSH_USER = "dmx"  # created by tools/build_image.sh when the image is built with an SSH key


# Commands that work on a locked controller, and commands that need to know who is asking.
OPEN_OPS = {"hello", "auth"}
SESSION_OPS = {"hello", "auth", "pin.set"}
RESET_FILES = ["/boot/firmware/dmxpi-reset-pin", "/boot/firmware/dmxpi-reset-pin.txt",
               "/boot/dmxpi-reset-pin", "/boot/dmxpi-reset-pin.txt"]


class Err(Exception):
    """A problem to report to the client."""


class Session:
    """One client connection. When a PIN is set, only authenticated sessions may do anything."""

    def __init__(self, authed=False):
        self.authed = authed


def device_id():
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("Serial"):
                return line.split(":")[1].strip()[-4:].upper()
    except OSError:
        pass
    return ("%012X" % uuid.getnode())[-4:]


def _unit(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        raise Err("bad " + what)
    return min(max(float(v), 0.0), 1.0)


def _color(v):
    if not isinstance(v, list) or len(v) != 6:
        raise Err("a colour is 6 numbers: red, green, blue, lime, amber, uv")
    return [_unit(x, "colour") for x in v]


BLANK = {"name": "", "level": 1.0, "scenes": "join", "zone": "", "pan": .5, "tilt": .5, "move": "still", "swing": .5, "id": "", "pos": [], "rot": [], "home": [.5, .5], "flip": [], "beam": {}, "follow": True, "amount": .7, "limit": [], "avoid": [], "tune": {}}
MOVES = ("still", "circle", "sweep", "nod", "eight")      # how a moving head sways around where it is aimed


def sun_time(day, lat, lon, rise):
    """When the sun rises or sets on a date at a place, as a UTC datetime (None if it does neither)."""
    g = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    eq = 229.18 * (.000075 + .001868 * math.cos(g) - .032077 * math.sin(g) - .014615 * math.cos(2 * g) - .040849 * math.sin(2 * g))
    decl = (.006918 - .399912 * math.cos(g) + .070257 * math.sin(g) - .006758 * math.cos(2 * g) + .000907 * math.sin(2 * g)
            - .002697 * math.cos(3 * g) + .00148 * math.sin(3 * g))
    la = math.radians(lat)
    cos_h = math.cos(math.radians(90.833)) / (math.cos(la) * math.cos(decl)) - math.tan(la) * math.tan(decl)
    if not -1 <= cos_h <= 1:
        return None
    h = math.degrees(math.acos(cos_h))
    minutes = 720 - 4 * (lon + (h if rise else -h)) - eq
    return datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc) + datetime.timedelta(minutes=minutes)


class Controller:
    def __init__(self, base, dev=False):
        self.base = Path(base)
        self.dev = dev
        self.data = self.base / "data"
        self.data.mkdir(parents=True, exist_ok=True)
        self.id = device_id()
        self.lock = threading.RLock()
        self.cond = threading.Condition(self.lock)
        self.rev = random.randrange(1, 1 << 20)  # random start: a restart never looks like "no change"
        self.shows_rev = random.randrange(1, 1 << 20)   # goes up when the list of shows changes; clients then ask for it
        self.listeners = []
        self.cfg = self._load()
        self.tokens = collections.deque(maxlen=32)   # HTTP clients that have proved they know the PIN
        self.nonces = collections.OrderedDict()      # challenge -> expiry
        self.auth_fails = 0
        self.auth_locked_until = 0.0
        self.net = netcfg.make()
        self.net_state = {"wifi": None, "ips": [], "host": ""}
        self.updater = Updater(self.base)
        self.dmx = OpenDMX(fps=FPS)
        self.artnet = ArtNet()
        self.audio = Audio(on_change=lambda: self._bump())
        self.audio.want = self.cfg["mic_pick"]
        # each MIDI message acts here and, when this controller is following one, is passed on to its leader
        both = lambda kind, act: lambda a, b=0: (self.ears.event(kind, a, b), act(a, b) if kind in ("note", "cc") else act(a))[1]
        self.midi = Midi(on_beat=lambda now, period: self.audio.clock_beat(now, period), on_note=both("note", self.note), on_change=lambda: self._bump(), on_cc=both("cc", self.knob))
        self.midi.on_pc = both("pc", self.program)
        self.midi.on_transport = both("transport", lambda start: self.transport(bool(start)))
        self.engine = Engine(self.cfg, self.dmx, self.lock, on_shuffle=self._bump, audio=self.audio)
        self.engine.wall = self._wall
        self.host, self.bench = codehost.Host(), codehost.Host()     # the user's own scenes: one process to play them, one to try them out
        self.engine.host = self.host
        self.engine.midi = self.midi
        self.engine.artnet = self.artnet
        self.artnet.on_dmx = self.engine.led
        # a follower tells its leader what it hears; a leader takes that only from DMXPi units it leads
        self.ears = Ears(self.audio, lambda: self._leader(), lambda ip: any(u["ip"] == ip and u["kind"] == "pi" for u in self.cfg["units"]))
        self.ears.on_event = self._from_follower
        self.artnet.set_targets(self.cfg["units"])
        self.artnet.listen, self.artnet.name, self.artnet.base = self.cfg["artnet_in"]["on"], self.cfg["name"] or "DMXPi", self.cfg["artnet_in"]["universe"]
        self.on_rename = None       # set by the Bluetooth service
        self.port = 0               # the web port, once it is being served
        self.wire_net = None        # the network the Ethernet port is on, once known
        self._save_timer = None
        self._stopping = threading.Event()
        self.pins = gpio.Pins()
        self.clock = lambda: datetime.datetime.now(datetime.timezone.utc)   # tests put their own in
        self._minute = None         # the last minute the schedule looked at
        self._pin_state = {}        # trigger id -> [was triggered, time it last fired]
        self.looks = {}             # drawings of scenes, once asked for
        self._coming = {}           # a backup being sent in pieces
        self._check_pin_reset()

    # ---- lifecycle
    def start(self):
        if self.cfg["country"]:
            try:
                self.net.set_country(self.cfg["country"])
            except Exception as e:
                print("could not set Wi-Fi country:", e, flush=True)
        self.dmx.start()
        self.audio.start()
        self.midi.start()
        self.artnet.start()
        self.ears.start()
        self.engine.start()
        threading.Thread(target=self._watch, name="watch", daemon=True).start()
        threading.Thread(target=self._watch_pins, name="pins", daemon=True).start()

    def shutdown(self):
        self._stopping.set()
        self._save_now()
        self.pins.close()
        self.engine.stop()
        for _ in range(3):
            for k in range(len(self.cfg["units"])):  # leave the other units' lights dark too
                self.artnet.send(k, bytes(512))
        self.dmx.stop()
        self.host.kill()
        self.bench.kill()

    def _watch(self):
        """Notice adapter and network changes so clients hear about them."""
        last_dmx, next_net = None, 0.0
        while not self._stopping.is_set():
            st = (self.dmx.status(), getattr(self.engine, "taken", ""), self._lent(), tuple(self.artnet.status(k) for k in range(len(self.cfg["units"]))))
            if st != last_dmx:
                last_dmx = st
                self._bump()
            if time.monotonic() >= next_net:
                self.refresh_net()
                next_net = time.monotonic() + 8
            try:
                self.follow_node()
                self.schedule_tick()
            except Exception as e:
                print("schedule error:", repr(e), flush=True)
            self._stopping.wait(1.0)

    # ---- things that happen by themselves: the schedule, and triggers on the Pi's pins
    def local_now(self):
        """The time where the controller is, or None while the Pi does not know the time."""
        now = self.clock()
        if now.year < 2024:         # no clock chip: until the network sets the time, it is 1970-something
            return None
        zone = self._zone(self.cfg["tz"])
        return now.astimezone(zone) if zone else now

    def _wall(self):
        """The time of day for scenes: hours as numbers, 21.5 for half past nine."""
        now = self.local_now()
        if now is None:
            return None
        out = {"hour": round(now.hour + now.minute / 60, 2), "weekday": now.weekday()}
        for k in ("sunrise", "sunset") if self.cfg["place"] else ():
            t = sun_time(now, self.cfg["place"][0], self.cfg["place"][1], k == "sunrise")
            t = t and t.astimezone(now.tzinfo)
            out[k] = round(t.hour + t.minute / 60, 2) if t else None
        return out

    def entry_time(self, e, day):
        """"HH:MM" at which a schedule entry fires on a day (a local datetime), or None."""
        if "at" in e:
            return e["at"]
        if not self.cfg["place"]:
            return None
        t = sun_time(day, self.cfg["place"][0], self.cfg["place"][1], e["sun"] == "sunrise")
        if t is None:
            return None
        t = (t + datetime.timedelta(minutes=e["offset"])).astimezone(day.tzinfo)
        return "%02d:%02d" % (t.hour, t.minute)

    def schedule_tick(self):
        now = self.local_now()
        if now is None:
            return
        minute = now.strftime("%Y%m%d%H%M")
        if minute == self._minute:
            return
        first, self._minute = self._minute is None, minute
        if first:                   # just started: do not replay whatever this minute holds
            return
        for e in list(self.cfg["schedule"]):
            if e["on"] and now.weekday() in e["days"] and self.entry_time(e, now) == now.strftime("%H:%M"):
                print("schedule:", e["do"], e.get("scene") or e.get("show") or "", flush=True)
                self.run(e)

    def _watch_pins(self):
        while not self._stopping.wait(.05):
            want = {t["pin"]: t["when"] for t in self.cfg["triggers"] if t["on"] and "pin" in t}
            if not want and not self.pins.lines:
                self._stopping.wait(1.0)
                continue
            try:
                self.pins.watch(want)
                self.pins_tick(self.pins.read(), time.monotonic())
            except Exception as e:
                print("trigger error:", repr(e), flush=True)
                self._stopping.wait(2.0)

    def pins_tick(self, levels, now):
        for t in list(self.cfg["triggers"]):
            st = self._pin_state.setdefault(t["id"], [True, -1e9])   # starts "held", so a pin stuck on at power-up does nothing
            if "pin" not in t:
                continue
            down = bool(levels.get(t["pin"])) and t["on"]
            if down and not st[0] and now - st[1] >= t["quiet"]:
                st[1] = now
                print("trigger:", t["name"] or "pin %d" % t["pin"], flush=True)
                self.run(t)
            st[0] = down

    def note(self, number, velocity=127):
        """A MIDI note came in: fire the triggers that wait for it."""
        now = time.monotonic()
        for t in list(self.cfg["triggers"]):
            st = self._pin_state.setdefault(t["id"], [False, -1e9])
            if t["on"] and t.get("note") == number and now - st[1] >= t["quiet"]:
                st[1] = now
                print("trigger:", t["name"] or "note %d" % number, flush=True)
                self.run(t)

    def program(self, number):
        """A MIDI program change: program 1 is the first favourite (or, with none, the first scene), and so on."""
        c = self.cfg
        keys = [k for k in c["favs"] if scenedata.known(k, c["scene_lib"])] or [x["key"] for x in scenedata.listing(c["scene_lib"]) if x["key"] not in c["hidden"]]
        if number < len(keys):
            self.handle({"op": "set", "scene": keys[number], "mode": "scene"})

    def transport(self, start):
        """MIDI start or stop: play or end the show chosen for it."""
        if start:
            self.audio.bar0 = self.audio.beats      # the next beat is the first of a bar
        sid = self.cfg["midi_show"]
        if sid and any(x["id"] == sid for x in self.cfg["shows"]):
            if start:
                self.handle({"op": "show.play", "id": sid})
            elif self.cfg["show"] == sid:
                self.handle({"op": "show.stop"})

    def knob(self, number, value):
        """A MIDI knob moved: drive what it is mapped to."""
        what = self.cfg["midi_cc"].get(str(number))
        if what:
            self.handle({"op": "set", what: round(value / 127, 3)})

    @staticmethod
    def _knobs(v):
        if not isinstance(v, dict) or any(not re.match(r"^\d{1,3}$", str(k)) or int(k) > 119 or what not in KNOBS for k, what in v.items()):
            raise Err("midi_cc is {controller number: one of %s}" % ", ".join(KNOBS))
        return {str(int(k)): what for k, what in v.items()}

    @staticmethod
    def _net_units(v, old=()):
        """The units this controller leads. Each keeps its id, so lights stay with their unit when the list changes."""
        if not isinstance(v, list) or len(v) > MAX_UNITS:
            raise Err("up to %d units" % MAX_UNITS)
        out, used = [], set()
        for u in v:
            if not isinstance(u, dict):
                raise Err("bad unit")
            try:
                ip = str(ipaddress.IPv4Address(u.get("ip")))
            except (ValueError, TypeError):
                raise Err("a unit's address looks like 2.0.0.10")
            uni, name, label, kind, uid = u.get("universe", 0), u.get("name", ""), u.get("label", ""), u.get("kind", "node"), u.get("id")
            if isinstance(uni, bool) or not isinstance(uni, int) or not 0 <= uni <= 32767:
                raise Err("the Art-Net universe is 0 to 32767")
            if not isinstance(name, str) or len(name) > 18 or not isinstance(label, str) or len(label) > 24 or kind not in ("node", "pi"):
                raise Err("bad unit")
            if isinstance(uid, bool) or not isinstance(uid, int) or uid < 1 or uid in used:
                uid = None
            out.append({"id": uid, "ip": ip, "universe": uni, "name": name, "label": label.strip(), "kind": kind})
            used.add(uid)
        if len({(u["ip"], u["universe"]) for u in out}) != len(out):
            raise Err("two units have the same address and universe")
        top = max([u["id"] or 0 for u in out] + [u["id"] for u in old] + [0])
        for u in out:
            if u["id"] is None:
                top += 1
                u["id"] = top
        return out

    def _from_follower(self, kind, a, b):
        """A MIDI message heard by a unit this controller leads: act on it as if it had come in here."""
        now, md = time.monotonic(), self.midi
        if kind == "note":
            md.last, md.played = ("note", a, now), md.played + 1
            md.hits.append((a, b, now, md.played))
            self.note(a, b)
        elif kind == "cc":
            md.last = ("cc", a, now)
            self.knob(a, b)
        elif kind == "pc":
            self.program(a)
        elif kind == "transport":
            self.transport(bool(a))

    def announce(self):
        """Tell the network this controller is here, under its name, for the app to find."""
        if self.port and not self.dev:
            netcfg.advertise(self.cfg["name"] or "DMXPi", self.port)

    def _leader(self):
        who = getattr(self.engine, "taken", "")
        try:
            return str(ipaddress.IPv4Address(who))
        except ValueError:
            return ""

    def _lent(self):
        """The unit whose microphone or clock this controller is using, or ""."""
        return self.ears.source if time.monotonic() < self.audio.lent_until else ""

    def follow_node(self):
        """A unit whose address was handed out by a router can come back with another: find it by name."""
        for k, a in enumerate(list(self.cfg["units"])):
            now = time.monotonic()
            if not a.get("name"):
                continue
            # A unit with both a cable and Wi-Fi answers at two addresses. The cable is the one to
            # use: steadier, and it is what the lighting network is. So a unit found on Wi-Fi while
            # its cable was out goes back to the cable when it answers there again.
            wire = getattr(self, "wire_net", None)
            cabled = lambda ip: bool(wire) and ipaddress.ip_address(ip) in wire
            seen = self.artnet.named_all(a["name"], now)
            best = next((ip for ip in seen if cabled(ip)), None)
            if self.artnet.status(k) in ("ok", "looking", "there, but not following"):
                if not best or cabled(a["ip"]):
                    continue
                ip = best
            else:
                ip = best or (seen[0] if seen else None)
            if ip and ip != a["ip"] and not any(u["ip"] == ip for u in self.cfg["units"]):
                print("art-net: %s moved from %s to %s" % (a["name"], a["ip"], ip), flush=True)
                with self.lock:
                    self.cfg["units"] = [dict(u, ip=ip) if u["id"] == a["id"] else u for u in self.cfg["units"]]
                    self.artnet.set_targets(self.cfg["units"])
                self._bump(save=True)

    def op_units_follow(self, m):
        """Tell another of these controllers to follow this one: to play what it is sent on its own adapter."""
        try:
            ip = str(ipaddress.IPv4Address(m.get("ip")))
        except (ValueError, TypeError):
            raise Err("bad address")
        uni = m.get("universe", 0)
        if isinstance(uni, bool) or not isinstance(uni, int) or not 0 <= uni <= 32766:
            raise Err("bad universe")
        body = json.dumps({"op": "set", "artnet_in": {"on": True, "universe": uni}}).encode()
        try:
            req = urllib.request.Request("http://%s:%d/api/cmd" % (ip, m.get("port", 80) if isinstance(m.get("port", 80), int) else 80), body, {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=6) as r:
                ok = json.loads(r.read()).get("ok")
        except (OSError, ValueError) as e:
            raise Err("could not reach the unit at %s" % ip)
        if not ok:
            raise Err("that unit would not follow; switch on \u201cFollow another controller\u201d on its own page")
        return {}

    def op_artnet_scan(self, m):
        """Every Art-Net node that answers on the network, and the state of the Ethernet port."""
        return {"nodes": self.artnet.scan(), "wired": self.net.wired()}

    def op_dmx_health(self, m):
        """How evenly frames are made, arrive and leave since this was last asked: for finding a stutter."""
        skipped, self.artnet.skipped = self.artnet.skipped, 0
        return {"loop": self.engine.pace.report(), "adapter": self.dmx.pace.report() if hasattr(self.dmx, "pace") else None,
                "led": dict(self.artnet.pace.report(), out_of_order=skipped), "sent": self.artnet.sent}

    def op_dmx_peek(self, m):
        """What is on the wire right now: the channel values of every light and fog machine."""
        with self.dmx.lock:
            wire = bytes(self.dmx.data[1:513])
        wire += bytes(getattr(self.engine, "wire2", b"")).ljust(512 * 7, b"\0")
        lights, fog = profiles.rig(self.cfg)
        row = lambda addr, prof: {"addr": addr, "roles": [c if isinstance(c, str) else "" for c in prof.data["channels"]],
                                  "values": list(wire[addr - 1:addr - 1 + prof.n])}
        return {"lights": [row(a, p) for a, p in lights], "fog": [row(a, p) for a, p in fog]}

    def op_wired_get(self, m):
        return {"wired": self.net.wired()}

    def op_wired_set(self, m):
        """Give the Ethernet port a fixed address such as "2.0.0.1/8", or "" for automatic."""
        addr = m.get("addr", "")
        if addr != "":
            try:
                i = ipaddress.IPv4Interface(addr)
                if not 8 <= i.network.prefixlen <= 30:
                    raise ValueError
                addr = str(i)
            except (ValueError, TypeError):
                raise Err("an address looks like 2.0.0.1/8")
        try:
            self.net.set_wired(addr)
        except netcfg.NetError as e:
            raise Err(str(e))
        return {"wired": self.net.wired()}

    def op_midi_status(self, m):
        """What is coming in over MIDI right now, for checking a connection."""
        md, now = self.midi, time.monotonic()
        clock = md.running(now) and md.period > 0
        return {"device": md.device, "status": md.status, "bytes": md.count, "clock": clock,
                "bpm": round(60 / md.period, 1) if clock else 0,
                "heard": md.heard[0] if md.heard else "", "heard_age": round(now - md.heard[1], 1) if md.heard else None}

    def op_midi_last(self, m):
        """The last note or knob that came in, and how long ago: for "learn"."""
        last = self.midi.last
        return {"kind": last[0], "number": last[1], "age": round(time.monotonic() - last[2], 2)} if last else {"kind": None}

    def run(self, a):
        """Do what a schedule entry or a trigger asks."""
        do = a["do"]
        if do in ("on", "off", "toggle"):
            self.handle({"op": "set", "on": do == "on" or do == "toggle" and not self.cfg["on"]})
        elif do == "scene":
            self.handle({"op": "set", "scene": a["scene"], "on": True})
        elif do == "show":
            self.handle({"op": "show.play", "id": a["show"]})
        elif do == "cue":
            self.engine.hit(a["scene"], a["secs"], a.get("fog"))
        elif do == "fog" and self.cfg["fog"]:
            self.engine.fog_burst(a["secs"])

    def refresh_net(self):
        try:
            st = self.net.status()
        except Exception as e:
            print("net status error:", e, flush=True)
            return
        if st != self.net_state:
            self.net_state = st
            self._bump()
        try:        # which network the cable is on: units are kept to it when they can be reached there
            out = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=5).stdout
            got = re.search(r"^\d+:\s+(?:eth|en)\S*\s+inet (\S+)", out, re.M)
            self.wire_net = ipaddress.ip_interface(got.group(1)).network if got else None
        except (OSError, ValueError, subprocess.SubprocessError):
            self.wire_net = None

    # ---- settings
    def _load(self):
        saved = {}
        try:
            saved = json.loads((self.data / "config.json").read_text())
        except (OSError, ValueError):
            pass
        if isinstance(saved, dict):         # scenes in Python are kept as files, each in a folder of its own
            lib = saved.get("scene_lib") if isinstance(saved.get("scene_lib"), dict) else {}
            saved["scene_lib"] = dict({k: v for k, v in lib.items() if not scenedata.is_code(v)}, **scenecode.read_store(self.data / "scenes"))
        return self._clean(saved)

    def _clean(self, saved, strict=False):
        """Settings from a file, checked one by one: what makes no sense is left out. With strict, a rig
        that makes no sense is refused instead of being replaced by the default one."""
        cfg = json.loads(json.dumps(DEFAULTS))
        try:
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])
                            or k in ("master", "strobe", "speed", "fog_level", "fade", "music_depth", "music_dyn", "music_kick", "knob_a", "knob_b") and isinstance(v, (int, float))})
        except (OSError, ValueError):
            pass
        try:  # a hand-edited or damaged file must never stop the controller from starting
            cfg["library"] = {k: v for k, v in cfg["library"].items() if profiles.lookup(k, cfg["library"])}
            sv = locals().get("saved")      # before there were units, there was one node
            old = sv.get("artnet") if isinstance(sv, dict) else None
            try:
                cfg["units"] = self._net_units(cfg["units"] or ([dict(old, kind="node")] if isinstance(old, dict) and old.get("ip") else []))
            except Err:
                cfg["units"] = []
            cfg["fixtures"], cfg["profiles"], cfg["fog"] = self._check_rig(cfg["fixtures"], cfg["profiles"], cfg["fog"], cfg["library"])
            cfg["fog_level"] = _unit(cfg["fog_level"], "fog_level")
            cfg["fog_every"] = self._fog_num(cfg["fog_every"], FOG_EVERY, True)
            cfg["fog_for"] = self._fog_num(cfg["fog_for"], FOG_FOR, False)
            cfg["colors"] = [_color(c) for c in cfg["colors"]]
            for k in ("master", "strobe", "speed", "music_depth", "music_dyn", "music_kick", "knob_a", "knob_b"):
                cfg[k] = _unit(cfg[k], k)
            cfg["fade"] = self._range(cfg["fade"], 0, FADE_MAX, "fade")
            cfg["dwell"] = self._dwell(cfg["dwell"])
            good = {}
            for sid, d in cfg["scene_lib"].items():
                try:
                    if scenedata.is_code(d):
                        good[self._scene_id(sid)] = {"files": scenecode.check_files(d["files"]), "meta": self._scene_meta(d.get("meta"))}
                    else:
                        good[sid] = scenedata.check(d)
                except (ValueError, Err):
                    pass
            cfg["scene_lib"] = dict(list(good.items())[:MAX_SCENES])
            if cfg["mode"] not in ("color", "scene"):
                raise Err("bad mode")
            if not scenedata.known(cfg["scene"], good):     # it went with whatever this file replaced
                cfg["scene"] = SC.SCENES[0].key
            cfg["levels"] = {k: _unit(v, "level") for k, v in cfg["levels"].items() if scenedata.known(k, good)}
            try:
                cfg["palettes"] = {k: self._palette(v) for k, v in cfg["palettes"].items() if scenedata.known(k, good) and v}
            except (Err, AttributeError):
                cfg["palettes"] = {}
            if not isinstance(cfg["midi_show"], str):
                cfg["midi_show"] = ""
            try:
                cfg["room"] = stage.check_room(cfg["room"])
            except ValueError:
                cfg["room"] = dict(stage.ROOM)
            cfg["aims"] = self._keep(cfg["aims"][:MAX_AIMS], self.check_aim)
            shows = []
            for d in cfg["shows"][:MAX_SHOWS]:
                try:
                    shows.append(self.check_show(d, good))
                except Err:
                    pass
            cfg["shows"] = shows
            if not any(x["id"] == cfg["show"] for x in shows):
                cfg["show"] = ""
            try:
                cfg["lights"] = self._check_lights(cfg["lights"], len(cfg["fixtures"]))
            except Err:
                cfg["lights"] = self._check_lights([], len(cfg["fixtures"]))
            cfg["zone_levels"] = {z: _unit(v, "level") for z, v in cfg["zone_levels"].items() if isinstance(z, str) and isinstance(v, (int, float))}
            cfg["pads"] = self._keep(cfg["pads"][:MAX_PADS], lambda d: self.check_pad(d, good, shows))
            cfg["board"] = self._keep(cfg["board"][:MAX_PAGES], lambda d: self.check_page(d, lenient=True))
            cfg["favs"], cfg["hidden"] = self._scene_keys(cfg["favs"], good), self._scene_keys(cfg["hidden"], good)
            cfg["zones"] = {z: k for z, k in cfg["zones"].items() if isinstance(z, str) and scenedata.known(k, good)}
            try:
                cfg["palette"] = self._palette(cfg["palette"])
                cfg["place"] = self._place(cfg["place"])
            except Err:
                cfg["palette"], cfg["place"] = [], []
            for key in ("schedule", "triggers"):
                kept = []
                for d in cfg[key][:MAX_PLAN]:
                    try:
                        kept.append(self.check_plan(d, key == "triggers", good, shows))
                    except Err:
                        pass
                cfg[key] = kept
            if not self._zone(cfg["tz"]):
                cfg["tz"] = ""
            ai = cfg["artnet_in"] if isinstance(cfg["artnet_in"], dict) else {}
            cfg["artnet_in"] = {"on": bool(ai.get("on")), "universe": ai.get("universe", 0) if isinstance(ai.get("universe", 0), int) else 0, "alone": "dark" if ai.get("alone") == "dark" else "carry"}
            try:
                cfg["midi_cc"] = self._knobs(cfg["midi_cc"])
            except Err:
                cfg["midi_cc"] = {}
        except (Err, ValueError, TypeError, AttributeError, KeyError) as e:
            if strict:
                raise Err("that backup could not be used: %s" % e)
            cfg = json.loads(json.dumps(DEFAULTS))
            cfg["lights"] = self._check_lights([], len(cfg["fixtures"]))
        cfg["name"] = str(cfg["name"]).strip()[:20] or "DMXPi-" + self.id
        if not re.match(r"^([A-Z]{2})?$", cfg["country"]):
            cfg["country"] = ""
        cfg["pin"] = None
        try:
            pin = saved.get("pin") if isinstance(saved, dict) else None
            if isinstance(pin, dict) and len(bytes.fromhex(pin["salt"])) == 16 and len(bytes.fromhex(pin["key"])) == 32:
                cfg["pin"] = {"salt": pin["salt"], "key": pin["key"], "iters": int(pin.get("iters", KDF_ITERS))}
        except (KeyError, TypeError, ValueError):
            pass
        key = saved.get("mcp") if isinstance(saved, dict) else None
        good_key = isinstance(key, dict) and isinstance(key.get("hash"), str) and re.match(r"^[0-9a-f]{64}$", key["hash"])
        cfg["mcp"] = {"on": bool(key.get("on")), "hash": key["hash"]} if good_key else {}
        self._fit_colors(cfg)
        return cfg

    @staticmethod
    def _keep(items, check):
        out = []
        for d in items:
            try:
                d = check(d)
            except (Err, ValueError):
                continue
            if not any(x["id"] == d["id"] for x in out):
                out.append(d)
        return out

    @staticmethod
    def _range(v, lo, hi, what):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise Err("%s must be between %s and %s" % (what, lo, hi))
        return float(v)

    @staticmethod
    def _dwell(v):
        if isinstance(v, bool) or not isinstance(v, int) or not (v == 0 or DWELL[0] <= v <= DWELL[1]):
            raise Err("a scene stays for %d to %d seconds" % DWELL)
        return v

    @staticmethod
    def _check_lights(v, n):
        """Per-light settings for n lights; missing ones get the defaults."""
        if not isinstance(v, list):
            raise Err("bad lights")
        out, used = [], set()
        for d in v[:n]:
            if not isinstance(d, dict):
                raise Err("bad lights")
            name, role = d.get("name", ""), d.get("scenes", "join")
            if not isinstance(name, str) or len(name.strip()) > 20 or not name.isprintable():
                raise Err("a light's name is up to 20 characters")
            if role not in ROLES:
                raise Err("in scenes, a light can: " + ", ".join(ROLES))
            zone, extra = d.get("zone", ""), d.get("extra") or {}
            if not isinstance(zone, str) or len(zone.strip()) > 16 or not zone.isprintable():
                raise Err("a group's name is up to 16 characters")
            if (not isinstance(extra, dict) or len(extra) > 64
                    or any(not re.match(r"^\d{1,2}$", str(k)) or isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255 for k, v in extra.items())):
                raise Err("extra channels are {channel: 0..255}")
            if d.get("move", "still") not in MOVES:
                raise Err("a light moves: " + ", ".join(MOVES))
            home, flip, lid = d.get("home") or [.5, .5], d.get("flip") or [], d.get("id")
            if not isinstance(home, list) or len(home) != 2:
                raise Err("home is [pan, tilt]")
            if not isinstance(flip, list) or any(f not in ("pan", "tilt") for f in flip):
                raise Err("flip is a list of pan and tilt")
            if not isinstance(lid, str) or not re.match(r"^l\d{1,4}$", lid) or lid in used:
                lid = ""
            used.add(lid)
            limit = d.get("limit") or []
            if not isinstance(limit, list) or limit and (len(limit) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 360 for x in limit)):
                raise Err("limit is [lean, turn]: degrees either side of the middle, or []")
            avoid = d.get("avoid") or []
            if not isinstance(avoid, list) or any(s not in stage.SIDES for s in avoid):
                raise Err("avoid is a list of sides: " + ", ".join(stage.SIDES))
            try:
                pos = stage.triple(d["pos"], "a position", -5, 105) if d.get("pos") else []
                rot = [round(a % 360, 1) for a in stage.triple(d["rot"], "an orientation", -720, 720)] if d.get("rot") else []
                tuned = tune.check(d.get("tune"))
            except ValueError as e:
                raise Err(str(e))
            out.append({"name": name.strip(), "level": _unit(d.get("level", 1.0), "level"), "scenes": role, "zone": zone.strip(),
                        "move": d.get("move", "still"), "swing": _unit(d.get("swing", .5), "swing"),
                        "pan": _unit(d.get("pan", .5), "pan"), "tilt": _unit(d.get("tilt", .5), "tilt"),
                        "extra": {str(int(k)): v for k, v in extra.items()},
                        "id": lid, "pos": pos, "rot": rot, "home": [_unit(x, "home") for x in home], "flip": sorted(set(flip)), "beam": Controller._beam(d.get("beam")),
                        "follow": bool(d.get("follow", True)), "amount": _unit(d.get("amount", .7), "amount"), "limit": [round(float(x), 1) for x in limit],
                        "avoid": [s for s in stage.SIDES if s in avoid], "tune": tuned})
        while len(out) < n:
            out.append(json.loads(json.dumps(dict(BLANK, extra={}))))
        free = 1
        for x in out:                   # every light has an id that stays with it when others are added or moved
            while not x["id"]:
                if "l%d" % free not in used:
                    x["id"] = "l%d" % free
                    used.add(x["id"])
                free += 1
        return out

    @staticmethod
    def _beam(v):
        """A light's own zoom, gobo and so on: which one for wheels, by number; the rest 0..1."""
        if v is None:
            return {}
        if not isinstance(v, dict) or any(k not in profiles.BEAM for k in v):
            raise Err("beam settings are " + ", ".join(profiles.BEAM))
        out = {}
        for k, x in v.items():
            if x is None:               # back to how it is when nothing sets it
                continue
            if k in profiles.SLOTTED:
                if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 255:
                    raise Err("%s is a slot number" % k)
                out[k] = int(x)
            else:
                out[k] = _unit(x, k)
        return out

    @staticmethod
    def check_aim(d):
        """A saved position: {"id", "name", "lights": {light id: {"pan", "tilt", "beam"}}}."""
        if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,23}$", d["id"]):
            raise Err("bad id")
        name, lights = d.get("name"), d.get("lights")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 20 or not name.isprintable():
            raise Err("a position needs a name of up to 20 characters")
        if not isinstance(lights, dict) or any(not re.match(r"^l\d{1,4}$", str(k)) or not isinstance(v, dict) for k, v in lights.items()):
            raise Err("a position is {light id: {pan, tilt, beam}}")
        return {"id": d["id"], "name": name.strip(), "lights": {k: {"pan": round(_unit(v.get("pan", .5), "pan"), 4), "tilt": round(_unit(v.get("tilt", .5), "tilt"), 4),
                                                                   "beam": Controller._beam(v.get("beam"))} for k, v in lights.items()}}

    @staticmethod
    def check_page(d, lenient=False):
        """A page of the user's own controls: {"id", "name", "items": [{"id", "type", "w": 1..4, "h": 1..4, ...}]}.
        type, and what else it takes:
          scene {scene}  show {show}  aim {aim}: a button for one      pad {pad}: one of the "pads" buttons
          play: what is playing, with next and shuffle                  text {name}: a heading
          color {sel}  level {sel}  xy {sel}  beam {sel, what}: for the lights in sel (see _pick)
          fader {what: one of KNOBS}    stage: the room in 3D           lights {sel}: a tile for each light"""
        if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,23}$", d["id"]):
            raise Err("bad id")
        name, items = d.get("name"), d.get("items")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 16 or not name.isprintable():
            raise Err("a page needs a name of up to 16 characters")
        if not isinstance(items, list) or len(items) > MAX_WIDGETS:
            raise Err("a page holds up to %d controls" % MAX_WIDGETS)
        out, seen = [], set()
        for x in items:
            try:
                if not isinstance(x, dict) or x.get("type") not in WIDGETS:
                    raise Err("a control is one of " + ", ".join(WIDGETS))
                w = {"id": x.get("id"), "type": x["type"]}
                if not isinstance(w["id"], str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,23}$", w["id"]) or w["id"] in seen:
                    raise Err("each control needs an id of its own")
                for k, most in (("w", 4), ("h", 4)):
                    v = x.get(k, 1)
                    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= most:
                        raise Err("%s is 1 to %d" % (k, most))
                    w[k] = v
                for k in ("name", "scene", "show", "aim", "pad", "sel", "what"):
                    if x.get(k) is not None:
                        if not isinstance(x[k], str) or len(x[k]) > 80 or not x[k].isprintable():
                            raise Err("bad " + k)
                        w[k] = x[k].strip()
                need = {"scene": "scene", "show": "show", "aim": "aim", "pad": "pad", "beam": "what", "fader": "what", "text": "name"}.get(w["type"])
                if need and not w.get(need):
                    raise Err("a %s control needs %s" % (w["type"], need))
                if w["type"] == "fader" and w["what"] not in KNOBS or w["type"] == "beam" and w["what"] not in profiles.BEAM:
                    raise Err("unknown " + w["what"])
            except Err:
                if lenient:
                    continue
                raise
            seen.add(w["id"])
            out.append(w)
        return {"id": d["id"], "name": name.strip(), "items": out}

    def _pick(self, sel):
        """The lights a client means, as positions in the list: a list of positions or light ids, or
        "all", "heads", "zone:<group>", "type:<fixture type id>" or "light:<light id>"."""
        lights, n = self.cfg["lights"], len(self.cfg["fixtures"])
        ids = {x["id"]: i for i, x in enumerate(lights)}
        if isinstance(sel, list):
            out = [ids.get(x, -1) if isinstance(x, str) else x for x in sel]
            if any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n for i in out):
                raise Err("bad fixture")
            return list(dict.fromkeys(out))
        if not isinstance(sel, str):
            raise Err("which lights?")
        kind, _, what = sel.partition(":")
        if sel in ("", "all"):
            return list(range(n))
        if sel == "heads":
            return [i for i, (_, p) in enumerate(profiles.rig(self.cfg)[0]) if "pan" in p.where or "tilt" in p.where]
        if kind == "zone":
            return [i for i, x in enumerate(lights) if x["zone"] == what]
        if kind == "type":
            return [i for i, x in enumerate(self.cfg["profiles"]) if x == what]
        if kind == "light" and what in ids:
            return [ids[what]]
        raise Err("which lights?")

    @staticmethod
    def _scene_id(sid):
        if not isinstance(sid, str) or not (sid.startswith(scenedata.OVER) and sid[1:] in SC.SCENE_BY_KEY or re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", sid)):
            raise Err("bad scene id")
        return sid

    @staticmethod
    def _scene_meta(d):
        """What is known of a scene in Python from when it was last tried out, checked again: it can come from a file."""
        if not isinstance(d, dict) or not isinstance(d.get("name"), str) or not 1 <= len(d["name"]) <= 30 or d.get("group") not in dict(SC.GROUPS):
            raise Err("bad scene")
        out = {"name": d["name"], "group": d["group"], "desc": str(d.get("desc", ""))[:120], "shuffle": bool(d.get("shuffle", True))}
        out.update({k: True for k in ("midi", "beat", "mic", "moves", "data") if d.get(k)})
        if isinstance(d.get("knobs"), dict):
            out["knobs"] = {k: str(v)[:14] for k, v in d["knobs"].items() if k in ("a", "b")}
        if d.get("heads") is not None:
            try:
                out["heads"] = parts.check(d["heads"]) if d["heads"] else False
            except ValueError as e:
                raise Err(str(e))
        fog = d.get("fog")
        if isinstance(fog, list) and len(fog) == 2 and all(isinstance(x, (int, float)) for x in fog) and 20 <= fog[0] <= 3600 and 1 <= fog[1] <= 20:
            out["fog"] = fog
        if isinstance(d.get("look"), str) and re.match(r"^[0-9a-f]{0,400}$", d["look"]):
            out["look"] = d["look"]
        return out

    @staticmethod
    def _scene_keys(v, lib):
        if not isinstance(v, list):
            raise Err("a list of scenes")
        return [k for i, k in enumerate(v) if scenedata.known(k, lib) and k not in v[:i]][:64]

    @staticmethod
    def _palette(v):
        if not isinstance(v, list) or len(v) > MAX_PALETTE:
            raise Err("a palette is up to %d colours" % MAX_PALETTE)
        try:
            return [list(scenedata.colour(c)) for c in v]
        except ValueError as e:
            raise Err(str(e))

    @staticmethod
    def _place(v):
        if v in ([], None):
            return []
        if (not isinstance(v, list) or len(v) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in v)
                or not -66 <= v[0] <= 66 or not -180 <= v[1] <= 180):
            raise Err("a place is [latitude, longitude], within 66 degrees of the equator")
        return [round(float(v[0]), 3), round(float(v[1]), 3)]

    @staticmethod
    def _zone(name):
        """The time zone of that name, or None."""
        try:
            import zoneinfo
            return zoneinfo.ZoneInfo(name) if isinstance(name, str) and name else None
        except Exception:
            return None

    @staticmethod
    def check_plan(d, trigger, scene_lib, shows):
        """A schedule entry: {"id", "on": enabled, "days": [0 = Monday .. 6], "at": "HH:MM", or
        "sun": "sunrise" | "sunset" with "offset" minutes, "do": ..., and what "do" needs}.
        A trigger: {"id", "on", "name", "pin": BCM number, "when": "low" (a button to ground) |
        "high" (a sensor), "quiet": seconds before it may fire again, "do": ...}.
        do: on | off | toggle | scene ("scene") | show ("show") | cue ("scene", "secs", "fog") | fog ("secs")."""
        if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,23}$", d["id"]):
            raise Err("bad id")
        do = d.get("do")
        if do not in DOES:
            raise Err("do is one of " + ", ".join(DOES))
        out = {"id": d["id"], "on": d.get("on", True) is not False, "do": do}
        if do in ("scene", "cue"):
            if not scenedata.known(d.get("scene"), scene_lib):
                raise Err("unknown scene")
            out["scene"] = d["scene"]
        if do == "show":
            if not any(x["id"] == d.get("show") for x in shows):
                raise Err("unknown show")
            out["show"] = d["show"]
        if do in ("cue", "fog"):
            out["secs"] = Controller._range(d.get("secs", 4), 1, 60 if do == "cue" else FOG_FOR[1], "seconds")
        if do == "cue":
            out["fog"] = bool(d.get("fog"))
        if trigger:
            name = d.get("name", "")
            if not isinstance(name, str) or len(name.strip()) > 20 or not name.isprintable():
                raise Err("a name is up to 20 characters")
            out.update(name=name.strip(), quiet=Controller._range(d.get("quiet", 5), 0, 3600, "quiet"))
            if d.get("note") is not None:       # a MIDI note instead of a pin
                if isinstance(d["note"], bool) or d["note"] not in range(128):
                    raise Err("a MIDI note is 0 to 127")
                out["note"] = d["note"]
            else:
                if d.get("pin") not in gpio.PINS or isinstance(d.get("pin"), bool):
                    raise Err("pin is one of " + ", ".join(map(str, gpio.PINS)))
                if d.get("when", "low") not in ("low", "high"):
                    raise Err("when is low or high")
                out.update(pin=d["pin"], when=d.get("when", "low"))
        else:
            days = d.get("days", list(range(7)))
            if not isinstance(days, list) or not days or any(isinstance(x, bool) or x not in range(7) for x in days):
                raise Err("days are 0 (Monday) to 6")
            out["days"] = sorted(set(days))
            if d.get("sun"):
                if d["sun"] not in ("sunrise", "sunset"):
                    raise Err("sun is sunrise or sunset")
                out.update(sun=d["sun"], offset=int(Controller._range(d.get("offset", 0), -180, 180, "offset")))
            else:
                if not isinstance(d.get("at"), str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", d["at"]):
                    raise Err("at is a time like 18:30")
                out["at"] = d["at"]
        return out

    @staticmethod
    def check_pad(d, scene_lib, shows):
        """A button of the user's own on the Live screen: {"id", "name", "do": ..., and what "do" needs}, as for a trigger."""
        if not isinstance(d, dict):
            raise Err("a button is an object")
        name = d.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 14 or not name.isprintable():
            raise Err("a button needs a name of up to 14 characters")
        out = Controller.check_plan(dict(d, at="00:00", days=[0]), False, scene_lib, shows)
        for k in ("at", "days", "on"):
            out.pop(k, None)
        out["name"] = name.strip()
        return out

    def op_pad_run(self, m):
        """Press one of the user's own Live buttons."""
        pad = next((x for x in self.cfg["pads"] if x["id"] == m.get("id")), None)
        if not pad:
            raise Err("unknown button")
        if "scene" in pad and not scenedata.known(pad["scene"], self.cfg["scene_lib"]):
            raise Err("that button's scene is no longer here")
        if "show" in pad and not any(x["id"] == pad["show"] for x in self.cfg["shows"]):
            raise Err("that button's show is no longer here")
        if pad["do"] == "fog" and not self.cfg["fog"]:
            raise Err("no fog machine is set up")
        self.run(pad)

    @staticmethod
    def check_show(d, scene_lib):
        """A show: {"id", "name", "order": loop | shuffle | once, "fade": seconds between steps,
        "steps": [{"scene": key, "secs": how long, "level": brightness or null for the scene's own,
        "speed": energy or null for the Energy slider, "fog": puff as it starts}]}"""
        if not isinstance(d, dict):
            raise Err("a show is an object")
        sid, name, steps = d.get("id"), d.get("name"), d.get("steps")
        if not isinstance(sid, str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,23}$", sid):
            raise Err("bad show id")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30 or not name.isprintable():
            raise Err("a show needs a name of up to 30 characters")
        if d.get("order", "loop") not in ("loop", "shuffle", "once"):
            raise Err("order is loop, shuffle or once")
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
            raise Err("a show has 1 to %d steps" % MAX_STEPS)
        out = {"id": sid, "name": name.strip(), "order": d.get("order", "loop"),
               "fade": Controller._range(d.get("fade", 1.2), 0, FADE_MAX, "fade"), "steps": []}
        for i, st in enumerate(steps):
            where = "step %d: " % (i + 1)
            if not isinstance(st, dict) or not scenedata.known(st.get("scene"), scene_lib):
                raise Err(where + "unknown scene")
            try:
                out["steps"].append({
                    "scene": st["scene"], "secs": round(Controller._range(st.get("secs", 60), STEP_SECS[0], STEP_SECS[1], "seconds"), 1),
                    "level": None if st.get("level") is None else _unit(st["level"], "level"),
                    "speed": None if st.get("speed") is None else _unit(st["speed"], "energy"),
                    "fog": bool(st.get("fog")), "mood": st.get("mood", "any")})
                if st.get("palette"):
                    out["steps"][-1]["palette"] = Controller._palette(st["palette"])
                if st.get("move"):                  # how the moving heads move during this step
                    if st["move"] not in MOVES:
                        raise ValueError("lights move: " + ", ".join(MOVES))
                    out["steps"][-1]["move"] = st["move"]
                if st.get("aim"):                   # the saved position the heads go to
                    if not isinstance(st["aim"], str) or len(st["aim"]) > 24:
                        raise Err("bad position")
                    out["steps"][-1]["aim"] = st["aim"]
                if st.get("mood", "any") not in ("any", "calm", "lively"):
                    raise Err("mood is any, calm or lively")
            except Err as e:
                raise Err(where + str(e))
        return out

    @staticmethod
    def _fit_colors(cfg):
        n = len(cfg["fixtures"])
        cols = cfg["colors"][:n]
        while len(cols) < n:
            cols.append(list(cols[-1]) if cols else list(SC.WARM))
        cfg["colors"] = cols

    @staticmethod
    def _fog_num(v, limits, zero_ok):
        if isinstance(v, bool) or not isinstance(v, int) or not (limits[0] <= v <= limits[1] or zero_ok and v == 0):
            raise Err("fog timing must be %d to %d seconds" % limits)
        return v

    @staticmethod
    def _check_rig(addrs, ids, fog, library, universes=8):
        """Validated (light addresses, light definition ids, fog machines). All or nothing."""
        if not isinstance(addrs, list) or not 1 <= len(addrs) <= MAX_FIXTURES:
            raise Err("between 1 and %d lights" % MAX_FIXTURES)
        if not isinstance(ids, list) or not isinstance(fog, list) or len(fog) > MAX_FOG:
            raise Err("up to %d fog machines" % MAX_FOG)
        ids = list(ids[:len(addrs)])
        while len(ids) < len(addrs):   # a light added without a type is the same as the one before it
            ids.append(ids[-1] if ids else profiles.DEFAULT_LIGHT)
        spans, fog_out = [], []
        for label, kind, addr, pid in ([("Light %d" % (i + 1), "light", a, p) for i, (a, p) in enumerate(zip(addrs, ids))]
                                       + [("Fog machine %d" % (i + 1), "fog", f.get("addr") if isinstance(f, dict) else None,
                                           f.get("profile", profiles.DEFAULT_FOG) if isinstance(f, dict) else None) for i, f in enumerate(fog)]):
            prof = profiles.lookup(pid, library) if isinstance(pid, str) else None
            if not prof or prof.kind != kind:
                raise Err("%s: unknown fixture type" % label)
            # 1..512 is the adapter's universe, 513..1024 the network node's; a fixture stays within one
            if isinstance(addr, bool) or not isinstance(addr, int) or not 1 <= addr <= 512 * universes or (addr - 1) % 512 + prof.n > 512:
                raise Err("%s: the address must be between 1 and %d" % (label, 512 - prof.n + 1))
            spans.append((addr, addr + prof.n - 1, label))
            if kind == "fog":
                fog_out.append({"addr": addr, "profile": pid})
                src = fog[int(label.split()[-1]) - 1]
                for k, lo, hi in (("pos", -5, 105), ("rot", -720, 720)):
                    if src.get(k):
                        try:
                            fog_out[-1][k] = stage.triple(src[k], "a position", lo, hi)
                        except ValueError as e:
                            raise Err(str(e))
        spans.sort()
        for (a0, a1, la), (b0, b1, lb) in zip(spans, spans[1:]):
            if b0 <= a1:
                raise Err("%s (channels %d-%d) overlaps %s (channels %d-%d)" % (la, a0, a1, lb, b0, b1))
        return list(addrs), ids, fog_out

    def _bump(self, save=False):
        with self.cond:
            self.rev += 1
            self.cond.notify_all()
            if save:
                if self._save_timer:
                    self._save_timer.cancel()
                self._save_timer = threading.Timer(1.5, self._save_now)
                self._save_timer.daemon = True
                self._save_timer.start()
        for fn in list(self.listeners):
            try:
                fn()
            except Exception as e:
                print("listener error:", e, flush=True)

    def _save_now(self):
        with self.lock:
            if self._save_timer:
                self._save_timer.cancel()
                self._save_timer = None
            text = json.dumps(dict(self.cfg, scene_lib={k: v for k, v in self.cfg["scene_lib"].items() if not scenedata.is_code(v)}), indent=1)
        tmp = self.data / "config.json.tmp"
        try:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:      # nobody's scenes get to read this
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.data / "config.json")
        except OSError as e:
            print("could not save settings:", e, flush=True)

    def subscribe(self, fn):
        self.listeners.append(fn)

    def state(self):
        with self.lock:
            c = self.cfg
            return {
                "rev": self.rev, "name": c["name"], "version": __version__,
                "on": c["on"], "master": round(c["master"], 3), "mode": c["mode"],
                "colors": [[round(x, 3) for x in col] for col in c["colors"]],
                "strobe": round(c["strobe"], 3), "scene": c["scene"], "speed": round(c["speed"], 3),
                "shuffle": c["shuffle"], "fixtures": list(c["fixtures"]),
                "profiles": list(c["profiles"]), "fog": [dict(f) for f in c["fog"]],
                "fog_level": round(c["fog_level"], 3), "fog_every": c["fog_every"], "fog_for": c["fog_for"],
                "fog_cues": c["fog_cues"], "pads": [dict(x) for x in c["pads"]], "beat_mult": c["beat_mult"], "knob_a": round(c["knob_a"], 3), "knob_b": round(c["knob_b"], 3),
                "music": c["music"], "mic": "ok" if self._lent() else self.audio.status, "mic_name": self.audio.device, "mic_from": self._lent(),
                "dmx": self.dmx.status(), "net": self.net_state,
                "pin": c["pin"] is not None, "country": c["country"],
                "lights": [dict(x) for x in c["lights"]],
                "scene_level": round(c["levels"].get(c["scene"], 1.0), 3),
                "show": c["show"], "show_step": self.engine.step_index, "shows_rev": self.shows_rev,
                "dwell": c["dwell"], "fade": round(c["fade"], 2), "music_depth": round(c["music_depth"], 3), "music_dyn": round(c["music_dyn"], 3), "music_kick": round(c["music_kick"], 3),
                "zones": dict(c["zones"]), "palette": [list(x) for x in c["palette"]], "favs": list(c["favs"]), "hidden": list(c["hidden"]),
                "shuffle_favs": c["shuffle_favs"], "movers": c["movers"], "blackout": self.engine.blackout, "tz": c["tz"], "place": list(c["place"]),
                "mic_gain": self.audio.gain, "tapping": self.audio.tap_until > time.monotonic(),
                "palettes": dict(c["palettes"]), "midi_show": c["midi_show"], "units": [dict(u, status=self.artnet.status(k)) for k, u in enumerate(c["units"])], "artnet_in": dict(c["artnet_in"]), "taken": getattr(self.engine, "taken", ""), "no_uv": c["no_uv"], "no_strobe": c["no_strobe"], "midi_cc": dict(c["midi_cc"]), "midi": self.midi.status, "midi_name": self.midi.device, "mics": list(self.audio.inputs),
                "room": dict(c["room"]), "aims": json.loads(json.dumps(c["aims"])), "zone_levels": dict(c["zone_levels"]), "board": json.loads(json.dumps(c["board"])),
                "scene_err": self.engine.scene_err, "mcp": bool(c["mcp"].get("on")), "testing": len(self.engine.tests),
            }

    def wait_state(self, rev, timeout):
        """Long-poll: returns the state once it differs from `rev`, or after the timeout."""
        with self.cond:
            self.cond.wait_for(lambda: self.rev != rev, timeout)
            return self.state()

    # ---- commands
    def handle(self, msg, sess=None):
        """sess is the client's Session; None means a trusted, in-process caller."""
        mid = msg.get("id") if isinstance(msg, dict) else None
        try:
            op = msg.get("op") if isinstance(msg, dict) else None
            fn = getattr(self, "op_" + op.replace(".", "_"), None) if isinstance(op, str) else None
            if not fn:
                raise Err("unknown command")
            if self.cfg["pin"] and sess is not None and not sess.authed and op not in OPEN_OPS:
                out = {"ok": False, "err": "locked", "locked": True}
                if mid is not None:
                    out["id"] = mid
                return out
            out = (fn(msg, sess) if op in SESSION_OPS else fn(msg)) or {}
            out["ok"] = True
        except (Err, UpdateError, netcfg.NetError) as e:
            out = {"ok": False, "err": str(e)}
        except Exception as e:
            print("command error:", repr(e), flush=True)
            out = {"ok": False, "err": "internal error: %s" % e}
        if mid is not None:
            out["id"] = mid
        return out

    # ---- PIN lock
    def _check_pin_reset(self):
        """Forgotten PIN: an empty file named dmxpi-reset-pin on the SD card's boot partition clears it."""
        for path in RESET_FILES:
            if os.path.exists(path):
                print("PIN reset requested by", path, flush=True)
                self.cfg["pin"] = None
                self._save_now()
                try:
                    os.remove(path)
                except OSError as e:
                    print("could not remove %s: %s" % (path, e), flush=True)

    def token_ok(self, token):
        return isinstance(token, str) and any(hmac.compare_digest(token, t) for t in list(self.tokens))

    def session_for(self, token):
        """Session for a stateless (HTTP) request carrying a token."""
        return Session(authed=self.cfg["pin"] is None or self.token_ok(token))

    def _challenge(self):
        now = time.monotonic()
        for n in [n for n, exp in self.nonces.items() if exp < now]:
            del self.nonces[n]
        while len(self.nonces) >= 64:
            self.nonces.popitem(last=False)
        nonce = secrets.token_hex(16)
        self.nonces[nonce] = now + 120
        return nonce

    def _grant(self, sess):
        token = secrets.token_hex(16)
        self.tokens.append(token)
        if sess is not None:
            sess.authed = True
        return token

    def op_auth(self, m, sess=None):
        """Prove knowledge of the PIN: proof = HMAC-SHA256(key, nonce), key = PBKDF2(PIN, salt)."""
        pin = self.cfg["pin"]
        if not pin:
            return {"token": ""}
        now = time.monotonic()
        if now < self.auth_locked_until:
            raise Err("too many wrong PINs; wait %d seconds" % (self.auth_locked_until - now + 1))
        nonce, proof = m.get("nonce"), m.get("proof")
        if not isinstance(nonce, str) or not isinstance(proof, str) or self.nonces.pop(nonce, 0) < now:
            raise Err("expired; try again")
        want = hmac.new(bytes.fromhex(pin["key"]), bytes.fromhex(nonce), "sha256").hexdigest()
        if not hmac.compare_digest(want, proof.lower()):
            self.auth_fails += 1
            if self.auth_fails >= 5:
                self.auth_locked_until = now + min(300, 15 * 2 ** (self.auth_fails - 5))
            raise Err("wrong PIN")
        self.auth_fails = 0
        return {"token": self._grant(sess)}

    def op_pin_set(self, m, sess=None):
        """Set or change the PIN. The client sends the derived key, never the PIN itself."""
        try:
            salt, key = bytes.fromhex(m.get("salt", "")), bytes.fromhex(m.get("key", ""))
        except (TypeError, ValueError):
            raise Err("bad PIN data")
        if len(salt) != 16 or len(key) != 32:
            raise Err("bad PIN data")
        with self.lock:
            self.cfg["pin"] = {"salt": salt.hex(), "key": key.hex(), "iters": KDF_ITERS}
            self.tokens.clear()   # everyone else has to enter the new PIN
        self.on_pin_change()
        token = self._grant(sess)
        self._bump(save=True)
        return {"token": token}

    def op_pin_clear(self, m):
        with self.lock:
            self.cfg["pin"] = None
            self.tokens.clear()
        self._bump(save=True)

    def on_pin_change(self):
        """Hook for transports that keep sessions (Bluetooth): others must authenticate again."""

    def op_hello(self, m, sess=None):
        pin = self.cfg["pin"]
        if pin and sess is not None and not sess.authed:
            return {"name": self.cfg["name"], "id": self.id, "controller": self.id, "version": __version__, "proto": PROTO,
                    "locked": True, "salt": pin["salt"], "iters": pin["iters"], "nonce": self._challenge()}
        return {
            "name": self.cfg["name"], "id": self.id, "controller": self.id, "version": __version__, "proto": PROTO,
            "locked": False, "iters": KDF_ITERS,
            "max_fixtures": MAX_FIXTURES, "max_fog": MAX_FOG, "format": profiles.FORMAT,
            "types": self._types(), "roles": {"light": list(profiles.LIGHT_ROLES), "fog": list(profiles.FOG_ROLES), "slots": list(profiles.SLOTTED), "beam": list(profiles.BEAM)}, "bodies": list(profiles.BODIES),
            "ssh": SSH_USER if os.path.exists("/home/%s/.ssh/authorized_keys" % SSH_USER) else None,
            "groups": [{"key": k, "name": n} for k, n in SC.GROUPS],
            "scenes": scenedata.listing(self.cfg["scene_lib"]), "scene_format": scenedata.FORMAT, "moves": list(MOVES),
            "features": FEATURES, "scene_spec": scenedata.spec(), "max_shows": MAX_SHOWS, "max_steps": MAX_STEPS,
            "shows": json.loads(json.dumps(self.cfg["shows"])), "schedule": json.loads(json.dumps(self.cfg["schedule"])),
            "triggers": json.loads(json.dumps(self.cfg["triggers"])), "pins": gpio.PINS if self.pins.available() else [], "max_plan": MAX_PLAN,
            "state": self.state(),
        }

    def _types(self):
        return profiles.catalogue(self.cfg["library"], set(self.cfg["profiles"]) | {f["profile"] for f in self.cfg["fog"]})

    def op_types(self, m):
        """The fixture types again: those in use come with what they can do, so this is asked for when the rig changes."""
        return {"types": self._types()}

    def op_get(self, m):
        return {"state": self.state()}

    def op_set(self, m):
        with self.lock:
            c = self.cfg
            new = {}
            if "on" in m:
                if not isinstance(m["on"], bool):
                    raise Err("bad on")
                new["on"] = m["on"]
                if not m["on"]:
                    self.engine.tuning = None
            if "beat_mult" in m:
                if isinstance(m["beat_mult"], bool) or m["beat_mult"] not in (.5, 1, 2):
                    raise Err("beat_mult is 0.5, 1 or 2")
                new["beat_mult"] = float(m["beat_mult"])
            if "pads" in m:
                pads = m["pads"]
                if not isinstance(pads, list) or len(pads) > MAX_PADS:
                    raise Err("up to %d buttons" % MAX_PADS)
                new["pads"] = [self.check_pad(d, self.cfg["scene_lib"], self.cfg["shows"]) for d in pads]
                if len({d["id"] for d in new["pads"]}) != len(new["pads"]):
                    raise Err("two buttons share an id")
            for k in ("master", "strobe", "speed", "fog_level", "music_depth", "music_dyn", "music_kick", "knob_a", "knob_b"):
                if k in m:
                    new[k] = _unit(m[k], k)
            if "fade" in m:
                new["fade"] = self._range(m["fade"], 0, FADE_MAX, "fade")
            if "dwell" in m:
                new["dwell"] = self._dwell(m["dwell"])
            if "fog_every" in m:
                new["fog_every"] = self._fog_num(m["fog_every"], FOG_EVERY, True)
            if "fog_for" in m:
                new["fog_for"] = self._fog_num(m["fog_for"], FOG_FOR, False)
            if "room" in m:
                try:
                    new["room"] = stage.check_room(m["room"])
                except ValueError as e:
                    raise Err(str(e))
            if "board" in m:
                if not isinstance(m["board"], list) or len(m["board"]) > MAX_PAGES:
                    raise Err("up to %d pages" % MAX_PAGES)
                new["board"] = [self.check_page(d) for d in m["board"]]
                if len({d["id"] for d in new["board"]}) != len(new["board"]):
                    raise Err("two pages share an id")
            if "zone_level" in m:       # {"zone": group, "level": 0..1}
                z = m["zone_level"]
                if not isinstance(z, dict) or not isinstance(z.get("zone"), str) or not z["zone"] or len(z["zone"]) > 16:
                    raise Err("zone_level is {zone, level}")
                used = {x["zone"] for x in c["lights"]}
                new["zone_levels"] = {k: v for k, v in dict(c["zone_levels"], **{z["zone"]: _unit(z.get("level"), "level")}).items() if v < .999 and k in used}
            for k in ("favs", "hidden"):
                if k in m:
                    new[k] = self._scene_keys(m[k], c["scene_lib"])
            if "palette" in m:
                new["palette"] = self._palette(m["palette"])
            if "scene_palette" in m:
                sp = m["scene_palette"]
                if not isinstance(sp, dict) or not scenedata.known(sp.get("scene"), self.cfg["scene_lib"]):
                    raise Err("unknown scene")
                pals = {k: v for k, v in self.cfg["palettes"].items() if k != sp["scene"]}
                if sp.get("palette"):
                    pals[sp["scene"]] = self._palette(sp["palette"])
                if len(pals) > 64:
                    raise Err("too many scenes have their own colours")
                new["palettes"] = pals
            if "midi_show" in m:
                if m["midi_show"] != "" and not any(x["id"] == m["midi_show"] for x in self.cfg["shows"]):
                    raise Err("unknown show")
                new["midi_show"] = m["midi_show"]
            if "place" in m:
                new["place"] = self._place(m["place"])
            if "tz" in m:
                if m["tz"] != "" and not self._zone(m["tz"]):
                    raise Err("unknown time zone")
                new["tz"] = m["tz"]
            if "zone_scene" in m:       # {"zone": group, "scene": key, or "" to rejoin the main scene}
                z = m["zone_scene"]
                if not isinstance(z, dict) or not isinstance(z.get("zone"), str) or not z["zone"] or not (z.get("scene") == "" or scenedata.known(z.get("scene"), c["scene_lib"])):
                    raise Err("zone_scene is {zone, scene}")
                zones = dict(c["zones"])
                zones.pop(z["zone"], None)
                if z["scene"]:
                    zones[z["zone"]] = z["scene"]
                new["zones"] = zones
            if "artnet_in" in m:
                v = m["artnet_in"]
                if not isinstance(v, dict) or isinstance(v.get("universe", 0), bool) or not isinstance(v.get("universe", 0), int) or not 0 <= v.get("universe", 0) <= 32766:
                    raise Err("the Art-Net universe is 0 to 32766")
                if v.get("alone", c["artnet_in"].get("alone", "carry")) not in ("carry", "dark"):
                    raise Err("alone is carry or dark")
                new["artnet_in"] = {"on": bool(v.get("on")), "universe": v.get("universe", 0), "alone": v.get("alone", c["artnet_in"].get("alone", "carry"))}
                self.artnet.listen, self.artnet.base = new["artnet_in"]["on"], new["artnet_in"]["universe"]
            if "units" in m:
                old, units = c["units"], self._net_units(m["units"], c["units"])
                where = {u["id"]: k for k, u in enumerate(units)}
                def move(addr):             # a light stays with its unit, wherever that now is in the list
                    k = (addr - 1) // 512
                    if k == 0:
                        return addr
                    if k > len(old) or old[k - 1]["id"] not in where:
                        if k > len(old):
                            raise Err("a light is set to a unit that is not there; set its address again first")
                        raise Err("move the lights off %s before removing it" % (old[k - 1]["label"] or old[k - 1]["name"] or old[k - 1]["ip"]))
                    return (where[old[k - 1]["id"]] + 1) * 512 + (addr - 1) % 512 + 1
                new["fixtures"] = [move(a) for a in c["fixtures"]]
                new["fog"] = [dict(f, addr=move(f["addr"])) for f in c["fog"]]
                new["units"] = units
                self.artnet.set_targets(units)
            if "midi_cc" in m:
                new["midi_cc"] = self._knobs(m["midi_cc"])
            if "mic_pick" in m:
                if not isinstance(m["mic_pick"], str) or len(m["mic_pick"]) > 80:
                    raise Err("bad input")
                new["mic_pick"] = m["mic_pick"]
                self.audio.choose(m["mic_pick"])
            if "mic_gain" in m:
                if isinstance(m["mic_gain"], bool) or not isinstance(m["mic_gain"], int) or not 0 <= m["mic_gain"] <= 100:
                    raise Err("gain is 0 to 100")
                try:
                    self.audio.set_gain(m["mic_gain"])
                except ValueError as e:
                    raise Err(str(e))
            for k in ("shuffle", "music", "fog_cues", "shuffle_favs", "movers", "no_uv", "no_strobe"):
                if k in m:
                    if not isinstance(m[k], bool):
                        raise Err("bad " + k)
                    new[k] = m[k]
            if "scene" in m:
                if not scenedata.known(m["scene"], c["scene_lib"]):
                    raise Err("unknown scene")
                new["scene"], new["mode"] = m["scene"], "scene"
            n = len(c["fixtures"])
            if "color" in m:
                col = _color(m["color"])
                targets = self._pick(m["sel"]) if "sel" in m else m.get("targets")
                if targets is None:
                    targets = list(range(n))
                if not isinstance(targets, list) or any(isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < n
                                                        for i in targets):
                    raise Err("bad targets")
                cols = [list(x) for x in c["colors"]]
                for i in targets:
                    cols[i] = list(col)
                new["colors"], new["mode"] = cols, "color"
            if "colors" in m:
                if not isinstance(m["colors"], list) or len(m["colors"]) != n:
                    raise Err("colors needs one entry per fixture")
                new["colors"], new["mode"] = [_color(x) for x in m["colors"]], "color"
            if "strobe" in new and "mode" not in new:
                new["mode"] = "color"
            if "mode" in m:
                if m["mode"] not in ("color", "scene"):
                    raise Err("bad mode")
                new["mode"] = m["mode"]
            if "scene_level" in m:      # the brightness of the scene that is (or is about to be) playing
                levels = dict(c["levels"])
                levels[new.get("scene", c["scene"])] = _unit(m["scene_level"], "scene_level")
                new["levels"] = {k: v for k, v in levels.items() if v < .999}
            if ("mode" in new or "scene" in new) and c["show"]:
                new["show"] = ""        # picking a look by hand ends the show
            c.update(new)  # all-or-nothing: nothing above mutated cfg
        if new or "mic_gain" in m:
            self._bump(save=True)
        return {"rev": self.rev}

    # ---- live: for running things by hand
    def op_live(self, m):
        """{"blackout": bool} darkens everything until released; {"flash": seconds, 0 to stop} turns
        everything white; {"tap": true} is one tap of the tempo, {"tap": false} gives the beat back
        to the microphone."""
        if "blackout" in m:
            if not isinstance(m["blackout"], bool):
                raise Err("bad blackout")
            self.engine.blackout = m["blackout"]
        if "flash" in m:
            self.engine.flash_for(self._range(m["flash"], 0, 10, "flash"))
        if "tap" in m:
            self.audio.tap(time.monotonic()) if m["tap"] else self.audio.tap_stop()
        self._bump()

    def op_cue(self, m):
        """Play a scene over everything for a few seconds, then carry on with what was playing."""
        if not scenedata.known(m.get("scene"), self.cfg["scene_lib"]):
            raise Err("unknown scene")
        self.engine.hit(m["scene"], self._range(m.get("secs", 3), .2, 60, "seconds"), bool(m.get("fog")))

    def op_light_set(self, m):
        """Change some lights at once, leaving everything else about them: "index" for one, or "sel" for
        several (see _pick), and any of name, level, scenes, zone, pan, tilt, move, swing, extra
        {channel: value}, pos [x, y, z], rot [turn, lean, spin], home, flip, beam {zoom, gobo, ...}.
        "at": [x, y, z] aims heads at a spot in the room, "to": "home" sends them home, "fan": {"pan": .2}
        spreads them evenly either side, "by": {"pan": .01} moves each from where it is, and "over":
        seconds makes them take their time."""
        with self.lock:
            lights = [dict(x) for x in self._check_lights(self.cfg["lights"], len(self.cfg["fixtures"]))]
            which = self._pick(m["sel"]) if "sel" in m else self._pick([m.get("index")])
            keys = ("name", "level", "scenes", "zone", "pan", "tilt", "move", "swing", "pos", "rot", "home", "flip", "follow", "amount", "limit", "avoid")
            rig = profiles.rig(self.cfg)[0]
            for part in ("fan", "by"):
                v = m.get(part, {})
                if not isinstance(v, dict) or any(k not in ("pan", "tilt") + profiles.SMOOTH or isinstance(x, bool) or not isinstance(x, (int, float)) for k, x in v.items()):
                    raise Err("%s is {pan, tilt, zoom, ...: how far}" % part)
            for k, i in enumerate(which):
                x = lights[i]
                x.update({key: m[key] for key in keys if key in m})
                if "extra" in m:
                    if not isinstance(m["extra"], dict):
                        raise Err("extra channels are {channel: 0..255}")
                    x["extra"] = {ch: v for ch, v in dict(x["extra"], **m["extra"]).items() if v is not None}
                if "beam" in m:
                    if not isinstance(m["beam"], dict):
                        raise Err("beam is {zoom: 0..1, gobo: number, ...}")
                    x["beam"] = dict(x["beam"], **m["beam"])
                if m.get("to") == "home":
                    x["pan"], x["tilt"] = x["home"]
                if "at" in m:
                    try:
                        spot = stage.triple(m["at"], "a spot", -50, 150)
                    except ValueError as e:
                        raise Err(str(e))
                    prof = rig[i][1]
                    pos, rot = stage.place(i, len(lights), self.cfg["room"], x, prof)
                    if "pan" in prof.where or "tilt" in prof.where:
                        x["pan"], x["tilt"] = stage.aim(pos, rot, spot, prof.move, x["flip"], (x["pan"], x["tilt"]))
                side = 2 * k / (len(which) - 1) - 1 if len(which) > 1 else 0
                for part, by in ((m.get("by", {}), 1), (m.get("fan", {}), side)):
                    for key, v in part.items():
                        if key in ("pan", "tilt"):
                            x[key] = _unit(x[key], key) + by * v
                        else:
                            x["beam"] = dict(x["beam"], **{key: x["beam"].get(key, .5) + by * v})
            if "over" in m:
                self.engine.move_over(self._range(m["over"], 0, 60, "over"))
            self.cfg["lights"] = self._check_lights(lights, len(lights))
            gone = {x["zone"] for x in self.cfg["lights"]}
            self.cfg["zone_levels"] = {z: v for z, v in self.cfg["zone_levels"].items() if z in gone}
        self._bump(save=True)

    def op_fog_place(self, m):
        """Where a fog machine stands: {"index", "pos", "rot"}."""
        with self.lock:
            i, fog = m.get("index"), [dict(f) for f in self.cfg["fog"]]
            if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(fog):
                raise Err("bad fog machine")
            fog[i].update({k: m[k] for k in ("pos", "rot") if k in m})
            self.cfg["fog"] = self._check_rig(self.cfg["fixtures"], self.cfg["profiles"], fog, self.cfg["library"])[2]
        self._bump(save=True)

    # ---- saved positions of the moving heads
    def op_aim_put(self, m):
        """Save where heads point now, with their zoom, gobo and so on: {"id", "name", "sel"}; or a whole one, as "aim"."""
        with self.lock:
            if "aim" in m:
                d = self.check_aim(m["aim"])
            else:
                heads = self._pick(m.get("sel", "heads"))
                if not heads:
                    raise Err("no lights to save a position for")
                now = {self.cfg["lights"][i]["id"]: self.cfg["lights"][i] for i in heads}
                d = self.check_aim({"id": m.get("id"), "name": m.get("name"), "lights": {k: {"pan": x["pan"], "tilt": x["tilt"], "beam": x["beam"]} for k, x in now.items()}})
            aims = [d if x["id"] == d["id"] else x for x in self.cfg["aims"]]
            if d not in aims:
                aims.append(d)
            if len(aims) > MAX_AIMS:
                raise Err("this controller already holds %d positions" % MAX_AIMS)
            self.cfg["aims"] = aims
        self._bump(save=True)

    def op_aim_go(self, m):
        """Send the heads to a saved position: {"id", "over": seconds (absent: the usual crossfade)}."""
        with self.lock:
            d = next((x for x in self.cfg["aims"] if x["id"] == m.get("id")), None)
            if not d:
                raise Err("unknown position")
            self.engine.move_over(self._range(m.get("over", self.cfg["fade"]), 0, 60, "over"))
            self.cfg["lights"] = [dict(x, **json.loads(json.dumps(d["lights"][x["id"]]))) if x["id"] in d["lights"] else x for x in self.cfg["lights"]]
        self._bump(save=True)

    def op_aim_remove(self, m):
        with self.lock:
            aims = [x for x in self.cfg["aims"] if x["id"] != m.get("id")]
            if len(aims) == len(self.cfg["aims"]):
                raise Err("unknown position")
            self.cfg["aims"] = aims
        self._bump(save=True)

    # ---- trying channels out
    def op_dmx_test(self, m):
        """Hold raw channel values for a while, whatever is playing, to find out what they do:
        {"addr": first channel, "values": [0..255, or null to let go], "secs"}, or {"stop": true}."""
        if m.get("stop"):
            self.engine.tests = {}
            self._bump()
            return
        addr, values = m.get("addr"), m.get("values")
        top = 512 * (1 + len(self.cfg["units"]))
        if isinstance(addr, bool) or not isinstance(addr, int) or not 1 <= addr <= top:
            raise Err("the address is 1 to %d" % top)
        if (not isinstance(values, list) or not 1 <= len(values) <= 512 or addr - 1 + len(values) > top
                or any(v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255) for v in values)):
            raise Err("values are 0 to 255, for channels that exist")
        self.engine.test(addr - 1, values, self._range(m.get("secs", TEST_SECS), .2, 120, "seconds"))

    def _tuned(self, m):
        i = self._pick([m.get("index")])[0]
        return i, profiles.rig(self.cfg)[0][i][1]

    def op_tune_plan(self, m):
        """What to step through to fit a moving head to the room, see tune.plan: {"index"}. "sides": the sides it can lean to, as drawn (top,
        right, bottom, left), "leans": two ways to point it with tune.show and "free", for the user to say which side each is (tune.sides)."""
        with self.lock:
            i, prof = self._tuned(m)
            x = self.cfg["lights"][i]
            pos, rot = stage.place(i, len(self.cfg["lights"]), self.cfg["room"], x, prof)
            try:
                return {"steps": tune.plan(prof, pos, rot, x, self.cfg["room"]), "sides": stage.around(rot), "pos": pos,
                        "leans": [dict(a, side=stage.leaning(rot, a["pan"], a["tilt"], prof.move, x.get("flip") or [])) for a in tune.leans(prof, x)]}
            except ValueError as e:
                raise Err(str(e))

    def op_tune_sides(self, m):
        """Which side is which: {"index", "seen": [the side it leaned to first, and second]}, for the two "leans" of tune.plan. Turns the light in the room to match."""
        with self.lock:
            i, prof = self._tuned(m)
            x = dict(self.cfg["lights"][i])
            if "pan" not in prof.where or "tilt" not in prof.where:
                raise Err("this light does not turn and lean")
            rot = stage.place(i, len(self.cfg["lights"]), self.cfg["room"], x, prof)[1]
            seen = m.get("seen")
            try:
                rot, flip = stage.learn(rot, prof.move, x.get("flip") or [], seen if isinstance(seen, list) else [])
            except ValueError as e:
                raise Err(str(e))
            changed = [round(a % 360, 1) for a in rot] != [round(a % 360, 1) for a in x.get("rot") or [0, 0, 0]] or flip != x.get("flip")
            x.update(rot=[round(a, 1) for a in rot], flip=flip)
            self.cfg["lights"] = [x if k == i else y for k, y in enumerate(self.cfg["lights"])]
        self._bump(save=True)
        return {"changed": changed, "rot": x["rot"], "flip": flip}

    def op_tune_show(self, m):
        """Point that light somewhere and show a pattern in white, everything else dark: {"index", "pan", "tilt", "zoom", "focus",
        "wheel": "gobo", "gobo2" or "", "slot", "secs"}. It ends by itself unless asked for again. The light's limits still hold.
        "free": true lets it lean a little to any side, also one to avoid: only for finding out which side is which."""
        i, prof = self._tuned(m)
        beam = {k: _unit(m[k], k) for k in ("zoom", "focus") if k in m and k in prof.can}
        if m.get("wheel"):
            if m["wheel"] not in tune.WHEELS or m["wheel"] not in prof.can:
                raise Err("this light has no such pattern wheel")
            beam.update(self._beam({m["wheel"]: m.get("slot", tune.pattern(prof, m["wheel"]))}))
        pan, tilt, free = _unit(m.get("pan", .5), "pan"), _unit(m.get("tilt", .5), "tilt"), m.get("free") is True
        if free:
            most = (tune.LEAN + .1) / prof.move["tilt"]
            tilt = min(max(tilt, .5 - most), .5 + most)
        self.engine.tuning = {"index": i, "pan": pan, "tilt": tilt, "beam": beam, "free": free,
                              "until": time.monotonic() + self._range(m.get("secs", 45), .2, 120, "seconds")}

    def op_tune_stop(self, m):
        self.engine.tuning = None

    def op_tune_save(self, m):
        """Keep a tuning: {"index", "stops", "sharp"}, or with no stops forget it. The light's own zoom and focus go back to the middle, which is now as tuned."""
        with self.lock:
            i, prof = self._tuned(m)
            x = dict(self.cfg["lights"][i])
            try:
                x["tune"] = tune.check({"type": prof.id, "stops": m["stops"], "sharp": m.get("sharp")} if m.get("stops") else None)
            except ValueError as e:
                raise Err(str(e))
            x["beam"] = {k: v for k, v in x["beam"].items() if k not in ("zoom", "focus")}
            self.cfg["lights"] = [x if k == i else y for k, y in enumerate(self.cfg["lights"])]
            self.engine.tuning = None
        self._bump(save=True)

    def op_dmx_look(self, m):
        """Try a whole fixture out before it is set up: {"type": an id or a definition, "addr", "color": six numbers,
        "dim", "strobe": 0..1 or null, "pan", "tilt", "beam", "secs"} works out its channels and holds them, as dmx.test does."""
        try:
            t = m.get("type")
            prof = profiles.lookup(t, self.cfg["library"]) if isinstance(t, str) else profiles.Profile(t)
        except ValueError as e:
            raise Err(str(e))
        if prof is None:
            raise Err("unknown fixture type")
        if prof.kind == "fog":
            values = prof.fog(_unit(m.get("dim", 1), "dim"))
        else:
            strobe = m.get("strobe")
            values = prof.light(_color(m.get("color", [1, 1, 1, 0, 0, 0])), None if strobe is None else _unit(strobe, "strobe"), _unit(m.get("dim", 1), "dim"), 0.0,
                                _unit(m.get("pan", .5), "pan"), _unit(m.get("tilt", .5), "tilt"), not self.cfg["no_uv"], self._beam(m.get("beam")))
        self.op_dmx_test({"addr": m.get("addr"), "values": list(values), "secs": m.get("secs", TEST_SECS)})
        return {"values": list(values)}

    def op_dmx_read(self, m):
        """The channel values going out now: {"addr", "count"}."""
        addr, count = m.get("addr", 1), m.get("count", 32)
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (addr, count)) or not 1 <= addr <= 4096 or not 1 <= count <= 512:
            raise Err("which channels?")
        with self.dmx.lock:
            wire = bytes(self.dmx.data[1:513])
        wire += bytes(getattr(self.engine, "wire2", b"")).ljust(512 * 7, b"\0")
        return {"addr": addr, "values": list(wire[addr - 1:addr - 1 + count])}

    def op_dmx_free(self, m):
        """The first free start address for a fixture of so many channels: {"channels", "unit": 0 for the adapter, "count"}."""
        n, unit, count = m.get("channels", 1), m.get("unit", 0), m.get("count", 1)
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (n, unit, count)) or not 1 <= n <= 512 or not 0 <= unit <= len(self.cfg["units"]) or not 1 <= count <= MAX_FIXTURES:
            raise Err("how many channels?")
        lights, fog = profiles.rig(self.cfg)
        taken = set()
        for a, p in lights + fog:
            taken.update(range(a, a + p.n))
        out, a, top = [], 512 * unit + 1, 512 * unit + 512
        while a + n - 1 <= top and len(out) < count:
            clash = [x for x in range(a, a + n) if x in taken]
            if clash:
                a = clash[-1] + 1
            else:
                out.append(a)
                a += n
        return {"addrs": out}

    # ---- the schedule and the triggers
    def _plan_put(self, key, d):
        with self.lock:
            d = self.check_plan(d, key == "triggers", self.cfg["scene_lib"], self.cfg["shows"])
            items = [d if x["id"] == d["id"] else x for x in self.cfg[key]]
            if d not in items:
                items.append(d)
            if len(items) > MAX_PLAN:
                raise Err("that makes more than %d" % MAX_PLAN)
            if key == "triggers" and len({x.get("pin", x["id"]) for x in items}) != len(items):
                raise Err("that pin already has a trigger")
            self.cfg[key] = items
        return self._plan()

    def _plan_remove(self, key, pid):
        with self.lock:
            items = [x for x in self.cfg[key] if x["id"] != pid]
            if len(items) == len(self.cfg[key]):
                raise Err("unknown entry")
            self.cfg[key] = items
        return self._plan()

    def _plan(self):
        self.shows_rev += 1
        self._bump(save=True)
        return self.op_show_list({})

    def op_schedule_put(self, m):
        return self._plan_put("schedule", m.get("entry"))

    def op_schedule_remove(self, m):
        return self._plan_remove("schedule", m.get("id"))

    def op_trigger_put(self, m):
        return self._plan_put("triggers", m.get("trigger"))

    def op_trigger_remove(self, m):
        return self._plan_remove("triggers", m.get("id"))

    def op_trigger_test(self, m):
        """Run a trigger's action as if its pin had fired."""
        t = next((x for x in self.cfg["triggers"] if x["id"] == m.get("id")), None)
        if not t:
            raise Err("unknown entry")
        self.run(t)

    def op_preview(self, m):
        out = {"px": self.engine.preview(), "fog": self.engine.fogging}
        if m.get("stage"):
            out["st"] = self.engine.stage()
        au, now = self.audio, time.monotonic()
        if au.status == "ok" or au.active(now):     # for the level meter
            out["mic"] = [round(100 * v) for v in [au.level] + list(au.bands)]
            out["beat"] = au.beats
            out["bpm"] = (round(60 / au.period, 1) if now < au.clock_until else round(60 / au.period)) if au.active(now) else 0
            out["src"] = "midi" if now < au.clock_until else "tap" if now < au.tap_until else "mic"
            out["db"] = round(20 * math.log10(max(au.loud, 1e-5)))    # what the input really reads; 0 is the most it can
        if self.engine.step_index >= 0:
            out["left"] = round(self.engine.step_left)
        return out

    # ---- shows
    def _shows(self, shows):
        self.shows_rev += 1
        self._bump(save=True)
        return {"shows": json.loads(json.dumps(shows))}

    def op_show_list(self, m):
        """Everything that is fetched when "shows_rev" moves: shows, schedule, triggers, and the clock."""
        now = self.local_now()
        today = {e["id"]: self.entry_time(e, now) for e in self.cfg["schedule"]} if now else {}
        return {"shows": json.loads(json.dumps(self.cfg["shows"])), "schedule": json.loads(json.dumps(self.cfg["schedule"])),
                "triggers": json.loads(json.dumps(self.cfg["triggers"])), "clock": now.strftime("%a %H:%M") if now else None, "today": today}

    def op_show_put(self, m):
        """Add a show, or replace the one with the same id."""
        with self.lock:
            d = self.check_show(m.get("show"), self.cfg["scene_lib"])
            shows = [d if x["id"] == d["id"] else x for x in self.cfg["shows"]]
            if d not in shows:
                shows.append(d)
            if len(shows) > MAX_SHOWS:
                raise Err("this controller already holds %d shows" % MAX_SHOWS)
            self.cfg["shows"] = shows
        return self._shows(shows)

    def op_show_remove(self, m):
        with self.lock:
            shows = [x for x in self.cfg["shows"] if x["id"] != m.get("id")]
            if len(shows) == len(self.cfg["shows"]):
                raise Err("unknown show")
            self.cfg["shows"] = shows
            if self.cfg["show"] == m.get("id"):
                self.cfg["show"] = ""
        return self._shows(shows)

    def op_show_play(self, m):
        """Start a show (at a given step, if "step" is sent) and switch the lights on."""
        step = m.get("step")
        with self.lock:
            if not any(x["id"] == m.get("id") for x in self.cfg["shows"]):
                raise Err("unknown show")
            if step is not None and (isinstance(step, bool) or not isinstance(step, int) or step < 0):
                raise Err("bad step")
            self.cfg["show"], self.cfg["on"] = m["id"], True
            self.engine.seq = None
            self.engine.go(step)
        self._bump(save=True)

    def op_show_go(self, m):
        """While a show plays: "next", "prev", or a step number."""
        to = m.get("to")
        if not self.cfg["show"]:
            raise Err("no show is playing")
        if to not in ("next", "prev") and (isinstance(to, bool) or not isinstance(to, int) or to < 0):
            raise Err("go to next, prev or a step number")
        self.engine.go(to)

    def op_show_stop(self, m):
        with self.lock:
            self.cfg["show"] = ""
        self._bump(save=True)

    def op_looks(self, m):
        """{scene key: its look} for the keys asked for, or for every scene. See scenedata.look."""
        lib = self.cfg["scene_lib"]
        keys = m.get("keys") if isinstance(m.get("keys"), list) else [s["key"] for s in scenedata.listing(lib)]
        out = {}
        for key in keys[:200]:
            if not isinstance(key, str) or not scenedata.known(key, lib):
                continue
            mine = scenedata.code_of(key, lib)
            if mine:                    # drawn when it was saved, by the process that ran it
                out[key] = mine["meta"].get("look", "")
                continue
            sig = (key, json.dumps(lib.get(key[len(scenedata.PREFIX):]), sort_keys=True) if key.startswith(scenedata.PREFIX) else "")
            if sig not in self.looks:
                try:
                    self.looks[sig] = scenedata.look(key, lib)
                except Exception as e:
                    print("no look for", key, repr(e), flush=True)
                    self.looks[sig] = ""
                time.sleep(.01)         # the lights come first: let their frames through in between
            out[key] = self.looks[sig]
        if len(self.looks) > 400:       # scenes edited many times over
            self.looks.clear()
        return {"looks": out}

    def op_scene_get(self, m):
        """The full description of a scene stored on this controller, for editing."""
        sid = m.get("id") if isinstance(m.get("id"), str) else ""
        d = self.cfg["scene_lib"].get(sid) if not scenedata.is_code(self.cfg["scene_lib"].get(sid)) else None
        d = d or scenedata.BUILTIN_BY_KEY.get(sid)    # the built-in ones too: to share, or start from
        if d is None:
            raise Err("unknown scene")
        return {"scene": json.loads(json.dumps(d))}

    def op_type_get(self, m):
        prof = profiles.lookup(m.get("id"), self.cfg["library"]) if isinstance(m.get("id"), str) else None
        if prof is None:
            raise Err("unknown fixture type")
        return {"type": json.loads(json.dumps(prof.data))}

    def op_fog_burst(self, m):
        """Fog now, for a few seconds (0 stops a burst)."""
        if not self.cfg["fog"]:
            raise Err("no fog machine is set up")
        secs = m.get("seconds", self.cfg["fog_for"])
        if isinstance(secs, bool) or not isinstance(secs, (int, float)) or not 0 <= secs <= FOG_FOR[1]:
            raise Err("a burst is up to %d seconds" % FOG_FOR[1])
        self.engine.fog_burst(secs)

    def op_scene_put(self, m):
        """Store a scene description on this controller (from the app's library)."""
        try:
            d = scenedata.check(m.get("scene"))
        except ValueError as e:
            raise Err(str(e))
        with self.lock:
            lib = dict(self.cfg["scene_lib"])
            if scenedata.is_code(lib.get(d["id"])):
                scenecode.write_store(self.data / "scenes", d["id"], None)
            lib[d["id"]] = d
            if len(lib) > MAX_SCENES:
                raise Err("this controller already holds %d extra scenes" % MAX_SCENES)
            self.cfg["scene_lib"] = lib
            if self.cfg["scene"] == scenedata.PREFIX + d["id"]:
                self.engine.reload()           # it is playing: restart it with the new description
        self._bump(save=True)
        return {"scenes": scenedata.listing(lib)}

    def op_scene_remove(self, m):
        sid = m.get("id")
        with self.lock:
            lib = dict(self.cfg["scene_lib"])
            had = lib.pop(sid, None) if isinstance(sid, str) else None
            if had is None:
                raise Err("unknown scene")
            if scenedata.is_code(had):
                scenecode.write_store(self.data / "scenes", sid, None)
            self.cfg["scene_lib"] = lib
            if self.cfg["scene"] == scenedata.PREFIX + sid:
                self.cfg["scene"] = SC.SCENES[0].key
            self.cfg["levels"] = {k: v for k, v in self.cfg["levels"].items() if k != scenedata.PREFIX + sid}
        self._bump(save=True)
        return {"scenes": scenedata.listing(lib)}

    # ---- scenes as Python
    def op_scene_help(self, m):
        """How to write a scene: {"sections": [{"title", "text", "rows", "code", "for"}], "move": a line that makes a Layers scene move}."""
        from . import guide
        return {"sections": guide.SECTIONS, "move": guide.MOVE_LINE}

    def op_scene_code(self, m):
        """The Python of any scene: {"key"} gives {"files": {name: text}, "from": "builtin" | "mine" | "layers", "edited"}.
        {"original": true} gives a built-in scene as it came."""
        key, lib = m.get("key"), self.cfg["scene_lib"]
        if not scenedata.known(key, lib):
            raise Err("unknown scene")
        mine = scenedata.code_of(key, lib)
        builtin = key in SC.SCENE_BY_KEY
        if mine and not (builtin and m.get("original")):
            return {"key": key, "files": dict(mine["files"]), "from": "mine", "edited": builtin}
        if builtin:
            return {"key": key, "files": scenecode.builtin_files(key), "from": "builtin", "edited": bool(mine)}
        return {"key": key, "files": {scenecode.MAIN: scenedata.as_python(lib[key[len(scenedata.PREFIX):]])}, "from": "layers", "edited": False}

    def _try(self, key, files):
        """Run a scene's code in the process set aside for that. Returns (what it is, None) or (None, the problem)."""
        try:
            got = codehost.check(self.bench, key, files)
        except codehost.Broken as e:
            return None, {"err": str(e), "line": e.line, "file": e.file}
        return got, None

    def op_scene_check(self, m):
        """Try a scene's code out without keeping it: {"files"} gives {"scene", "look", "ms", "prints"} or {"problem": {err, line, file}}."""
        got, problem = self._try("check", m.get("files"))
        if problem:
            return {"problem": problem}
        return {"problem": None, "scene": got["meta"], "look": got["look"], "ms": got["ms"], "aims": got["aims"], "prints": got["prints"]}

    def op_scene_try(self, m):
        """Play a draft on the lights for a while without keeping it: {"files", "secs"}; secs 0 ends it."""
        if m.get("secs") == 0:
            if self.engine.cue:
                self.engine.cue[1] = 0.0
            return {"problem": None}
        got, problem = self._try("draft", m.get("files"))
        if problem:
            return {"problem": problem}
        self.engine.hit({"files": got["files"], "meta": self._scene_meta(got["meta"])}, self._range(m.get("secs", 20), 1, 120, "seconds"))
        return {"problem": None, "look": got["look"], "ms": got["ms"], "aims": got["aims"], "prints": got["prints"]}

    def op_scene_save(self, m):
        """Keep a scene's code: {"key": a scene to change, or "id": for a new one, "files"}. Code that does
        not run is not kept: the reply then has "problem". A built-in scene keeps its original (see scene.restore)."""
        lib, key = self.cfg["scene_lib"], m.get("key")
        if key is not None:
            if not scenedata.known(key, lib):
                raise Err("unknown scene")
            sid = key[len(scenedata.PREFIX):] if key.startswith(scenedata.PREFIX) else scenedata.OVER + key
        else:
            sid = self._scene_id(m.get("id"))
            if sid.startswith(scenedata.OVER) or sid in lib:
                raise Err("there is already a scene with that id")
            key = scenedata.PREFIX + sid
        got, problem = self._try(sid, m.get("files"))
        if problem:
            return {"problem": problem}
        entry = {"files": got["files"], "meta": self._scene_meta(dict(got["meta"], look=got["look"]))}
        with self.lock:
            lib = dict(self.cfg["scene_lib"])
            lib[sid] = entry
            if len(lib) > MAX_SCENES:
                raise Err("this controller already holds %d scenes of your own" % MAX_SCENES)
            scenecode.write_store(self.data / "scenes", sid, entry)
            self.cfg["scene_lib"] = lib
            self.engine.reload()
        self._bump(save=True)
        return {"problem": None, "key": key, "scenes": scenedata.listing(lib), "ms": got["ms"], "aims": got["aims"], "prints": got["prints"], "look": got["look"]}

    def op_scene_restore(self, m):
        """Put a built-in scene back as it came."""
        with self.lock:
            lib = dict(self.cfg["scene_lib"])
            sid = scenedata.OVER + str(m.get("key"))
            if lib.pop(sid, None) is None:
                raise Err("that scene is as it came")
            scenecode.write_store(self.data / "scenes", sid, None)
            self.cfg["scene_lib"] = lib
            self.engine.reload()
        self._bump(save=True)
        return {"scenes": scenedata.listing(lib)}

    # ---- backup: everything set up on this controller, as one file
    def backup(self, parts=None):
        """The settings as a file to keep, or to put on another controller. Never the PIN, the Wi-Fi or an AI tool's key."""
        with self.lock:
            now = json.loads(json.dumps(self.cfg))
        keep = {k: now[k] for p, keys in PARTS.items() if parts is None or p in parts for k in keys}
        return {"dmxpi": "backup", "format": 1, "version": __version__, "from": now["name"], "made": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "settings": keep}

    def op_config_export(self, m):
        """The backup as text, in pieces: {"at": offset} gives {"text", "size"}. Start at 0."""
        at = m.get("at", 0)
        if isinstance(at, bool) or not isinstance(at, int) or at < 0:
            raise Err("bad offset")
        if at == 0 or not self._coming.get("out"):
            self._coming["out"] = json.dumps(self.backup(self._parts(m.get("parts"))), indent=1)      # ASCII: a piece is as many bytes as characters
        text = self._coming["out"]
        return {"text": text[at:at + CHUNK], "size": len(text), "name": re.sub(r"[^A-Za-z0-9-]+", "-", self.cfg["name"]).strip("-") or "dmxpi"}

    @staticmethod
    def _parts(v):
        if v is None:
            return None
        if not isinstance(v, list) or any(p not in PARTS for p in v):
            raise Err("parts are " + ", ".join(PARTS))
        return v

    def op_config_import(self, m):
        """Use a backup: {"text": a piece, "at": offset} as many times as it takes, then {"apply": false} to
        see what it holds, or {"apply": true, "parts": [...]} to use it. What was there can be put back (config.undo)."""
        if "text" in m:
            at, text = m.get("at", 0), m["text"]
            if not isinstance(text, str) or isinstance(at, bool) or not isinstance(at, int):
                raise Err("bad piece")
            had = self._coming.get("in", "") if at else ""
            if len(had) != at or at + len(text) > MAX_BACKUP:
                raise Err("the pieces do not fit together; start again")
            self._coming["in"] = had + text
            if "apply" not in m:
                return {"size": at + len(text)}
        try:
            d = json.loads(self._coming.get("in", ""))
        except ValueError:
            raise Err("that is not a DMXPi backup")
        if not isinstance(d, dict) or d.get("dmxpi") != "backup" or not isinstance(d.get("settings"), dict):
            raise Err("that is not a DMXPi backup")
        if d.get("format") != 1:
            raise Err("that backup was made by a newer DMXPi; update this one first")
        found = [p for p, keys in PARTS.items() if any(k in d["settings"] for k in keys)]
        parts = self._parts(m.get("parts")) or [p for p in found if p != "name"]
        cfg, count = self._merge(d["settings"], parts)
        out = {"from": str(d.get("from", ""))[:40], "made": str(d.get("made", ""))[:40], "version": str(d.get("version", ""))[:20], "found": found, "holds": count, "applied": False}
        if m.get("apply"):
            self._use(cfg)
            self._coming.pop("in", None)
            out["applied"] = True
        return out

    def _merge(self, settings, parts):
        """This controller's settings with those parts of a backup in place of its own, checked, and what of the backup survives that."""
        with self.lock:
            now = json.loads(json.dumps(self.cfg))
        new = dict(now, **{k: settings[k] for p in parts for k in PARTS[p] if k in settings})
        cfg = self._clean(new, strict=True)
        if "name" in parts and len(cfg["name"].encode()) > 20:
            cfg["name"] = now["name"]
        given = lambda k: len(settings.get(k) or [])
        count = {}
        for part, key, what in (("rig", "fixtures", "lights"), ("rig", "fog", "fog machines"), ("rig", "library", "fixture types"), ("rig", "aims", "positions"),
                                ("scenes", "scene_lib", "scenes of your own"), ("shows", "shows", "shows"), ("plan", "schedule", "schedule entries"),
                                ("plan", "triggers", "triggers"), ("board", "board", "board pages"), ("board", "pads", "buttons")):
            if part in parts and given(key):
                count[what] = [len(cfg[key]), given(key)]
        return cfg, count

    def _use(self, cfg, undo=True):
        """Replace the settings while everything runs."""
        with self.lock:
            if undo:
                (self.data / "undo.json").write_text(json.dumps(self.backup()))
                os.chmod(self.data / "undo.json", 0o600)
            old = self.cfg["scene_lib"]
            for sid in old:
                if scenedata.is_code(old[sid]) and old[sid] != cfg["scene_lib"].get(sid):
                    scenecode.write_store(self.data / "scenes", sid, None)
            for sid, d in cfg["scene_lib"].items():
                if scenedata.is_code(d) and d != old.get(sid):
                    scenecode.write_store(self.data / "scenes", sid, d)
            renamed = cfg["name"] != self.cfg["name"]
            self.cfg.update(cfg)            # the same dict: the engine holds on to it
            self.engine.seq = None
            self.engine.reload()
            self.artnet.set_targets(cfg["units"])
            self.artnet.listen, self.artnet.base = cfg["artnet_in"]["on"], cfg["artnet_in"]["universe"]
            self.shows_rev += 1
        self._bump(save=True)
        if renamed:
            if self.on_rename:
                self.on_rename(cfg["name"])
            self.announce()

    def op_config_undo(self, m):
        """Put back what was there before the last backup was used."""
        try:
            d = json.loads((self.data / "undo.json").read_text())
        except (OSError, ValueError):
            raise Err("there is nothing to put back")
        self._use(self._merge(d["settings"], list(PARTS))[0], undo=False)
        (self.data / "undo.json").unlink()

    # ---- AI tools
    def op_mcp_set(self, m):
        """Let AI tools in, or not: {"on"}. A key is made the first time, and again with {"new_key": true}; it is shown only then."""
        out = {}
        if not isinstance(m.get("on"), bool):
            raise Err("on or off?")
        with self.lock:
            had = dict(self.cfg["mcp"])
            if m["on"] and (m.get("new_key") or not had.get("hash")):
                out["key"] = "dmxpi_" + secrets.token_urlsafe(24)
                had["hash"] = hashlib.sha256(out["key"].encode()).hexdigest()
            self.cfg["mcp"] = dict(had, on=m["on"]) if had.get("hash") else {}
        self._bump(save=True)
        return out

    def mcp_ok(self, key):
        want = self.cfg["mcp"].get("hash")
        return bool(self.cfg["mcp"].get("on") and want and isinstance(key, str)
                    and hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), want))

    def op_type_put(self, m):
        """Store a fixture definition on this controller (from the app's library)."""
        try:
            prof = profiles.Profile(m.get("type"))
        except ValueError as e:
            raise Err(str(e))
        if prof.id in profiles.BUILTIN_BY_ID:
            raise Err("that fixture type is built in")
        with self.lock:
            lib = dict(self.cfg["library"])
            lib[prof.id] = prof.data
            if len(lib) > MAX_LIBRARY:
                raise Err("this controller already holds %d fixture types" % MAX_LIBRARY)
            # a changed definition must still fit where the fixtures using it are addressed
            self._check_rig(self.cfg["fixtures"], self.cfg["profiles"], self.cfg["fog"], lib)
            self.cfg["library"] = lib
        self._bump(save=True)
        return {"types": self._types()}

    def op_type_check(self, m):
        """Check a fixture definition without keeping it: {"type"} gives it back tidied up, or an error that says what is wrong."""
        try:
            prof = profiles.Profile(m.get("type"))
        except ValueError as e:
            raise Err(str(e))
        return {"type": json.loads(json.dumps(prof.data))}

    def op_type_convert(self, m):
        """Read a fixture file from open-fixture-library.org: {"fixture"} gives its "modes"; with "mode" and "maker", a
        definition for that mode as "type", and "notes" on what to look at."""
        fx = m.get("fixture")
        try:
            modes = ofl.modes(fx)
            if not m.get("mode"):
                return {"name": str(fx["name"])[:60], "modes": modes}
            d, notes = ofl.convert(fx, m["mode"], m.get("maker", ""), m.get("key", ""))
        except ValueError as e:
            raise Err(str(e))
        except (KeyError, TypeError, AttributeError, IndexError):
            raise Err("that fixture file could not be read")
        return {"type": d, "notes": notes[:40]}

    def op_type_remove(self, m):
        pid = m.get("id")
        with self.lock:
            if pid in self.cfg["profiles"] or any(f["profile"] == pid for f in self.cfg["fog"]):
                raise Err("that fixture type is in use")
            lib = dict(self.cfg["library"])
            if lib.pop(pid, None) is None:
                raise Err("unknown fixture type")
            self.cfg["library"] = lib
        self._bump(save=True)
        return {"types": self._types()}

    def op_identify(self, m):
        i = m.get("index")
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(self.cfg["fixtures"]):
            raise Err("bad fixture")
        self.engine.flash(i)

    def op_fixtures_set(self, m):
        with self.lock:
            c = self.cfg
            addrs, ids, fog = self._check_rig(m.get("addrs"), m.get("types", c["profiles"]), m.get("fog", c["fog"]), c["library"], 1 + len(c["units"]))
            n, old = len(addrs), len(c["fixtures"])
            # "order" says where each light came from (its old position, or -1 for a new one), so
            # that lights can be moved or removed anywhere and keep their colour and settings
            order = m.get("order", list(range(n)))
            if (not isinstance(order, list) or len(order) != n
                    or any(isinstance(i, bool) or not isinstance(i, int) or i < -1 for i in order)):
                raise Err("order needs one entry per light")
            kept = [i for i in order if 0 <= i < old]
            if len(set(kept)) != len(kept):
                raise Err("order uses a light twice")
            blank = dict(BLANK, extra={})
            had = self._check_lights(c["lights"], old)
            lights = self._check_lights(m["lights"], n) if "lights" in m else [json.loads(json.dumps(had[i] if 0 <= i < old else blank)) for i in order]
            colors = [list(c["colors"][i]) if 0 <= i < old else None for i in order]
            for i, col in enumerate(colors):
                if col is None:
                    colors[i] = list(colors[i - 1]) if i and colors[i - 1] else list(SC.WARM)
            lights = self._check_lights(lights, n)
            here = {x["id"] for x in lights}
            c["aims"] = [dict(a, lights={k: v for k, v in a["lights"].items() if k in here}) for a in c["aims"]]
            for k, f in enumerate(fog):         # a fog machine stays where it was put
                if k < len(c["fog"]) and "pos" not in f and "pos" in c["fog"][k]:
                    f.update({x: c["fog"][k][x] for x in ("pos", "rot") if x in c["fog"][k]})
            c["fixtures"], c["profiles"], c["fog"], c["lights"], c["colors"] = addrs, ids, fog, lights, colors
            self._fit_colors(self.cfg)
        self._bump(save=True)

    def op_name_set(self, m):
        name = m.get("name")
        if not isinstance(name, str) or not name.strip():
            raise Err("name is empty")
        name = name.strip()
        if len(name) > 20 or len(name.encode()) > 20 or not name.isprintable():
            raise Err("name is too long (20 characters max)")
        with self.lock:
            self.cfg["name"] = name
        self._bump(save=True)
        if self.on_rename:
            self.on_rename(name)
        self.announce()

    # ---- network
    def op_wifi_scan(self, m):
        return {"networks": self.net.scan()}

    def op_wifi_saved(self, m):
        return {"saved": self.net.saved()}

    def op_wifi_connect(self, m):
        ssid, psk = m.get("ssid"), m.get("psk", "")
        if not isinstance(ssid, str) or not 0 < len(ssid.encode()) <= 32:
            raise Err("bad network name")
        if not isinstance(psk, str) or (psk and not 8 <= len(psk) <= 64):
            raise Err("Wi-Fi passwords are 8 to 63 characters")
        try:
            self.net.connect(ssid, psk, bool(m.get("hidden")))
        finally:
            self.refresh_net()
        return {"net": self.net_state}

    def op_wifi_country(self, m):
        cc = m.get("country")
        if not isinstance(cc, str) or not re.match(r"^[A-Z]{2}$", cc):
            raise Err("country is a two-letter code, like CA")
        self.net.set_country(cc)
        with self.lock:
            self.cfg["country"] = cc
        self._bump(save=True)

    def op_wifi_forget(self, m):
        name = m.get("name")
        if not isinstance(name, str) or not name:
            raise Err("bad network name")
        try:
            self.net.forget(name)
        finally:
            self.refresh_net()

    # ---- updates
    def op_update_begin(self, m):
        self.updater.begin(m.get("size"), m.get("sha256"), m.get("sig"))

    def op_update_abort(self, m):
        self.updater.abort()

    def op_update_commit(self, m):
        return self.finish_update(self.updater.commit())

    def finish_update(self, res):
        if res["restart"]:
            print("update installed: %s, restarting" % res["version"], flush=True)
            self.restart_soon()
        return res

    # ---- system
    def restart_soon(self, delay=1.5):
        """Exit shortly (after the reply has gone out); systemd starts the current release again."""
        if self.dev:
            print("dev mode: skipping restart", flush=True)
            return
        t = threading.Timer(delay, lambda: os.kill(os.getpid(), signal.SIGTERM))
        t.daemon = True
        t.start()

    def op_sys_logs(self, m):
        """Recent service log (this run and earlier ones), newest last."""
        try:
            r = subprocess.run(["journalctl", "-u", "dmxpi", "-n", "150", "--no-pager", "-o", "short"],
                               capture_output=True, text=True, timeout=15)
            text = r.stdout or r.stderr
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Err("could not read the log: %s" % e)
        return {"log": text[-30000:]}  # stays well inside one Bluetooth frame

    def op_sys_restart(self, m):
        self.restart_soon()

    def _systemctl(self, verb):
        self._save_now()
        if self.dev:
            print("dev mode: skipping systemctl", verb, flush=True)
            return
        t = threading.Timer(1.5, lambda: subprocess.call(["systemctl", verb]))
        t.daemon = True
        t.start()

    def op_sys_reboot(self, m):
        self._systemctl("reboot")

    def op_sys_shutdown(self, m):
        self._systemctl("poweroff")
