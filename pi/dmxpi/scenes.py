"""Animated looks for Eliminator Mega Hex L Par fixtures.

Colors are 6-tuples (red, green, blue, lime, amber, uv), each 0..1.
Each scene returns, per fixture, (color, shutter) where shutter=None means "LEDs on"
or a raw shutter-channel value to use the fixture's built-in strobe.
`act` is the Energy slider, 0..1.
"""
import colorsys
import math

BLACK = (0, 0, 0, 0, 0, 0)
WHITE = (1, 1, 1, 1, 1, 0)
WHITE_UV = (1, 1, 1, 1, 1, 1)
WARM = (1, .55, .15, .2, 1, 0)
ORANGE = (1, .22, 0, 0, 1, 0)
EMBER = (1, .06, 0, 0, .55, 0)
RED = (1, 0, 0, 0, 0, 0)
BLOOD = (1, 0, 0, 0, .12, 0)
PINK = (1, .1, .4, 0, .2, 0)
PURPLE = (.5, 0, 1, 0, 0, 1)
VIOLET = (.2, 0, .5, 0, 0, 1)
TOXIC = (.05, 1, 0, .9, 0, 0)
SICK = (.2, .7, 0, 1, .25, 0)
COLD = (0, .25, 1, 0, 0, .5)
DEEP = (0, .1, 1, 0, 0, .2)
TEAL = (0, 1, .7, .2, 0, 0)
GHOST = (0, .35, .5, .55, 0, .45)
UVC = (0, 0, .12, 0, 0, 1)
STORM = (.7, .8, 1, .7, .2, .3)

STROBE_SLOW, STROBE_FAST = 64, 95  # shutter channel: fixture strobe, slow..fast


def lerp(a, b, t):
    t = min(max(t, 0.0), 1.0)
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def scale(c, k):
    k = min(max(k, 0.0), 1.0)
    return tuple(x * k for x in c)


def add(a, b):
    return tuple(min(1.0, x + y) for x, y in zip(a, b))


