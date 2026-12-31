"""Render loop: turns the controller's settings into a DMX universe ~30 times a second.

Scenes and colours are worked out as a six-colour mix, a strobe rate and a brightness per
light; each light's definition (profiles.py) turns that into its own channels.

Brightness is a chain: the master (everything), the scene's own level, and each light's trim.
A light can also sit a scene out: "hold" keeps the colour it was given, "off" stays dark.

A show is a list of steps (scene, seconds, and optionally its own brightness, energy and a
puff of fog) that the engine walks through; see Controller.check_show for the format.
"""
import colorsys
import math
import random
import threading
import time

from .pace import Pace

from . import parts
from . import profiles
from . import scenedata
from . import scenes as SC
from . import stage
from . import tune

FPS = 30
XFADE = 1.2          # crossfade when the look changes (seconds), unless the settings say otherwise
CHANNELS = 17
SHUTTER_OPEN = 40


def strobe_shutter(strobe):
    """Strobe slider 0..1 -> shutter channel (None = open)."""
    if strobe <= 0:
        return None
    return SC.STROBE_SLOW + round((SC.STROBE_FAST - SC.STROBE_SLOW) * min(strobe, 1.0))


def display_rgb(col):
    """Rough on-screen RGB (0..1) for a 6-colour mix."""
    r, g, b, lime, amber, uv = col
    more = 1 - max(min(r, g, b), 0.0)       # what is white already is not tinted by the emitters that help it along
    lime, amber, uv = lime * more, amber * more, uv * more
    r += .9 * amber + .55 * lime + .3 * uv
    g += .5 * amber + lime
    b += .8 * uv
    m = max(1.0, r, g, b)
    return (r / m, g / m, b / m)


def recolour(col, pal):
    """The same light, in the palette's colours: brightness is kept, the hue picks the place in the
    palette, and what was white stays white."""
    v = max(col)
    if v <= 0:
        return col
    r, g, b = display_rgb(col)
    h, s, _ = colorsys.rgb_to_hsv(r, g, b)
    want = SC.palette(pal, h * len(pal))
    top = max(want) or 1.0
    return SC.scale(SC.lerp((1, 1, 1, .6, .4, 0), tuple(x / top for x in want), s), v)


MIDI_LATELY = 120           # seconds since a MIDI note for shuffle to still count notes as being played
FLASH_MIN = .15   # the shortest flash: a quick tap still shows on lights that hear of it a little late
CALM = .17        # with fast flashing ruled out, a light takes this long to go from dark to full or back
AIM = {"at", "lean", "pan", "tilt", "turn", "nod"}      # what a scene can say about where a light points
UNIVERSES = 8           # this controller's own adapter, and up to seven units on the network

SLEW = 170, 130         # degrees a second, pan and tilt, for movement that is meant to be smooth
WIDE = 75               # degrees of lean that scenes use where there is no limit
LEAN, LOWEST = 60, 85    # degrees a scene that says lean= goes over at the most: with no limit set, and whatever the limit
DWELL = 1.2             # seconds a colour wheel stays put at the least, while a scene plays


def hold(prof, mem, col, dim, now, turn=None, dwell=DWELL):
    """The slot a colour wheel should be on for a scene's colour, or None before there is one. A wheel cannot follow
    every beat, so it changes now and then, and on the instant the scene does. It ignores what is nearly dark.
    turn: for a head that jumps, whether it does so now: the wheel then turns in the same dark moment, and at no other."""
    rgb = display_rgb(col)
    if max(rgb) * dim > .1:
        want = prof._pick(rgb, True, mem.setdefault("ask", {}), now)
        if mem.get("want") != want:
            mem["want"], mem["want_at"] = want, now
        due = now - mem.get("slot_at", now) >= dwell and (now == mem["want_at"] or now - mem["want_at"] > .5) if turn is None else turn or now - mem.get("slot_at", now) > 8
        if mem.get("slot") is None or want != mem["slot"] and due:
            mem["slot"], mem["slot_at"] = want, now
    return mem.get("slot")


def cover(prof, mem, chans, pan, tilt, jumpy, now, by_hand=False):
    """Whether to keep a light dark just now: while a gobo or colour wheel turns to its new place, which shows
    everything on the way, or a head is sent across the room. The times are measured on a real one, with some to spare."""
    until = mem.get("hide", 0.0)
    for role, base, each in (("gobo", .7, .08), ("gobo2", .8, .08), ("wheel", .3, .08)):
        if role not in prof.where or not prof.slots.get(role):
            continue
        v = chans[prof.where[role]]
        was, mem["at_" + role] = mem.get("at_" + role, v), v
        if was != v:
            wide = next((s["to"] - s["from"] + 1 for s in prof.slots[role] if s["from"] <= v <= s["to"]), 8)
            quick = by_hand and role == "wheel" and now - mem.get("turned", -9.0) < 1       # somebody is running through the colours
            if role == "wheel":
                mem["turned"] = now
            if not quick:
                until = max(until, now + base + each * min(abs(v - was) / wide, 7))
    aim, mem["aim"] = mem.get("aim"), (pan, tilt)
    if jumpy and aim:
        turn, lean = abs(pan - aim[0]) * prof.move["pan"], abs(tilt - aim[1]) * prof.move["tilt"]
        if turn > 14 or lean > 8:               # what its motors need, less the last bit, where it hardly moves any more
            until = max(until, now + min(max(.55 + turn / 300 if turn > 14 else 0, .45 + lean / 110 if lean > 8 else 0), 2.0))
    mem["hide"] = until if until < now + 3 else 0.0
    return now < mem["hide"]


