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

from . import profiles
from . import scenedata
from . import scenes as SC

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
UNIVERSES = 8           # this controller's own adapter, and up to seven units on the network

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
        self.identify = {}         # fixture index -> end time
        self.running = False
        self.thread = None
        self.rig_key = None        # the fixture setup the rig below was built for
        self.lights, self.fog = [], []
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
        self.cue_req = None        # (scene key, seconds, fog) asked for by a button or a trigger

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
        self.dmx.set_universe(buf)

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
        pool = [c["key"] for c in every if c["key"] in favs] if s.get("shuffle_favs") and favs else []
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
                    self.scene = scenedata.make(s["scene"], max(len(mine), 1), self.rng, lib, self.main_key[1])
                    self.t0 = now
                    self.warp = 0.0
                for z in [z for z in self.zs if z not in over]:
                    del self.zs[z]
                for z, k in over.items():
                    count = sum(1 for i in range(n) if roles[i] == "join" and zone_of[i] == z)
                    if z not in self.zs or self.zs[z][:2] != [k, count]:
                        self.zs[z] = [k, count, scenedata.make(k, max(count, 1), self.rng, lib), now]
            req, self.cue_req = self.cue_req, None
            if req and scenedata.known(req[0], lib):
                self.cue = [scenedata.make(req[0], max(roles.count("join"), 1), self.rng, lib, [z for z, r in zip(zone_of, roles) if r == "join"]), now + req[1], now]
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

                def play(scene, t, label):
                    scene.sync, scene.sound, scene.notes = sync, sound, notes
                    scene.knobs = (s.get("knob_a", .5), s.get("knob_b", .5))
                    try:
                        return scene.frame(t, act)
                    except Exception as e:
                        print("scene error:", label, e, flush=True)
                        return [(SC.BLACK, None)] * n
                if cue:                         # one scene over every light that plays scenes
                    feeds = {None: [play(cue[0], now - cue[2], "cue"), 0, 1.0]}
                else:
                    feeds = {None: [play(self.scene, now - self.t0 + self.warp, s["scene"]), 0, None]}
                    for z, (k, _, sc, t0) in self.zs.items():
                        feeds[z] = [play(sc, now - t0 + self.warp, k), 0, levels.get(k, 1.0)]
                pal = [tuple(c) for c in (step.get("palette") if step and step.get("palette") else (s.get("palettes") or {}).get(s["scene"]) or s.get("palette")) or []]
                frame, own = [], [None] * n     # own: a light's scene brightness, where it is not the main scene's
                for i, role in enumerate(roles):
                    if role == "join":
                        feed = feeds[zone_of[i] if zone_of[i] in feeds else None]
                        col, sh = feed[0][feed[1] % len(feed[0])]
                        feed[1] += 1
                        own[i] = feed[2]
                        frame.append((recolour(col, pal) if pal and not cue else col, sh))
                    elif role == "hold":
                        frame.append((tuple(s["colors"][i]), None))
                    else:
                        frame.append((SC.BLACK, None))
                want_level = step["level"] if step and step.get("level") is not None else levels.get(s["scene"], 1.0)
            else:
                self.was_shuffle = False
                sh = strobe_shutter(s["strobe"])
                frame = [(tuple(c), sh) for c in s["colors"][:n]]
                if len(self.shown) == n and not self.blend:  # glide to a newly picked colour
                    a = 1 - math.exp(-dt / .08)
                    frame = [(SC.lerp(old, c, a), sh) for old, (c, sh) in zip(self.shown, frame)]
                if cue:                         # a cue plays over a picked colour too, then the colour comes back
                    try:
                        hit = cue[0].frame(now - cue[2], act)
                        frame = [hit[i % len(hit)] for i in range(n)]
                    except Exception as e:
                        print("scene error: cue", e, flush=True)
                want_level = 1.0
                own = [None] * n
            target = s["master"] if s["on"] and not self.blackout else 0.0
            self.move_p = (getattr(self, "move_p", 0.0) + dt * (.25 + 2.5 * s["speed"])) % (200 * math.pi)
            uv_ok = not s.get("no_uv")
            calm, calmed = bool(s.get("no_strobe")), []
            aims = [(meta[i].get("pan", .5), meta[i].get("tilt", .5), meta[i].get("extra") or {}) if i < len(meta) else (.5, .5, {}) for i in range(n)]
            key = (tuple(s["fixtures"]), tuple(s.get("profiles") or ()), repr(s.get("fog")), id(s.get("library")), len(s.get("library") or ()))
            if key != self.rig_key:
                self.rig_key = key
                self.lights, self.fog = profiles.rig(s)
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
                frame = [(SC.lerp(oc, c, e), sh if k > .5 else None) for oc, (c, sh) in zip(old, frame)]
        self.shown = [c for c, _ in frame]

        self.master += (target - self.master) * (1 - math.exp(-dt / (.03 if self.blackout else .12)))
        if abs(target - self.master) < .003:
            self.master = target
        self.level += (want_level - self.level) * (1 - math.exp(-dt / max(fade / 3, .1)))
        if abs(want_level - self.level) < .003:
            self.level = want_level

        buf = bytearray(512 * UNIVERSES)        # the adapter's universe, then one for each unit on the network
        out = []
        for i, ((addr, prof), (col, sh)) in enumerate(zip(self.lights, frame)):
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
            pan, tilt, extra = aims[i]
            move = step["move"] if step and step.get("move") else meta[i].get("move", "still") if i < len(meta) else "still"
            if move != "still":                 # a moving head sways around where it is aimed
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
            chans = bytearray(prof.light(col, rate, dim, now, pan, tilt, uv_ok))
            for ch, v in extra.items():         # channels with no role, set by hand for this light
                if int(ch) in prof.held:
                    chans[int(ch)] = v
            buf[addr - 1:addr - 1 + prof.n] = chans
            out.append((col, sh, dim))
        self.out, self.calm = out, calmed
        req, self.fog_req = self.fog_req, None
        if req is not None:
            self.fog_until = now + req
        self.fogging = bool(self.fog) and fog_level > 0 and (auto or now < self.fog_until)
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
                for addr, prof in self.lights:
                    if not uv_ok and "uv" in prof.where:
                        buf[addr - 1 + prof.where["uv"]] = 0
                    if calm and prof.strobe:
                        buf[addr - 1 + prof.where["strobe"]] = prof.strobe[0]
            elif follow.get("alone") == "dark":  # a follower that only ever plays what it is sent
                buf[:] = bytes(len(buf))
        self.taken = taken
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