def hue(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return (r, g, b, 0, 0, 0)


def palette(colors, x):
    """Smoothly walk through a list of colors; x advances one color per unit."""
    i = int(math.floor(x))
    f = x - i
    f = f * f * (3 - 2 * f)
    return lerp(colors[i % len(colors)], colors[(i + 1) % len(colors)], f)


class Wobble:
    """Smooth pseudo-random signal in -1..1."""

    def __init__(self, rng, speed=1.0):
        self.parts = [(rng.uniform(.6, 1.4) * speed * k, rng.uniform(0, 6.283), 1 / k) for k in (1, 2.3, 4.7)]
        self.norm = sum(w for _, _, w in self.parts)

    def __call__(self, t):
        return sum(math.sin(6.283 * f * t + p) * w for f, p, w in self.parts) / self.norm


class Scene:
    key = name = desc = ""
    group = "ambient"  # ambient | party | spooky
    shuffle = True     # eligible for shuffle
    sync = None        # set by the engine while music is followed: beats heard, as a rising number
    sound = None       # set by the engine while a microphone hears something: [loudness, bass, mids, highs]
    knobs = (.5, .5)   # set by the engine: the two sliders a scene's formulas can read
    notes = None       # set by the engine: MIDI notes played lately, as (note, velocity, seconds ago, number in the order played)

    def __init__(self, n, rng):
        self.n, self.rng = n, rng
        self._lt, self._p, self._boff = None, 0.0, None
        self.setup()

    def setup(self):
        pass

    def clock(self, t, rate):
        """A clock whose speed can change smoothly (call once per frame)."""
        if self._lt is not None:
            self._p += (t - self._lt) * rate
        self._lt = t
        return self._p

    def beats(self, t, rate):
        """A beat counter: the music's while it is being followed, otherwise `rate` beats a second."""
        own = self.clock(t, rate)
        if self.sync is None:
            self._boff = None
            return own
        if self._boff is None:
            self._boff = math.floor(own) - math.floor(self.sync)
        self._p = self.sync + self._boff      # so its own clock carries on from here afterwards
        return self._p

    def frame(self, t, act):
        return [(BLACK, None)] * self.n


# ------------------------------------------------------------------ ambient
class WarmGlow(Scene):
    key, name, group, desc = "warmglow", "Warm Glow", "ambient", "soft warm white, gently breathing"

    def setup(self):
        self.w = [Wobble(self.rng, .12) for _ in range(self.n)]

    def frame(self, t, act):
        return [(scale(WARM, .82 + .18 * w(t)), None) for w in self.w]


class ColorFade(Scene):
    key, name, group, desc = "fade", "Color Fade", "ambient", "all lights drift slowly through the colour wheel"

    def setup(self):
        self.h0 = self.rng.random()

    def frame(self, t, act):
        return [(hue(self.h0 + self.clock(t, .008 + .08 * act)), None)] * self.n


class Ocean(Scene):
    key, name, group, desc = "ocean", "Ocean", "ambient", "deep blue and teal swells"

    def setup(self):
        self.w = [Wobble(self.rng, .1) for _ in range(self.n)]
        self.l = [Wobble(self.rng, .25) for _ in range(self.n)]

    def frame(self, t, act):
        p = self.clock(t, .5 + 1.5 * act)
        return [(scale(lerp(DEEP, TEAL, .5 + .5 * self.w[i](p)), .65 + .3 * self.l[i](p)), None) for i in range(self.n)]


class Sunset(Scene):
    key, name, group, desc = "sunset", "Sunset", "ambient", "orange, pink and purple washing across"
    PAL = [ORANGE, PINK, (.6, 0, .9, 0, 0, .4), (1, .35, 0, 0, 1, 0)]

    def frame(self, t, act):
        p = self.clock(t, .04 + .2 * act)
        return [(palette(self.PAL, p + i * .45), None) for i in range(self.n)]


class Aurora(Scene):
    key, name, group, desc = "aurora", "Aurora", "ambient", "green, teal and violet curtains"
    PAL = [(0, 1, .25, .5, 0, 0), TEAL, (.25, 0, .8, 0, 0, .8), (0, .5, 1, 0, 0, .3)]

    def setup(self):
        self.w = [Wobble(self.rng, .18) for _ in range(self.n)]

    def frame(self, t, act):
        p = self.clock(t, .4 + 1.6 * act)
        return [(scale(palette(self.PAL, p * .12 + i * .6 + self.w[i](p)), .7 + .3 * self.w[i](p * 1.7)), None)
                for i in range(self.n)]


# ------------------------------------------------------------------ party
class Rainbow(Scene):
    key, name, group, desc = "rainbow", "Rainbow", "party", "a rainbow rolling across the lights"

    def frame(self, t, act):
        p = self.clock(t, .04 + .5 * act)
        return [(hue(p + i / max(self.n, 1)), None) for i in range(self.n)]


class Disco(Scene):
    key, name, group, desc = "disco", "Disco", "party", "every light snaps to a new colour on the beat"

    def setup(self):
        self.beat = -1
        self.cols = [BLACK] * self.n

    def frame(self, t, act):
        b = int(self.beats(t, (85 + 75 * act) / 60))
        if b != self.beat:
            self.beat = b
            base = self.rng.random()
            self.cols = [hue(base + self.rng.choice([0, .08, .33, .5, .66])) for _ in range(self.n)]
        return [(c, None) for c in self.cols]


class Pulse(Scene):
    key, name, group, desc = "pulse", "Pulse", "party", "all lights thump together, changing colour each beat"

    def setup(self):
        self.h = self.rng.random()

    def frame(self, t, act):
        p = self.beats(t, (70 + 70 * act) / 60)
        h = self.h + int(p) * .13
        return [(scale(hue(h), .12 + .88 * math.exp(-(p % 1) * 3.5)), None)] * self.n


class ColorChase(Scene):
    key, name, group, desc = "cchase", "Chase", "party", "a bright runner over a contrasting wash"

    def frame(self, t, act):
        pos = self.clock(t, 1.2 + 4 * act)
        h = t * .02
        res = []
        for i in range(self.n):
            d = (i - pos) % self.n
            d = min(d, self.n - d)
            res.append((lerp(scale(hue(h + .5), .2), hue(h), max(0.0, 1 - d * .9)), None))
        return res


class PartyStrobe(Scene):
    key, name, group, desc = "pstrobe", "Strobe", "party", "white strobe; Energy sets the rate"
    shuffle = False

    def frame(self, t, act):
        return [(WHITE, STROBE_SLOW + round((STROBE_FAST - STROBE_SLOW) * act))] * self.n


# ------------------------------------------------------------------ spooky (from the Halloween rig)
class Embers(Scene):
    key, name, group, desc = "embers", "Embers", "spooky", "smouldering orange flicker"

    def setup(self):
        self.w = [(Wobble(self.rng, .7), Wobble(self.rng, 3.5)) for _ in range(self.n)]

    def frame(self, t, act):
        out = []
        for slow, fast in self.w:
            lvl = .45 + .3 * slow(t) + .18 * fast(t)
            out.append((scale(lerp(EMBER, ORANGE, .5 + .5 * slow(t * .7)), lvl), None))
        return out


class Candles(Scene):
    key, name, group, desc = "candles", "Candle Vigil", "spooky", "dim candle flames that gutter and go out"

    def setup(self):
        self.w = [Wobble(self.rng, 6) for _ in range(self.n)]
        self.out_until = [0.0] * self.n

    def frame(self, t, act):
        res = []
        for i in range(self.n):
            if t > self.out_until[i] and self.rng.random() < 0.0015:
                self.out_until[i] = t + self.rng.uniform(1.5, 5)
            gust = .5 + .5 * self.w[i](t)
            lvl = 0 if t < self.out_until[i] else .12 + .22 * gust
            res.append((scale(lerp(EMBER, (1, .3, 0, 0, 1, 0), gust), lvl), None))
        return res


class UVHaze(Scene):
    key, name, group, desc = "uv", "UV Haze", "spooky", "slow breathing blacklight"

    def frame(self, t, act):
        return [(scale(lerp(UVC, VIOLET, .5 + .5 * math.sin(t * .3 + i)), .55 + .45 * math.sin(6.283 * t / 6 + i * .8)), None)
                for i in range(self.n)]


class UVFull(Scene):
    key, name, group, desc = "uvfull", "UV Full", "spooky", "steady blacklight at full, no movement"
    shuffle = False

    def frame(self, t, act):
        return [((0, 0, 0, 0, 0, 1), None)] * self.n


class Fog(Scene):
    key, name, group, desc = "fog", "Graveyard Fog", "spooky", "dim sickly green & cold blue drifting"

    def setup(self):
        self.w = [Wobble(self.rng, .08) for _ in range(self.n)]
        self.l = [Wobble(self.rng, .2) for _ in range(self.n)]

    def frame(self, t, act):
        return [(scale(lerp(SICK, COLD, .5 + .5 * self.w[i](t)), .18 + .14 * self.l[i](t)), None) for i in range(self.n)]


class Ghosts(Scene):
    key, name, group, desc = "ghosts", "Ghost Drift", "spooky", "pale apparitions fade in and out of darkness"

    def setup(self):
        self.ev = [None] * self.n  # (start, rise, hold, fall)
        self.next = [self.rng.uniform(0, 6) for _ in range(self.n)]
        self.w = [Wobble(self.rng, 1.5) for _ in range(self.n)]

    def frame(self, t, act):
        res = []
        for i in range(self.n):
            lvl = 0.0
            e = self.ev[i]
            if e is None and t >= self.next[i] and sum(x is not None for x in self.ev) < 2:
                e = self.ev[i] = (t, self.rng.uniform(1.5, 4), self.rng.uniform(.5, 3), self.rng.uniform(1, 3))
            if e:
                s, r, h, f = e
                dt = t - s
                lvl = dt / r if dt < r else 1 if dt < r + h else 1 - (dt - r - h) / f
                if dt > r + h + f:
                    self.ev[i], lvl = None, 0
                    self.next[i] = t + self.rng.uniform(2, 10)
            res.append((add(scale(GHOST, max(0, lvl) * (.75 + .25 * self.w[i](t))), scale(UVC, .04)), None))
        return res


class DeadAir(Scene):
    key, name, group, desc = "deadair", "Dead Air", "spooky", "near darkness; a dying bulb sputters now and then"

    def setup(self):
        self.next = self.rng.uniform(2, 6)
        self.flick = []  # (par, start, end, level)

    def frame(self, t, act):
        if t >= self.next:
            p, s = self.rng.randrange(self.n), t
            for _ in range(self.rng.randint(3, 9)):
                d = self.rng.uniform(.03, .18)
                self.flick.append((p, s, s + d, self.rng.uniform(.25, .9)))
                s += d + self.rng.uniform(.04, .4)
            self.next = s + self.rng.uniform(4, 12)
        self.flick = [f for f in self.flick if f[2] > t]
        lv = [0.0] * self.n
        for p, s, e, l in self.flick:
            if s <= t < e:
                lv[p] = l
        return [(add(scale(WARM, lv[i]), scale(UVC, .03)), None) for i in range(self.n)]


class Brew(Scene):
    key, name, group, desc = "brew", "Witch's Brew", "spooky", "toxic green & purple bubbling"

    def setup(self):
        self.w = [Wobble(self.rng, 2.5) for _ in range(self.n)]
        self.pops = [0.0] * self.n

    def frame(self, t, act):
        res = []
        for i in range(self.n):
            if self.rng.random() < .004 + .006 * act:
                self.pops[i] = t
            pop = math.exp(-(t - self.pops[i]) * 6) if self.pops[i] else 0
            mix = .5 + .5 * math.sin(6.283 * t / 7 + i * 1.6)
            res.append((add(scale(lerp(TOXIC, PURPLE, mix), .5 + .25 * self.w[i](t)), scale(TOXIC, pop)), None))
        return res


class Heartbeat(Scene):
    key, name, group, desc = "heartbeat", "Heartbeat", "spooky", "blood-red lub-dub pulse rippling across the pars"

    def frame(self, t, act):
        beats = self.clock(t, (48 + 45 * act) / 60)
        res = []
        for i in range(self.n):
            p = (beats - i * .05) % 1
            env = max(math.exp(-p * 11), .65 * math.exp(-((p - .22) % 1) * 11))
            res.append((scale(BLOOD, .05 + .95 * env), None))
        return res


class Lightning(Scene):
    key, name, group, desc = "lightning", "Lightning Storm", "spooky", "cold dark sky ripped by lightning strikes"

    def setup(self):
        self.w = [Wobble(self.rng, .3) for _ in range(self.n)]
        self.next = self.rng.uniform(1, 4)
        self.fl = []  # (par, start, end, level)

    def frame(self, t, act):
        if t >= self.next:
            pars = self.rng.sample(range(self.n), self.rng.randint(1, self.n))
            s = t
            for _ in range(self.rng.randint(2, 5)):
                d = self.rng.uniform(.03, .09)
                for p in pars:
                    self.fl.append((p, s, s + d, 1.0))
                s += d + self.rng.uniform(.04, .16)
            self.next = s + self.rng.uniform(2, 10) / (.5 + act)
        self.fl = [f for f in self.fl if f[2] > t]
        lv = [0.0] * self.n
        for p, s, e, l in self.fl:
            if s <= t < e:
                lv[p] = l
        return [(add(scale(COLD, .1 + .06 * self.w[i](t)), scale(STORM, lv[i])), None) for i in range(self.n)]


class PumpkinChase(Scene):
    key, name, group, desc = "chase", "Pumpkin Chase", "spooky", "orange runner over a purple glow"

    def setup(self):
        self.dir, self.pos, self.last = 1, 0.0, None

    def frame(self, t, act):
        dt = 0 if self.last is None else t - self.last
        self.last = t
        step = .7 - .45 * act
        before = int(self.pos)
        self.pos += self.dir * dt / step
        if int(self.pos) != before and self.rng.random() < .08:
            self.dir *= -1
        res = []
        for i in range(self.n):
            d = (i - self.pos) % self.n
            d = min(d, self.n - d)
            res.append((lerp(scale(PURPLE, .25), ORANGE, max(0.0, 1 - d * .9)), None))
        return res


class BloodDrip(Scene):
    key, name, group, desc = "drip", "Blood Drip", "spooky", "red slowly fills each par... then drops away"

    def setup(self):
        self.ph = [(self.rng.uniform(-3, 0), self.rng.uniform(2, 5)) for _ in range(self.n)]

    def frame(self, t, act):
        res = []
        for i in range(self.n):
            s, fill = self.ph[i]
            dt = t - s
            if dt < 0:
                lvl = 0
            elif dt < fill:
                lvl = (dt / fill) ** 2.2
            elif dt < fill + .25:
                lvl = 1
            else:
                lvl = 0
                self.ph[i] = (t + self.rng.uniform(.3, 2.5), self.rng.uniform(2, 5) * (1.2 - .5 * act))
            res.append((scale(BLOOD, lvl), None))
        return res


class Possessed(Scene):
    key, name, group, desc = "possessed", "Possessed", "spooky", "violent random colour cuts & blackouts"
    PAL = [RED, TOXIC, PURPLE, scale(WHITE, .8), BLACK, BLACK, BLACK, ORANGE, UVC]

    def setup(self):
        self.cur = [BLACK] * self.n
        self.until = [0.0] * self.n

    def frame(self, t, act):
        sync = self.rng.random() < .01
        c = self.rng.choice(self.PAL)
        for i in range(self.n):
            if t >= self.until[i] or sync:
                self.cur[i] = c if sync else self.rng.choice(self.PAL)
                self.until[i] = t + self.rng.uniform(.05, .35) * (1.3 - .6 * act)
        return [(c, None) for c in self.cur]


class StrobePanic(Scene):
    key, name, group, desc = "strobe", "Strobe Panic", "spooky", "random strobe bursts in red & white, with dark pauses"

    def setup(self):
        self.on, self.next, self.swap = True, self.rng.uniform(2, 4), 0

    def frame(self, t, act):
        if t >= self.next:
            self.on = not self.on
            self.next = t + (self.rng.uniform(1.5, 4) if self.on else self.rng.uniform(.5, 2.5))
            self.swap = self.rng.randint(0, 1)
        if not self.on:
            return [(scale(RED, .04), None)] * self.n
        sh = 192 + int(10 + 21 * act)  # fixture random strobe, slow..fast
        return [((RED if (i + self.swap) % 2 else WHITE), sh) for i in range(self.n)]


class Thunderclap(Scene):
    key, name, group, desc = "thunder", "Thunderclap", "spooky", "long silence, then a blinding all-par strobe hit"

    def setup(self):
        self.hit = self.rng.uniform(3, 8)

    def frame(self, t, act):
        dt = t - self.hit
        if dt < 0:
            return [(scale(COLD, .04), None)] * self.n
        if dt < 1.2:
            return [(WHITE, STROBE_FAST)] * self.n
        if dt < 3:
            return [(scale(STORM, (1 - (dt - 1.2) / 1.8) ** 2), None)] * self.n
        self.hit = t + self.rng.uniform(6, 16) / (.6 + act)
        return [(scale(COLD, .04), None)] * self.n


class Blitz(Scene):
    key, name, group, desc = "blitz", "Blitz", "spooky", "all pars strobing white + UV at full speed"
    shuffle = False

    def frame(self, t, act):
        return [(WHITE_UV, STROBE_FAST)] * self.n


class StrobeBouts(Scene):
    key, name, group, desc = "bouts", "Strobe Bouts", "spooky", "bursts of fast white + UV strobe on random pars"

    def setup(self):
        self.until = [0.0] * self.n   # per par: bout end time
        self.next = 0.3

    def frame(self, t, act):
        if t >= self.next:
            k = self.rng.choices([1, 2, 3, self.n], weights=[4, 3, 2, 1])[0]
            dur = self.rng.uniform(.4, 2.5)
            for p in self.rng.sample(range(self.n), min(k, self.n)):
                self.until[p] = max(self.until[p], t + dur)
            # next bout: sometimes overlapping, sometimes after a dark pause
            self.next = t + (self.rng.uniform(.2, dur) if self.rng.random() < .35
                             else dur + self.rng.uniform(.3, 2.5) * (1.3 - .6 * act))
        return [((WHITE_UV, STROBE_FAST) if t < self.until[i] else (scale(UVC, .05), None)) for i in range(self.n)]


class NoteScene(Scene):
    """Played by MIDI notes: each one lights something up in a colour of its pitch, then fades."""
    group, shuffle = "midi", False

    def glow(self, act):
        """Per note still glowing: (note, its number in the order played, colour scaled by how hard it was hit and how long ago)."""
        fade = .12 + .9 * (1 - act)             # more Energy: shorter flashes
        return [(k, serial, scale(hue((k % 12) / 12), (.35 + .65 * v / 127) * math.exp(-age / fade)))
                for k, v, age, serial in self.notes or [] if age < 6 * fade]

    @staticmethod
    def top(cols):
        return tuple(max(c[j] for c in cols) for j in range(6)) if cols else (0, 0, .03, 0, 0, 0)


class NoteKeys(NoteScene):
    key, name, desc = "keys", "MIDI keys", "each MIDI note lights its own light, coloured by pitch"

    def frame(self, t, act):
        lit = self.glow(act)
        return [(self.top([c for k, _, c in lit if k % self.n == i]), None) for i in range(self.n)]


class NoteHits(NoteScene):
    key, name, desc = "notehit", "MIDI hits", "every MIDI note flashes all the lights in the colour of its pitch"

    def frame(self, t, act):
        return [(self.top([c for _, _, c in self.glow(act)]), None)] * self.n


class NoteRun(NoteScene):
    key, name, desc = "noterun", "MIDI run", "each MIDI note jumps to the next light along"

    def frame(self, t, act):
        lit = self.glow(act)
        return [(self.top([c for _, serial, c in lit if serial % self.n == i]), None) for i in range(self.n)]


SCENES = [WarmGlow, ColorFade, Ocean, Sunset, Aurora,
          Rainbow, Disco, Pulse, ColorChase, PartyStrobe,
          Embers, Candles, UVHaze, UVFull, Fog, Ghosts, DeadAir, Brew, Heartbeat, Lightning,
          PumpkinChase, BloodDrip, Possessed, StrobePanic, Thunderclap, Blitz, StrobeBouts,
          NoteKeys, NoteHits, NoteRun]
SCENE_BY_KEY = {s.key: s for s in SCENES}
# Scenes that follow the sound itself (and so want a microphone) are marked "mic" in the listing, not kept apart.
GROUPS = [("ambient", "Ambient"), ("party", "Party"), ("spooky", "Spooky"), ("midi", "Played by MIDI"), ("mine", "My scenes")]