def rest(prof, mem, mine, was, beam, glide):
    """Where a head that has been switched off stays, (pan, tilt, beam): as it was when it stopped, with nothing left turning.
    Aiming it or changing its beam by hand still works. `was`: where it pointed, `glide`: how a move by hand gets there."""
    hand = (mine.get("pan", .5), mine.get("tilt", .5), dict(mine.get("beam") or {}))
    held = mem.get("held")
    if held is None:
        held = mem["held"] = {"hand": hand, "aim": was or hand[:2], "beam": mem.get("beam", beam), "moved": False}
        if mem.get("wheel") is not None:
            held["beam"] = dict(held["beam"], wheel=mem["wheel"])
    elif held["hand"] != hand:
        held.update(hand=hand, moved=held["moved"] or held["hand"][:2] != hand[:2], beam=held["beam"] if held["hand"][2] == hand[2] else hand[2])
    still = {}
    for k, v in held["beam"].items():
        if k in ("gobo_rot", "gobo2_rot", "prism_rot"):
            continue                            # back to where it does not turn
        if k in ("gobo", "gobo2") and v:
            name = next(iter(prof.slots.get(k, [])[int(v):int(v) + 1]), {}).get("name", "").lower()
            v = 0 if "shak" in name or "scroll" in name else v
        still[k] = v
    return (glide(hand[:2]) if held["moved"] else held["aim"]) + (still,)


