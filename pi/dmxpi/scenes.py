"""What scenes are made of: colours, smooth random movement, and the Scene class.

A colour is six numbers (red, green, blue, lime, amber, uv), each 0..1. A scene's frame()
gives one item per light: a colour, or (colour, shutter), or what look() makes, which can
also strobe, aim and set the beam of a light. kit.py says what a scene may use.
"""
import colorsys
import math

from . import moves, profiles, stage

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


def rgb(text):
    """"#ff8800" as a colour."""
    return tuple(int(text[i:i + 2], 16) / 255 for i in (1, 3, 5)) + (0, 0, 0)


def look(color, strobe=None, **more):
    """What one light does. strobe: None, or 0 (slow) to 1 (fast). For a light that can:
      at=(x, y, z)       point at a spot in the room, in metres
      lean=(x, z)        lean over: x to the right, z towards the audience, -1..1; 1 is as far as its owner lets it go
      pan=, tilt=        0..1 over its whole travel (.5 is the middle)
      turn=, nod=        degrees away from where the user has aimed it
      zoom= focus= iris= frost= gobo_rot= prism_rot= ...    0..1
      gobo= gobo2= prism= wheel=                            which one, by number (0 is open) or by name: gobo="Dots"
      ring=              an LED ring round the lens: 0..1, how brightly it follows the light's colour, or a colour of its own
      move_speed=        how fast its motors go, on a light with a channel for that
      ch={"Function": 200}   a channel with no job of its own, by name or by its number in the manual: 0..255,
                             or the name of one of its ranges
    What a light does not have is ignored, so one scene works on any rig.
    """
    return color, None if strobe is None else STROBE_SLOW + (STROBE_FAST - STROBE_SLOW) * min(max(strobe, 0.0), 1.0), more


