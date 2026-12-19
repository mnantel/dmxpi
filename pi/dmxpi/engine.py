"""Render loop: turns the controller's settings into a DMX universe ~30 times a second.

Scenes and colours are worked out as a six-colour mix, a strobe rate and a brightness per
light; each light's definition (profiles.py) turns that into its own channels.
"""
import math
import random
import threading
import time

from . import profiles
from . import scenedata
from . import scenes as SC

FPS = 30
XFADE = 1.2          # crossfade when the look changes (seconds)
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


class Engine:
    def __init__(self, settings, dmx, lock, on_shuffle=None, audio=None):
        self.s = settings          # the controller's live settings dict
        self.dmx = dmx
        self.lock = lock           # the controller's lock; guards settings
        self.on_shuffle = on_shuffle
        self.audio = audio         # optional microphone listener
        self.music = 0.0           # how much the music is steering right now, 0..1
        self.beats = 0
        self.push = 0.0            # scene time still to be added for recent beats
        self.warp = 0.0
        self.rng = random.Random()
        self.scene = None
        self.t0 = 0.0
        self.source = None         # what is being rendered: (mode, scene key, fixture count)
        self.was_shuffle = False
        self.shuffle_at = 0.0
        self.blend = None          # (colors snapshot, start time) while crossfading
        self.shown = []            # colors currently displayed, per fixture
        self.out = []              # (color, shutter, dimmer) per fixture, for the preview
        self.master = 0.0
        self.identify = {}         # fixture index -> end time
        self.running = False
        self.thread = None
        self.rig_key = None        # the fixture setup the rig below was built for
        self.lights, self.fog = [], []
        self.fog_until = 0.0       # end of a manual burst
        self.fog_req = None
        self.fog_t0 = None         # start of the automatic cycle
        self.fogging = False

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

    def preview(self):
        """[[r, g, b, strobing]] per fixture, 0..255, as currently output."""
        res = []
        for col, sh, dim in list(self.out):
            r, g, b = display_rgb(col)
            res.append([round(r * dim * 255), round(g * dim * 255), round(b * dim * 255), 0 if sh is None else 1])
        return res

    def _shuffle_wait(self):
        w = 75 * (15 / 75) ** self.s["speed"]  # 75s when calm .. 15s at full energy
        return w * self.rng.uniform(.7, 1.3)

    def _shuffle_pick(self):
        every = scenedata.listing(self.s.get("scene_lib"))
        group = next((c["group"] for c in every if c["key"] == self.s["scene"]), None)
        pool = [c["key"] for c in every if c["group"] == group and c["shuffle"] and c["key"] != self.s["scene"]]
        return self.rng.choice(pool) if pool else None

    def tick(self, now, dt):
        shuffled = None
        with self.lock:
            s = self.s
            n = len(s["fixtures"])
            # music: beats push scenes forward and pulse the brightness
            gain = 1.0
            au = self.audio
            want = 1.0 if au and s.get("music") and au.active(now) else 0.0
            self.music += (want - self.music) * (1 - math.exp(-dt / .4))
            if au and self.music > .01:
                if au.beats != self.beats:
                    self.beats = au.beats
                    self.push = min(self.push + .22, .6)
                step = min(self.push, dt * 2.5)
                self.push -= step
                self.warp += step * self.music
                env = max(au.pulse(now), .7 * au.level)
                gain = 1 - self.music * (.7 - .7 * env)
            source = (s["mode"], s["scene"] if s["mode"] == "scene" else None, n)
            if source != self.source:
                self.blend = (list(self.shown), now) if len(self.shown) == n and self.source else None
                self.source = source
                if s["mode"] == "scene":
                    self.scene = scenedata.make(s["scene"], n, self.rng, s.get("scene_lib"))
                    self.t0 = now
                    self.warp = 0.0
                else:
                    self.scene = None
            if s["mode"] == "scene":
                if s["shuffle"] and not self.was_shuffle:
                    self.shuffle_at = now + self._shuffle_wait()
                self.was_shuffle = s["shuffle"]
                if s["shuffle"] and now >= self.shuffle_at:
                    self.shuffle_at = now + self._shuffle_wait()
                    shuffled = self._shuffle_pick()
                    if shuffled:
                        s["scene"] = shuffled  # picked up as a source change on the next tick
                try:
                    frame = self.scene.frame(now - self.t0 + self.warp, s["speed"])
                except Exception as e:
                    print("scene error:", s["scene"], e, flush=True)
                    frame = [(SC.BLACK, None)] * n
            else:
                self.was_shuffle = False
                sh = strobe_shutter(s["strobe"])
                frame = [(tuple(c), sh) for c in s["colors"][:n]]
                if len(self.shown) == n and not self.blend:  # glide to a newly picked colour
                    a = 1 - math.exp(-dt / .08)
                    frame = [(SC.lerp(old, c, a), sh) for old, (c, sh) in zip(self.shown, frame)]
            target = s["master"] if s["on"] else 0.0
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
            cue = getattr(self.scene, "fog", None) if s["mode"] == "scene" and s["on"] and s.get("fog_cues") else None
            if cue and (now - self.t0 + cue[1]) % cue[0] < cue[1]:
                auto = True                     # the scene asks for a puff

        if self.blend:
            old, t0 = self.blend
            k = (now - t0) / XFADE
            if k >= 1:
                self.blend = None
            else:
                e = k * k * (3 - 2 * k)
                frame = [(SC.lerp(oc, c, e), sh if k > .5 else None) for oc, (c, sh) in zip(old, frame)]
        self.shown = [c for c, _ in frame]

        self.master += (target - self.master) * (1 - math.exp(-dt / .12))
        if abs(target - self.master) < .003:
            self.master = target

        buf = bytearray(512)
        out = []
        for i, ((addr, prof), (col, sh)) in enumerate(zip(self.lights, frame)):
            dim = self.master * gain
            until = self.identify.get(i)
            if until is not None:
                if now >= until:
                    del self.identify[i]
                else:
                    col, sh, dim = (SC.WHITE if int(now * 4) % 2 == 0 else SC.BLACK), None, max(dim, .6)
            rate = None if sh is None else (sh - SC.STROBE_SLOW) / (SC.STROBE_FAST - SC.STROBE_SLOW)
            buf[addr - 1:addr - 1 + prof.n] = prof.light(col, rate, dim, now)
            out.append((col, sh, dim))
        self.out = out
        req, self.fog_req = self.fog_req, None
        if req is not None:
            self.fog_until = now + req
        self.fogging = bool(self.fog) and fog_level > 0 and (auto or now < self.fog_until)
        for addr, prof in self.fog:
            buf[addr - 1:addr - 1 + prof.n] = prof.fog(fog_level if self.fogging else 0.0)
        self.dmx.set_universe(buf)
        if shuffled and self.on_shuffle:
            self.on_shuffle()

    def _loop(self):
        period = 1.0 / FPS
        last = time.monotonic()
        while self.running:
            now = time.monotonic()
            try:
                self.tick(now, min(now - last, .5))
            except Exception as e:
                print("engine error:", repr(e), flush=True)
            last = now
            time.sleep(max(0.002, period - (time.monotonic() - now)))
