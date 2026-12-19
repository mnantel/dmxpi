"""Render loop: turns the controller's settings into a DMX universe ~30 times a second.

Fixture profile: Eliminator Mega Hex L Par in 17-channel mode:
  1-6 red green blue lime amber uv | 7 colour macro | 8 colour temp | 9 white preset
  10 shutter/strobe | 11 dimmer | 12 dimmer fine | 13 program | 14 speed | 15 fade
  16 dimmer mode | 17 dimmer curve
"""
import math
import random
import threading
import time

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
    def __init__(self, settings, dmx, lock, on_shuffle=None):
        self.s = settings          # the controller's live settings dict
        self.dmx = dmx
        self.lock = lock           # the controller's lock; guards settings
        self.on_shuffle = on_shuffle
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
        cur = SC.SCENE_BY_KEY[self.s["scene"]]
        pool = [c.key for c in SC.SCENES if c.group == cur.group and c.shuffle and c.key != cur.key]
        return self.rng.choice(pool) if pool else None

    def tick(self, now, dt):
        shuffled = None
        with self.lock:
            s = self.s
            n = len(s["fixtures"])
            source = (s["mode"], s["scene"] if s["mode"] == "scene" else None, n)
            if source != self.source:
                self.blend = (list(self.shown), now) if len(self.shown) == n and self.source else None
                self.source = source
                if s["mode"] == "scene":
                    self.scene = SC.SCENE_BY_KEY[s["scene"]](n, self.rng)
                    self.t0 = now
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
                    frame = self.scene.frame(now - self.t0, s["speed"])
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
            fixtures = list(s["fixtures"])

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
        for i, (addr, (col, sh)) in enumerate(zip(fixtures, frame)):
            dim = self.master
            until = self.identify.get(i)
            if until is not None:
                if now >= until:
                    del self.identify[i]
                else:
                    col, sh, dim = (SC.WHITE if int(now * 4) % 2 == 0 else SC.BLACK), None, max(dim, .6)
            vals = [round(min(max(c, 0.0), 1.0) * 255) for c in col]
            #        macro ctemp wpre shutter                                 dimmer           fine prog spd fade dmode curve
            vals += [0, 0, 0, SHUTTER_OPEN if sh is None else sh, round(dim * 255), 0, 0, 0, 0, 0, 0]
            buf[addr - 1:addr - 1 + CHANNELS] = bytes(vals)
            out.append((col, sh, dim))
        self.out = out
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