def hue(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return (r, g, b, 0, 0, 0)


def palette(colors, x):
    """Smoothly walk through a list of colors; x advances one color per unit."""
    i = int(math.floor(x))
    f = x - i
    f = f * f * (3 - 2 * f)
    return lerp(colors[i % len(colors)], colors[(i + 1) % len(colors)], f)


def _colour(c):
    """A colour a scene gave, as six numbers from 0 to 1."""
    if isinstance(c, str):
        c = rgb(c)
    c = tuple(float(x) for x in c)
    if len(c) == 3:
        c += (0.0, 0.0, 0.0)
    if len(c) != 6 or any(x != x for x in c):
        raise ValueError("a colour is \"#rrggbb\", three numbers or six")
    return tuple(min(max(x, 0.0), 1.0) for x in c)


AIMS = {"pan", "tilt", "turn", "nod", "at", "lean"}


def tidy(items, n):
    """What a frame() gave, whichever way it was written, as [(colour, shutter)] or (colour,
    shutter, {aim and beam}) for exactly n lights."""
    out = []
    for item in items:
        if len(item) in (2, 3) and not isinstance(item, str) and (item[1] is None or isinstance(item[0], (tuple, list, str))):
            more = item[2] if len(item) == 3 else None
            sh = item[1]
            if sh is not None and not sh == sh:
                sh = None
            if more:
                bad = set(more) - AIMS - set(profiles.BEAM) - {"ch"}
                if bad:
                    raise ValueError("a light has no %s" % ", ".join(sorted(bad)))
                ch = more.get("ch")
                if ch is not None and (not isinstance(ch, dict) or any(not isinstance(v, (str, int, float)) or v != v for v in ch.values())):
                    raise ValueError("ch is {a channel's name or number: 0..255}")
                more = {k: (list(_colour(v)) if k == "ring" and isinstance(v, (str, list, tuple)) else [float(x) for x in v] if k in ("at", "lean") else {str(a): b for a, b in v.items()} if k == "ch" else v if isinstance(v, str) and k in profiles.SLOTTED else float(v))
                        for k, v in more.items() if v is not None}
                if "at" in more and len(more["at"]) != 3 or "lean" in more and len(more["lean"]) != 2 or any(x != x for v in more.values() for x in (v if isinstance(v, list) else [v])):
                    raise ValueError("at is (x, y, z), lean is (x, z), and the rest are numbers")
                out.append((_colour(item[0]), sh, more))
            else:
                out.append((_colour(item[0]), sh))
        else:
            out.append((_colour(item), None))
    if len(out) < n:
        raise ValueError("frame() gave %d lights and there are %d" % (len(out), n))
    return out[:n]


class Wobble:
    """Smooth pseudo-random signal in -1..1."""

    def __init__(self, rng, speed=1.0):
        self.parts = [(rng.uniform(.6, 1.4) * speed * k, rng.uniform(0, 6.283), 1 / k) for k in (1, 2.3, 4.7)]
        self.norm = sum(w for _, _, w in self.parts)

    def __call__(self, t):
        return sum(math.sin(6.283 * f * t + p) * w for f, p, w in self.parts) / self.norm


def mix(one, two, k=.5):
    """Two whole frames into one: k = 0 is the first, 1 the second. Aim, strobe and beam come from the stronger."""
    one, two = tidy(one, len(one)), tidy(two, len(two))
    return [(lerp(a[0], b[0], k),) + ((b if k >= .5 else a)[1:] + ({},))[:2] for a, b in zip(one, two)]


class Now:
    """What is going on around the scene, as self.now:

    bpm        the tempo of the music being followed, or None      lively    True in lively music, False in calm, None with no sound
    cc         MIDI knobs that have been turned: {21: .5}          palette   colours the user wants everything in ([] = the scene's own)
    hour       the time of day, 21.5 is half past nine             weekday   0 is Monday
    sunrise sunset   the same way, or None where not known
    fog        True when self.puff() would do something            fogging   True while a fog machine runs
    no_strobe no_uv  the user's safety settings; they hold whatever a scene does
    """
    bpm = lively = sunrise = sunset = None
    cc, palette = {}, []
    hour, weekday = 12.0, 0
    fog = fogging = no_strobe = no_uv = False

    def __init__(self, d=None):
        for k, v in (d or {}).items():
            setattr(self, k, {int(a): b for a, b in v.items()} if k == "cc" else v)


class Scene:
    key = name = desc = ""
    group = "ambient"  # one of GROUPS
    sliders = {}       # names for up to two sliders of its own: {"a": "Width"}; read them as self.knobs[0] and [1]
    fog = None         # (every, seconds): puffs of fog it asks for
    heads = None       # what moving heads do while it plays, where it does not aim them itself: part(...), or False for nothing
    shuffle = True     # eligible for shuffle
    sync = None        # set by the engine while music is followed: beats heard, as a rising number
    sound = None       # set by the engine while a microphone hears something: [loudness, bass, mids, highs]
    knobs = (.5, .5)   # set by the engine: the two sliders a scene's formulas can read
    now = Now()        # set by the engine: tempo, time of day, MIDI knobs and so on
    asked = None       # the fog asked for in this frame: [seconds, level]
    notes = None       # set by the engine: MIDI notes played lately, as (note, velocity, seconds ago, number in the order played)

    def __init__(self, n, rng, lights=None):
        self.n, self.rng = n, rng
        self.lights = lights if lights and len(lights) >= n else stage.lineup(n)    # where each light is, and what it can do
        self._lt, self._p, self._boff = None, 0.0, None
        self._heard, self._hits, self._played = {}, {}, {}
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

    def hear(self, t, band="loudness", smooth=.3):
        """How loud "loudness", "bass", "mids" or "highs" is, 0..1, without the jitter: it rises quickly and
        takes about `smooth` seconds to fall. 0 when nothing is heard. As often as you like in a frame."""
        want = self.sound[moves.BANDS[band]] if self.sound is not None else 0.0
        at, v = self._heard.get((band, smooth), (None, 0.0))
        if at != t:
            dt = 0.0 if at is None else min(max(t - at, 0.0), .5)
            v += (want - v) * (1 - math.exp(-dt / max(smooth * (.3 if want > v else 1), .001)))
            self._heard[band, smooth] = t, v
        return v

    def hit(self, t, band="bass"):
        """True on the one frame where a hit lands in a band: a kick in "bass", a hi-hat in "highs"."""
        v = self.sound[moves.BANDS[band]] if self.sound is not None else 0.0
        at, mean, ready, last, now = self._hits.get(band, (None, v, True, None, False))
        if at != t:
            dt = 0.0 if at is None else min(max(t - at, 0.0), .5)
            mean += (v - mean) * (1 - math.exp(-dt / .4))
            now = bool(ready and v > .25 and v > mean + .12 and (last is None or not 0 <= t - last < .15))
            ready = False if now else ready or v < mean + .04
            self._hits[band] = t, mean, ready, t if now else last, now
        return now

    def puff(self, seconds=3, level=1.0):
        """Ask for fog: 1 to 20 seconds, at a part of the level the user has set. It happens only when the user lets
        scenes use the fog machine, and the machine rests at least as long as it ran (10 seconds or more).
        Says whether it will."""
        if not self.now.fog:
            return False
        self.asked = [min(max(float(seconds), 1.0), 20.0), min(max(float(level), 0.0), 1.0)]
        return True

    def play(self, key, t, energy):
        """A frame of one of the built-in scenes, to mix with or change: self.play("aurora", t, energy)."""
        if key not in SCENE_BY_KEY:
            raise ValueError("there is no built-in scene %r" % (key,))
        got = self._played.get(key)
        if got is None or got.n != self.n:
            got = self._played[key] = SCENE_BY_KEY[key](self.n, self.rng, self.lights)
        got.lights, got.sync, got.sound, got.knobs, got.notes, got.now = self.lights, self.sync, self.sound, self.knobs, self.notes, self.now
        return [(x[0], x[1], dict(x[2]) if len(x) > 2 else {}) for x in tidy(got.frame(t, energy), self.n)]

    def frame(self, t, act):
        return [(BLACK, None)] * self.n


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


# The scenes themselves are one folder of Python each, under builtin/: scenecode.py loads them into these.
SCENES = []
SCENE_BY_KEY = {}
# Scenes that follow the sound itself (and so want a microphone) are marked "mic" in the listing, not kept apart.
GROUPS = [("ambient", "Ambient"), ("party", "Party"), ("moving", "Moving lights"), ("spooky", "Spooky"), ("midi", "Played by MIDI"), ("mine", "My scenes")]