class Engine:
    def __init__(self, settings, dmx, lock, on_shuffle=None, audio=None):
        self.s = settings          # the controller's live settings dict
        self.dmx = dmx
        self.lock = lock           # the controller's lock; guards settings
        self.on_shuffle = on_shuffle   # called when the engine itself changes what is playing
        self.audio = audio         # optional microphone listener
        self.music = 0.0           # how much the music is steering right now, 0..1
        self.beats = 0
        self.push = 0.0            # scene time still to be added for recent beats
        self.warp = 0.0
        self.rng = random.Random()
        self.scene = None
        self.t0 = 0.0
        self.source = None         # what is being rendered: (mode, scene key, fixture count, roles)
        self.was_shuffle = False
        self.shuffle_at = 0.0
        self.shuffle_len = 0.0
        self.phrase0, self.phrase_due, self.phrase_seen = 0, None, 0
        self.bag = []              # shuffle: scenes still to come before any repeats
        self.calm = []             # with fast flashing ruled out: what each light last showed
        self.blend = None          # (colors snapshot, start time, seconds) while crossfading
        self.shown = []            # colors currently displayed, per fixture
        self.out = []              # (color, shutter, dimmer) per fixture, for the preview
        self.master = 0.0
        self.level = 1.0           # the scene's own brightness, eased
        self.tuning = None         # a light being tuned to the room: {"index", "pan", "tilt", "beam", "until"}
        self.identify = {}         # fixture index -> end time
        self.running = False
        self.thread = None
        self.rig_key = None        # the fixture setup the rig below was built for
        self.lights, self.fog = [], []
        self.mounts = []           # per light: how it is mounted and whether it can be aimed, see _place
        self.fences = []           # per light: what keeps it from the sides to avoid, or None
        self.fog_until = 0.0       # end of a manual burst
        self.fog_req = None
        self.fog_t0 = None         # start of the automatic cycle
        self.fogging = False
        self.seq = None            # the show being played: {"key", "pos", "until", "bag", "beats"}
        self.jump = None           # a request from the user: "next", "prev" or a step number
        self.step_index = -1       # which step of the show is playing (-1: no show)
        self.step_left = 0.0       # seconds until the next step
        self.main_key = None       # (scene, light count) the main scene was built for
        self.zs = {}               # groups playing their own scene: name -> [scene key, light count, scene, start]
        self.blackout = False      # everything dark until released (not remembered)
        self.flash_until = 0.0     # everything white until then
        self.pace = Pace(.06)      # how evenly the loop turns
        self.cue = None            # a scene playing over everything for a moment: [scene, until]
        self.cue_req = None        # (scene key, or a draft's {"files", "meta"}, seconds, fog) asked for by a button or a trigger
        self.host = None           # runs scenes whose Python is the user's own (codehost.Host)
        self.scene_err = None      # what is wrong with the scene that is playing: {"key", "err", "line", "file"}
        self.cast = []             # a stage.Light for each light: where it is, for the scenes
        self.cast_of = (None,) * 4
        self.mem = {}              # light id -> what its definition remembers: where a colour wheel is
        self.wall = None           # gives {"hour", "weekday", "sunrise", "sunset"} where the controller is
        self.wall_is = (-1e9, {})
        self.puff = [0.0, 0.0, 1.0]   # fog a scene asked for: when it ends, when the machine has rested, how hard
        self.seen = []             # where each has got to by now: the motors take their time
        self.aims = []             # where each light is told to point now: (pan, tilt)
        self.beams = []            # ...with which zoom, gobo and so on
        self.glide = None          # (aims to leave from, start, seconds) while heads move to where they were told
        self.step_aim = None       # the aim preset the show's step last asked for
        self.tests = {}            # channel being tried out by hand, from 0 -> (value, until)

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._loop, name="engine", daemon=True)
        self.thread.start()

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)

    def flash(self, index, seconds=2.5):
        self.identify[index] = time.monotonic() + seconds

    def fog_burst(self, seconds):
        self.fog_req = seconds     # picked up by the render loop, which owns the clock

    def go(self, where):
        self.jump = where          # likewise

    def hit(self, key, seconds, fog=False):
        self.cue_req = (key, seconds, fog)

    def reload(self):
        """The code or the layers of a scene changed: start whatever is playing afresh."""
        self.scene, self.main_key, self.source, self.zs, self.scene_err = None, None, (), {}, None

    def move_over(self, seconds):
        """Heads are about to be told to point elsewhere: go there over this long."""
        self.glide = (list(self.aims), time.monotonic(), seconds) if seconds > 0 else None

    def test(self, first, values, seconds):
        """Hold channels (counted from 0) at raw values for a while, whatever is playing."""
        until, tests = time.monotonic() + seconds, dict(self.tests)
        for k, v in enumerate(values):
            if v is None:
                tests.pop(first + k, None)
            else:
                tests[first + k] = (v, until)
        self.tests = tests

    def _cast(self, which):
        """The lights a scene plays on, numbered from 0."""
        out = []
        for k, i in enumerate(which):
            a = self.cast[i]
            b = stage.Light.__new__(stage.Light)
            for f in stage.Light.__slots__:
                setattr(b, f, getattr(a, f))
            b.i = k
            out.append(b)
        return out

    def _place(self, n, meta, room):
        """Work out where everything is, when that has changed. Returns whether it had."""
        if self.cast_of[0] is meta and self.cast_of[1] is room and self.cast_of[2] is self.lights and self.cast_of[3] is self.s.get("aims") and len(self.cast) == n:
            return False
        self.cast_of = (meta, room, self.lights, self.s.get("aims"))
        self.cast, self.mounts, self.fences = [], [], []
        for i in range(n):
            m = meta[i] if i < len(meta) else {}
            prof = self.lights[i][1]
            head = "pan" in prof.where or "tilt" in prof.where
            pos, rot = stage.place(i, n, room, m, prof)
            self.cast.append(stage.Light(i, m.get("id", ""), m.get("name", ""), m.get("zone", ""), pos, room, head, list(prof.can), rot,
                                         (m.get("pan", .5), m.get("tilt", .5)), {a["name"]: dict({k: a["lights"][m["id"]][k] for k in ("pan", "tilt")}, **a["lights"][m["id"]].get("beam") or {})
                                                                                 for a in self.s.get("aims") or [] if m.get("id") in a["lights"]}, prof.kit))
            self.mounts.append((pos, rot, prof.move, m.get("flip") or (), head))
            self.fences.append(stage.Fence(rot, prof.move, m.get("flip") or (), m["avoid"], m.get("limit") or ()) if head and m.get("avoid") else None)
        return True

    def _now(self, now, au):
        """What scenes are told of the world around them: see scenes.Now."""
        s = self.s
        if not 0 <= now - self.wall_is[0] < 5:
            t = time.localtime()
            try:
                wall = self.wall() if self.wall else None
            except Exception as e:
                wall = print("time:", e, flush=True)
            self.wall_is = (now, wall or {"hour": round(t.tm_hour + t.tm_min / 60, 2), "weekday": t.tm_wday})
        hears = au is not None and au.active(now)
        return dict(self.wall_is[1], bpm=round(60 / au.period * s.get("beat_mult", 1.0)) if hears and self.music > .5 and au.period else None,
                    lively=au.lively(now) if hears else None, cc=getattr(getattr(self, "midi", None), "cc", {}), palette=[list(c) for c in s.get("palette") or []],
                    fog=bool(self.fog and s.get("fog_cues") and s["on"] and s.get("fog_level") and now >= self.puff[1]), fogging=self.fogging,
                    no_strobe=bool(s.get("no_strobe")), no_uv=bool(s.get("no_uv")))

    def _safe(self, buf, uv_ok, calm):
        """Keep the safety settings, for channels that came from elsewhere."""
        for addr, prof in self.lights:
            if not uv_ok and "uv" in prof.where:
                buf[addr - 1 + prof.where["uv"]] = 0
            if calm and prof.strobe:
                buf[addr - 1 + prof.where["strobe"]] = prof.strobe[0]

    def flash_for(self, seconds):
        """White for that long; 0 ends it, but never before a tap has had time to show on every unit."""
        now = time.monotonic()
        if seconds:
            self.flash_from, self.flash_until = now, now + seconds
        else:
            self.flash_until = min(self.flash_until, max(now, getattr(self, "flash_from", 0.0) + FLASH_MIN))

    def led(self, universe, channels):
        """A leader's frame for this controller's own adapter has just arrived: put it out at once,
        with the safety settings applied, rather than at the next turn of the loop."""
        if universe != (self.s.get("artnet_in") or {}).get("universe", 0):
            return
        buf = bytearray(channels)
        uv_ok, calm = not self.s.get("no_uv"), bool(self.s.get("no_strobe"))
        for addr, prof in list(self.lights):
            if addr + prof.n - 1 > 512:
                continue
            if not uv_ok and "uv" in prof.where:
                buf[addr - 1 + prof.where["uv"]] = 0
            if calm and prof.strobe:
                buf[addr - 1 + prof.where["strobe"]] = prof.strobe[0]
        now = time.monotonic()
        for ch, (v, until) in self.tests.items():
            if ch < 512 and now < until:
                buf[ch] = v
        self.dmx.set_universe(buf)

    def stage(self):
        """What the 3D view needs beyond the colours: for each light, where it points (0..1 each),
        how fast it strobes (or null), and its zoom, gobo and so on."""
        out, aims, beams = list(self.out), list(self.seen), list(self.beams)
        rate = lambda sh: None if sh is None else round((sh - SC.STROBE_SLOW) / (SC.STROBE_FAST - SC.STROBE_SLOW), 2)   # noqa: E731
        return [[round(a[0], 4), round(a[1], 4), rate(o[1]), {k: v if isinstance(v, list) else round(v, 3) for k, v in b.items()} if b else 0] for a, o, b in zip(aims, out, beams)]

    def preview(self):
        """[[r, g, b, strobing]] per fixture, 0..255, as currently output."""
        res = []
        for col, sh, dim in list(self.out):
            r, g, b = display_rgb(col)
            res.append([round(r * dim * 255), round(g * dim * 255), round(b * dim * 255), 0 if sh is None else 1])
        return res

    def _beat(self, au, now):
        """The beat as the scenes are to follow it: (a rising count, seconds since the last one).
        The tempo found may be twice or half the one the music is felt at, and no ear can say
        which, so the user can have every other beat, or one in between as well."""
        mult = self.s.get("beat_mult", 1.0)
        if mult not in (.5, 2.0):
            mult = 1.0
        pos = au.position(now) * mult
        return pos, (pos - math.floor(pos)) * au.period / mult

    # ---- changing with the music
    def _phrase(self, now, due, wait):
        """Whether to move on to the next scene now, for a change that falls due at `due` after
        `wait` seconds. While music is followed and its tempo is known, the change is moved to
        the nearest beat that is a whole number of four-bar blocks on from the last change (one
        bar, or one beat, for waits too short for that), so the lights turn over with the music
        and not across it. A MIDI clock says where the bars are. A microphone does not, so there
        the blocks are counted from the last change: on the beat always, on the phrase when the
        first change was. With no tempo to go by, it is the plain timer."""
        au = self.audio
        if not (au and self.music > .5 and au.active(now)
                and (now < au.clock_until or now < au.tap_until or now < au.lent_until or au.locked >= 4)):
            self.phrase_due = None
            return now >= due
        n = 16 if wait >= 12 * au.period else 4 if wait >= 3 * au.period else 1
        half = n * au.period / 2 if n > 1 else 0.0
        if now < due - half:
            return False
        if now >= due + half + 1.5:             # the beats stopped coming
            return True
        if self.phrase_due != due:              # just come into reach: wait for a beat to land
            self.phrase_due, self.phrase_seen = due, au.beats
            return False
        if au.beats == self.phrase_seen:
            return False
        self.phrase_seen = au.beats
        if now < au.clock_until:
            return (au.beats - au.bar0) % n == 1 % n
        return (au.beats - self.phrase0) % n == 0

    def _phrase_mark(self):
        """A change has just been made: blocks are counted from here."""
        self.phrase0, self.phrase_due = (self.audio.beats if self.audio else 0), None

    # ---- shuffle
    def _shuffle_wait(self):
        if self.s.get("dwell"):
            return float(self.s["dwell"])
        w = 75 * (15 / 75) ** self.s["speed"]  # 75s when calm .. 15s at full energy
        return w * self.rng.uniform(.7, 1.3)

    def _shuffle_next(self, now):
        self.shuffle_len = self._shuffle_wait()
        self.shuffle_at = now + self.shuffle_len

    def _shuffle_pick(self):
        s = self.s
        hidden, favs = s.get("hidden") or [], s.get("favs") or []
        every = [c for c in scenedata.listing(s.get("scene_lib")) if c["key"] not in hidden and c["key"] != s["scene"]]
        group = next((c["group"] for c in scenedata.listing(s.get("scene_lib")) if c["key"] == s["scene"]), None)
        # scenes played by MIDI notes are dark without any: left out unless notes have come in lately
        md = getattr(self, "midi", None)
        hits = list(md.hits) if md else []
        if not (hits and time.monotonic() - hits[-1][2] < MIDI_LATELY):
            every = [c for c in every if not c.get("midi")]
        au = self.audio             # likewise scenes that only follow sound, with no microphone to hear any
        if not (au and (au.status == "ok" or time.monotonic() < au.lent_until)):
            every = [c for c in every if not c.get("mic")]
        movers = bool(s.get("movers")) and any(m[4] for m in self.mounts)
        if movers:
            every = [c for c in every if c.get("mover")]
        pool = [c["key"] for c in every if c["key"] in favs] if s.get("shuffle_favs") and favs else []
        if movers:                             # from every group: there are not many in each
            pool = pool or [c["key"] for c in every if c["shuffle"]]
        pool = pool or [c["key"] for c in every if c["group"] == group and c["shuffle"]]
        self.bag = [k for k in self.bag if k in pool]
        if not self.bag:                       # everything has had its turn: deal again
            self.bag = pool[:]
            self.rng.shuffle(self.bag)
        return self.bag.pop() if self.bag else None

    # ---- shows
    def _sequence(self, show, now):
        """Walk the show. Returns (the step that is playing or None, whether anything changed)."""
        s = self.s
        steps = show["steps"]
        ok = [i for i, st in enumerate(steps) if scenedata.known(st["scene"], s.get("scene_lib"))]
        jump, self.jump = self.jump, None
        seq = self.seq
        if not ok:
            s["show"] = ""
            return None, True
        if seq is None or seq["key"] != id(show):
            seq = self.seq = {"key": id(show), "pos": -1, "until": 0.0, "bag": [], "beats": None, "dealt": False}
        pos, target = seq["pos"], None
        shuffled = show["order"] == "shuffle"
        # steps marked calm or lively are preferred while the room sounds that way
        au = self.audio
        mood = None if not au or au.status != "ok" and not au.active(now) else "lively" if au.lively(now) else "calm"
        fits = lambda i: mood is None or steps[i].get("mood", "any") in ("any", mood)   # noqa: E731
        every, ok = ok, [i for i in ok if fits(i)] or ok
        if pos >= 0 and jump is None and not fits(pos) and any(fits(i) for i in every):
            seq["off"] = seq.get("off") or now
            if now - seq["off"] > 8:            # the room changed and has stayed changed: move on
                jump = "next"
        else:
            seq["off"] = None
        if isinstance(jump, int):
            target = min(every, key=lambda i: abs(i - jump))
        elif pos < 0:
            target = ok[0]
        elif jump == "prev":
            target = max([i for i in ok if i < pos] or ok)
        elif jump == "next" or self._phrase(now, seq["until"], seq.get("secs", 0.0)):
            if shuffled:
                seq["bag"] = [i for i in seq["bag"] if i in ok]
                if not seq["bag"]:              # every step has had its turn: deal again
                    bag = ok[:] if seq["dealt"] else [i for i in ok if i != pos] or ok[:]
                    self.rng.shuffle(bag)
                    if bag[-1] == pos and len(bag) > 1:     # never the same step twice running
                        bag[0], bag[-1] = bag[-1], bag[0]
                    seq["bag"], seq["dealt"] = bag, True
                target = seq["bag"].pop()
            else:
                later = [i for i in ok if i > pos]
                if not later and show["order"] == "once" and jump is None:
                    s["show"] = ""              # played through: stay on the last look
                    return None, True
                target = later[0] if later else ok[0]
        if target is None:
            return steps[pos], False
        st = steps[target]
        seq.update(pos=target, until=now + st["secs"], secs=st["secs"], beats=None, off=None)
        self._phrase_mark()
        s["scene"], s["mode"] = st["scene"], "scene"
        if st.get("fog") and s.get("fog"):
            self.fog_until = now + s.get("fog_for", 0)
        return st, True

    def tick(self, now, dt):
        changed = False
        with self.lock:
            s = self.s
            n = len(s["fixtures"])
            au = self.audio
            if au:
                au.tick(now)

            show = next((x for x in s.get("shows") or [] if x["id"] == s.get("show")), None) if s.get("show") else None
            step = None
            if show:
                step, changed = self._sequence(show, now)
                self.step_index = self.seq["pos"] if step else -1
                self.step_left = max(self.seq["until"] - now, 0.0) if step else 0.0
            else:
                if s.get("show"):
                    s["show"], changed = "", True
                self.seq, self.jump, self.step_index, self.step_left = None, None, -1, 0.0
            act = step["speed"] if step and step.get("speed") is not None else s["speed"]
            fade = show["fade"] if step else s.get("fade", XFADE)

            # music: beats push scenes forward and pulse the brightness
            gain = 1.0
            want = 1.0 if au and s.get("music") and au.active(now) else 0.0
            self.music += (want - self.music) * (1 - math.exp(-dt / .4))
            if au and self.music > .01:
                pos, ago = self._beat(au, now)
                if int(pos) != self.beats:
                    self.beats = int(pos)
                    self.push = min(self.push + .22, .6)
                pushed = min(self.push, dt * 2.5)
                self.push -= pushed
                self.warp += pushed * self.music
                env = max(math.exp(-ago / .18), .7 * au.level)
                gain = 1 - self.music * s.get("music_depth", .7) * (1 - env)
                # Two more ways for any scene to move with the sound, each a dimming so that no colour
                # is ever washed out: with the loudness of the room, and with the bass alone.
                if au.status == "ok" or now < au.lent_until:     # only with a microphone: a MIDI clock or a tapped beat has no loudness
                    gain *= 1 - self.music * s.get("music_dyn", 0.0) * .92 * (1 - au.level) ** 1.5
                    gain *= 1 - self.music * s.get("music_kick", 0.0) * .85 * (1 - au.bands[0])

            meta = s.get("lights") or []
            key = (tuple(s["fixtures"]), tuple(s.get("profiles") or ()), repr(s.get("fog")), id(s.get("library")), len(s.get("library") or ()))
            if key != self.rig_key:
                self.rig_key = key
                self.lights, self.fog = profiles.rig(s)
                self.mem = {}
            room = s.get("room") or stage.ROOM
            placed = self._place(n, s.get("lights"), room) if s.get("lights") is not None else self._place(n, meta, room)
            roles = tuple(meta[i]["scenes"] if i < len(meta) else "join" for i in range(n))
            trims = [meta[i]["level"] if i < len(meta) else 1.0 for i in range(n)]
            playing = s["mode"] == "scene"
            lib = s.get("scene_lib")
            zone_of = [meta[i].get("zone", "") if i < len(meta) else "" for i in range(n)]
            over = {z: k for z, k in (s.get("zones") or {}).items() if k and z in zone_of and scenedata.known(k, lib)} if playing else {}
            mine = [i for i in range(n) if roles[i] == "join" and zone_of[i] not in over]      # lights on the main scene
            source = (s["mode"], s["scene"] if playing else None, n, roles if playing else None, tuple(zone_of), tuple(sorted(over.items())))
            if source != self.source:
                self.blend = (list(self.shown), now, fade) if len(self.shown) == n and self.source and fade > 0 else None
                self.source = source
                if not playing:
                    self.scene, self.main_key, self.zs = None, None, {}
                elif self.main_key != (s["scene"], tuple(zone_of[i] for i in mine)) or self.scene is None:
                    self.main_key = (s["scene"], tuple(zone_of[i] for i in mine))
                    self.scene = scenedata.make(s["scene"], max(len(mine), 1), self.rng, lib, self.main_key[1], self._cast(mine), self.host)
                    self.t0 = now
                    self.warp = 0.0
                for z in [z for z in self.zs if z not in over]:
                    del self.zs[z]
                for z, k in over.items():
                    here = [i for i in range(n) if roles[i] == "join" and zone_of[i] == z]
                    if z not in self.zs or self.zs[z][:2] != [k, len(here)]:
                        self.zs[z] = [k, len(here), scenedata.make(k, max(len(here), 1), self.rng, lib, None, self._cast(here), self.host), now]
            elif placed and playing:            # a light was moved or renamed: tell the scenes, which carry on
                for sc, which in [(self.scene, mine)] + [(v[2], [i for i in range(n) if roles[i] == "join" and zone_of[i] == z]) for z, v in self.zs.items()]:
                    if sc is not None and which and len(which) == sc.n:
                        sc.lights = self._cast(which)
            req, self.cue_req = self.cue_req, None
            if req and (isinstance(req[0], dict) or scenedata.known(req[0], lib)):
                joined = [i for i in range(n) if roles[i] == "join"]
                if isinstance(req[0], dict):    # a draft, from the editor
                    sc = self.host.scene("draft", req[0], max(len(joined), 1), self.rng, self._cast(joined))
                else:
                    sc = scenedata.make(req[0], max(len(joined), 1), self.rng, lib, [zone_of[i] for i in joined], self._cast(joined), self.host)
                self.cue = [sc, now + req[1], now]
                self.blend = (list(self.shown), now, .15) if len(self.shown) == n else None
                if req[2] and s.get("fog"):
                    self.fog_until = now + min(req[1], s.get("fog_for", 0) or req[1])
            if self.cue and now >= self.cue[1]:
                self.cue = None
                self.blend = (list(self.shown), now, .6) if len(self.shown) == n else None
            cue = self.cue
            if playing:
                if s["shuffle"] and not show:
                    if not self.was_shuffle:
                        self._shuffle_next(now)
                        self._phrase_mark()
                    if self._phrase(now, self.shuffle_at, self.shuffle_len):
                        self._shuffle_next(now)
                        self._phrase_mark()
                        pick = self._shuffle_pick()
                        if pick:
                            s["scene"], changed = pick, True  # picked up as a source change on the next tick
                self.was_shuffle = s["shuffle"] and not show
                sync = self._beat(au, now)[0] if au and self.music > .5 else None
                sound = [au.level] + list(au.bands) if au and (au.status == "ok" or now < au.lent_until) and au.active(now) else None
                levels = s.get("levels") or {}
                md = getattr(self, "midi", None)
                notes = [(k, v, now - at, serial) for k, v, at, serial in list(md.hits) if now - at < 4] if md else None

                told = self._now(now, au)
                here = SC.Now(told)

                def headed(scene, got, t):
                    """The scene's frame with what it has moving heads do added, unless it aims lights itself."""
                    if not any(x.head for x in scene.lights or ()) or any(len(x) > 2 and x[2] and AIM & x[2].keys() for x in got):
                        return got
                    if not hasattr(scene, "player"):
                        spec = scenedata.heads_of(scene)
                        scene.player = parts.Player(spec, SC.Scene(scene.n, self.rng, scene.lights)) if spec else None
                    if scene.player is None:
                        return got
                    ear = scene.player.ear
                    ear.lights, ear.sync, ear.sound = scene.lights, sync, sound
                    rows = [got[k % len(got)] for k in range(scene.n)]
                    own_beat = getattr(getattr(scene, "parts", [None])[0], "p", None)
                    more = scene.player(t, act, [display_rgb(x[0]) for x in rows], own_beat)
                    return [(x[0], x[1], dict((x[2] if len(x) > 2 else None) or {}, part=m)) if m else x for x, m in zip(rows, more)]

                def play(scene, t, label):
                    scene.now = told if hasattr(scene, "host") else here
                    scene.sync, scene.sound, scene.notes = sync, sound, notes
                    scene.knobs = (s.get("knob_a", .5), s.get("knob_b", .5))
                    try:
                        got = scene.frame(t, act)
                        if scene.asked:
                            (secs, hard), scene.asked = scene.asked, None
                            if told["fog"] and now >= self.puff[1]:
                                self.puff = [now + secs, now + secs + max(secs, 10.0), hard]
                        try:
                            return got if cue else headed(scene, got, t)
                        except Exception as e:      # the colours play on without it
                            print("heads error:", label, e, flush=True)
                            scene.player = None
                            return got
                    except Exception as e:
                        print("scene error:", label, e, flush=True)
                        return [(SC.BLACK, None)] * n
                if cue:                         # one scene over every light that plays scenes
                    feeds = {None: [play(cue[0], now - cue[2], "cue"), 0, 1.0]}
                else:
                    feeds = {None: [play(self.scene, now - self.t0 + self.warp, s["scene"]), 0, None]}
                    for z, (k, _, sc, t0) in self.zs.items():
                        feeds[z] = [play(sc, now - t0 + self.warp, k), 0, levels.get(k, 1.0)]
                bad = getattr(cue[0] if cue else self.scene, "error", None)
                if bad and not cue and s["scene"] in SC.SCENE_BY_KEY:      # the user's version of a built-in scene fails: play the original
                    self.scene = SC.SCENE_BY_KEY[s["scene"]](max(len(mine), 1), self.rng, self._cast(mine))
                if bad or cue is None and not (self.scene_err and self.scene_err["key"] == s["scene"]):
                    err = dict(bad, key="draft" if cue else s["scene"]) if bad else None
                    if err != self.scene_err:
                        self.scene_err, changed = err, True
                pal = [tuple(c) for c in (step.get("palette") if step and step.get("palette") else (s.get("palettes") or {}).get(s["scene"]) or s.get("palette")) or []]
                frame, own = [], [None] * n     # own: a light's scene brightness, where it is not the main scene's
                for i, role in enumerate(roles):
                    if role == "join":
                        feed = feeds[zone_of[i] if zone_of[i] in feeds else None]
                        item = feed[0][feed[1] % len(feed[0])]
                        col, sh = item[0], item[1]
                        feed[1] += 1
                        own[i] = feed[2]
                        frame.append((recolour(col, pal) if pal and not cue else col, sh, item[2] if len(item) > 2 else None))
                    elif role == "hold":
                        frame.append((tuple(s["colors"][i]), None, None))
                    else:
                        frame.append((SC.BLACK, None, None))
                want_level = step["level"] if step and step.get("level") is not None else levels.get(s["scene"], 1.0)
            else:
                self.was_shuffle = False
                sh = strobe_shutter(s["strobe"])
                frame = [(tuple(c), sh, None) for c in s["colors"][:n]]
                if len(self.shown) == n and not self.blend:  # glide to a newly picked colour
                    a = 1 - math.exp(-dt / .08)
                    frame = [(SC.lerp(old, c, a), sh, None) for old, (c, sh, _) in zip(self.shown, frame)]
                if cue:                         # a cue plays over a picked colour too, then the colour comes back
                    try:
                        hit = cue[0].frame(now - cue[2], act)
                        frame = [(tuple(hit[i % len(hit)]) + (None,))[:3] for i in range(n)]
                    except Exception as e:
                        print("scene error: cue", e, flush=True)
                want_level = 1.0
                own = [None] * n
            target = s["master"] if s["on"] and not self.blackout else 0.0
            self.move_p = (getattr(self, "move_p", 0.0) + dt * (.25 + 2.5 * s["speed"])) % (200 * math.pi)
            uv_ok = not s.get("no_uv")
            calm, calmed = bool(s.get("no_strobe")), []
            group_level = s.get("zone_levels") or {}
            trims = [v * group_level.get(z, 1.0) if group_level and z else v for v, z in zip(trims, zone_of)]
            want_aim = step.get("aim") if step else None
            if want_aim != self.step_aim:       # this step sends the heads somewhere, or lets them go back
                self.step_aim = want_aim
                self.move_over(fade)
            preset = next((x["lights"] for x in s.get("aims") or [] if x["id"] == want_aim), {}) if want_aim else {}
            sets = [preset.get(m.get("id")) or m for m in meta[:n]] + [{}] * (n - len(meta))
            aims = [(p.get("pan", .5), p.get("tilt", .5), (meta[i].get("extra") if i < len(meta) else None) or {}, p.get("beam") or {}) for i, p in enumerate(sets)]
            fog_level, every, length = s.get("fog_level", 0.0), s.get("fog_every", 0), s.get("fog_for", 0)
            if not (every and s["on"]):
                self.fog_t0 = None              # the timer only runs while the lights are on
            elif self.fog_t0 is None:
                self.fog_t0 = now - length      # switched on: wait one interval before the first puff
            auto = self.fog_t0 is not None and (now - self.fog_t0) % every < length
            puff = getattr(self.scene, "fog", None) if playing and s["on"] and s.get("fog_cues") else None
            if puff and (now - self.t0 + puff[1]) % puff[0] < puff[1]:
                auto = True                     # the scene asks for a puff

        if self.blend:
            old, t0, secs = self.blend
            k = (now - t0) / secs
            if k >= 1:
                self.blend = None
            else:
                e = k * k * (3 - 2 * k)
                frame = [(SC.lerp(oc, c, e), sh if k > .5 else None, more) for oc, (c, sh, more) in zip(old, frame)]
        self.shown = [x[0] for x in frame]
        glide = 1.0
        if self.glide:
            glide = (now - self.glide[1]) / self.glide[2]
            if glide >= 1 or len(self.glide[0]) != n:
                self.glide, glide = None, 1.0
            else:
                glide = max(glide, 0.0)
                glide = glide * glide * (3 - 2 * glide)

        self.master += (target - self.master) * (1 - math.exp(-dt / (.03 if self.blackout else .12)))
        if abs(target - self.master) < .003:
            self.master = target
        self.level += (want_level - self.level) * (1 - math.exp(-dt / max(fade / 3, .1)))
        if abs(want_level - self.level) < .003:
            self.level = want_level

        buf = bytearray(512 * UNIVERSES)        # the adapter's universe, then one for each unit on the network
        out, pointed, beamed, seen = [], [], [], []
        tuning = self.tuning
        if tuning and (now >= tuning["until"] or self.blackout):
            tuning = self.tuning = None
        for i, ((addr, prof), (col, sh, more)) in enumerate(zip(self.lights, frame)):
            dim = self.master * trims[i]
            if not playing:
                dim *= gain
            elif roles[i] == "join":
                dim *= gain * (self.level if own[i] is None else own[i])
            if now < self.flash_until:
                col, sh, dim = SC.WHITE, None, 1.0
            until = self.identify.get(i)
            if until is not None:
                if now >= until:
                    del self.identify[i]
                else:
                    col, sh, dim = (SC.WHITE if int(now * 4) % 2 == 0 else SC.BLACK), None, max(dim, .6)
            rate = None if sh is None else (sh - SC.STROBE_SLOW) / (SC.STROBE_FAST - SC.STROBE_SLOW)
            pan, tilt, extra, beam = aims[i]
            pos, rot, reach, flip, head = self.mounts[i]
            turn, jumpy, slow, dwell, mine = None, False, False, DWELL, meta[i] if i < len(meta) else {}
            fence = self.fences[i]
            if more and "part" in more:         # what the scene has moving heads do
                more = dict(more)
                part = more.pop("part")
                if mine.get("follow", True):
                    dim *= part["level"]
                    turn, dwell = part.get("now"), part["colour"]
                    if head and ("at" in part or "lean" in part) and not (step and (step.get("aim") or step.get("move"))) and mine.get("move", "still") == "still":
                        k, jumpy, slow = mine.get("amount", .7) / .7, part["leap"], not part["leap"]
                        if "lean" in part:
                            more["lean"] = [v * k for v in part["lean"]]
                        else:
                            more["at"] = [min(max(a + (b - a) * k, 0.0), room[w]) for a, b, w in zip(part["rest"], part["at"], "whd")]
                    more = dict({k: v for k, v in part.items() if k not in parts.PRIVATE}, **more)
            if more and head:                   # the scene has something to say about where it points
                sign_p, sign_t = (-1 if "pan" in flip else 1), (-1 if "tilt" in flip else 1)
                if "at" in more:
                    pan, tilt = stage.aim(pos, rot, more["at"], reach, flip, self.aims[i] if i < len(self.aims) else (.5, .5))
                elif "lean" in more:            # the whole of what its owner allows is there to use
                    way = stage.over(rot, more["lean"], min(mine["limit"][0] if mine.get("limit") else LEAN, LOWEST))
                    pan, tilt = stage.aim((0, 0, 0), rot, way, reach, flip, self.aims[i] if i < len(self.aims) else (.5, .5))
                pan, tilt = more.get("pan", pan), more.get("tilt", tilt)
                if mine.get("limit") and AIM & more.keys() and "lean" not in more:       # a movement shrinks to fit the limit, where cutting it off would leave it stuck there
                    tilt = .5 + (tilt - .5) * min(mine["limit"][0] / WIDE, 1.0)
                if fence:
                    pan, tilt = fence(pan, tilt, AIM & more.keys())
                if slow and i < len(self.aims) and self.mem.get(i, {}).get("aim"):      # passing overhead asks for a quick turn that no motor can do
                    pan, tilt = (a + min(max(b - a, -v * dt / reach[k]), v * dt / reach[k]) for a, b, k, v in zip(self.aims[i], (pan, tilt), ("pan", "tilt"), SLEW))
                pan += sign_p * more.get("turn", 0) / reach["pan"]
                tilt += sign_t * more.get("nod", 0) / reach["tilt"]
            if more:
                if "ch" in more:
                    extra = dict(extra, **{str(k): v for k, v in prof.by_hand(more["ch"]).items()})
                mine_too = {k: prof.slot(k, v) for k, v in more.items() if k in prof.can}
                beam = dict(beam, **mine_too) if mine_too else beam
            move = step["move"] if step and step.get("move") else meta[i].get("move", "still") if i < len(meta) else "still"
            if head and glide < 1:
                pan, tilt = (a + (b - a) * glide for a, b in zip(self.glide[0][i], (pan, tilt)))
            if move != "still" and not (more and head and len(AIM & more.keys())):                 # a moving head sways around where it is aimed
                a, p = .5 * meta[i].get("swing", .5), self.move_p + .5 * i
                pan += a * {"circle": math.cos(p), "sweep": math.sin(p), "eight": math.sin(p)}.get(move, 0)
                tilt += a * {"circle": math.sin(p), "nod": math.sin(p), "eight": .5 * math.sin(2 * p)}.get(move, 0)
            if calm:                            # safety: no strobing, and nothing may flash faster than about three times a second
                want = tuple(min(max(c, 0.0), 1.0) * dim for c in col)
                was = self.calm[i] if i < len(self.calm) else want
                most = dt / CALM
                col = tuple(w + min(max(x - w, -most), most) for w, x in zip(was, want))
                calmed.append(col)
                rate, sh, dim = None, None, 1.0
            mem = self.mem.setdefault(i, {})
            if head and not tuning and (not s["on"] or self.blackout or s["master"] <= 0 or trims[i] <= 0 or roles[i] == "off"):
                ease = lambda to: tuple(a + (b - a) * glide for a, b in zip(self.glide[0][i], to)) if glide < 1 else to       # noqa: E731, B023
                pan, tilt, beam = rest(prof, mem, mine, self.aims[i] if i < len(self.aims) else None, beam, ease)
                extra, jumpy = (meta[i].get("extra") if i < len(meta) else None) or {}, False
            else:
                jumpy = mem.pop("held", None) is not None or jumpy         # back on: it gets to its place in the dark
                mem["beam"] = beam
            if tuning:                          # one light shows a pattern in white, held still; the rest are dark to see it by
                rate, extra, jumpy, dim = None, {}, False, 0.0
                if tuning["index"] == i:
                    col, dim, pan, tilt, beam = SC.WHITE, .6, tuning["pan"], tuning["tilt"], dict(tuning["beam"], ring=0.0)
                    if prof.wheel:
                        beam["wheel"] = 0
            pan, tilt = min(max(pan, 0.0), 1.0), min(max(tilt, 0.0), 1.0)
            if head and mine.get("limit"):      # as far as the user lets it go, whatever is playing
                tilt, pan = (min(max(v, .5 - most / reach[k], 0.0), .5 + most / reach[k], 1.0) for v, k, most in ((tilt, "tilt", mine["limit"][0]), (pan, "pan", mine["limit"][1])))
            if fence and not (tuning and tuning.get("free")):          # and never towards a side to avoid
                was = self.aims[i] if i < len(self.aims) else None
                if was and max(abs(x - y) for x, y in zip(was, fence(*was))) > .001:       # it was somewhere it may no longer be: back in the dark
                    jumpy = True
                pan, tilt = fence(pan, tilt, bool(more) or move != "still")
            if not tuning:
                beam = tune.settle(prof, mine.get("tune"), pan, tilt, beam)
            if calm and prof.ring and isinstance(beam.get("ring"), (list, tuple)):
                beam = {k: v for k, v in beam.items() if k != "ring"}       # only the look itself has been slowed down
            loud = now < self.flash_until or until is not None or bool(tuning)        # asked to be seen: not the moment to hide anything
            if playing and not loud and prof.wheel and not prof.mixes and beam.get("wheel") is None:
                slot = hold(prof, mem, col, dim, now, turn, dwell)
                beam = beam if slot is None else dict(beam, wheel=slot)
            chans = bytearray(prof.light(col, rate, dim, now, pan, tilt, uv_ok, beam, mem))
            if cover(prof, mem, chans, pan, tilt, jumpy, now, not playing) and not loud:       # dark while a wheel turns or the head crosses the room
                if "dimmer" in prof.where:      # an LED ring stays lit
                    for k in [prof.where[r] for r in ("dimmer", "dimmer_fine") if r in prof.where] + [k for k, r in prof.more if r == "dimmer"]:
                        chans[k] = 0
                else:
                    chans = bytearray(prof.light(col, None, 0.0, now, pan, tilt, uv_ok, beam, mem))
                dim = 0.0
            if "shown" in mem:          # a colour wheel shows the colour it has, not the one asked for
                col = SC.scale(mem["shown"] + (0.0, 0.0, 0.0), min(max(display_rgb(col)), 1.0))
            for ch, v in extra.items():         # channels with no role, set by hand for this light
                if int(ch) in prof.held:
                    chans[int(ch)] = v
            buf[addr - 1:addr - 1 + prof.n] = chans
            if prof.wheel and "wheel" in mem:   # for the page: the slot the wheel is on
                beam = dict(beam, wheel=mem["wheel"])
            if prof.ring:                       # for the picture: what the ring shows
                beam = dict(beam, ring=[round(255 * v) for v in mem["ring"]])
            out.append((col, sh, dim))
            pointed.append((pan, tilt))
            seen.append(mem.setdefault("motors", stage.Motors())((pan, tilt), reach, dt) if head else (pan, tilt))
            beamed.append(beam)
        self.out, self.calm, self.aims, self.beams, self.seen = out, calmed, pointed, beamed, seen
        req, self.fog_req = self.fog_req, None
        if req is not None:
            self.fog_until = now + req
        scene_fog = now < self.puff[0] and s["on"] and s.get("fog_cues") and (playing or cue is not None)
        if scene_fog and not (auto or now < self.fog_until):
            fog_level *= self.puff[2]
        self.fogging = bool(self.fog) and fog_level > 0 and bool(auto or now < self.fog_until or scene_fog)
        for addr, prof in self.fog:
            buf[addr - 1:addr - 1 + prof.n] = prof.fog(fog_level if self.fogging else 0.0)
        art, taken, led_now = getattr(self, "artnet", None), "", False
        if art and art.listen:                  # a leader, or other lighting software, is driving: its channels go out instead of ours
            follow = self.s.get("artnet_in") or {}
            base = follow.get("universe", 0)
            for k in range(UNIVERSES):
                ext = art.external(base + k, time.monotonic())
                if ext:
                    led_now = led_now or (k == 0 and art.on_dmx is not None)
                    buf[512 * k:512 * k + 512] = ext
                    taken = art.source(time.monotonic()) or "the network"
            if taken:                           # the safety settings still hold, where a fixture's channels say what they are
                self._safe(buf, uv_ok, calm)
            elif follow.get("alone") == "dark":  # a follower that only ever plays what it is sent
                buf[:] = bytes(len(buf))
        self.taken = taken
        if self.tests:                          # channels being tried out by hand win over everything but safety
            self.tests = {ch: x for ch, x in self.tests.items() if now < x[1]}
            for ch, (v, _) in self.tests.items():
                buf[ch] = v
            self._safe(buf, uv_ok, calm)
        if not led_now:                 # a leader's frames go out as they arrive (see led); writing here as well
            self.dmx.set_universe(buf)  # could put an older frame back over a newer one, which shows as a flicker
        if getattr(self, "artnet", None):
            for k in range(len(self.s.get("units") or [])):
                self.artnet.send(k, buf[512 * (k + 1):512 * (k + 2)])
        self.wire2 = bytes(buf[512:])
        if changed and self.on_shuffle:
            self.on_shuffle()

    def _loop(self):
        period = 1.0 / FPS
        last = time.monotonic()
        while self.running:
            now = time.monotonic()
            self.pace.mark(now)
            try:
                self.tick(now, min(now - last, .5))
            except Exception as e:
                print("engine error:", repr(e), flush=True)
            last = now
            time.sleep(max(0.002, period - (time.monotonic() - now)))
