"""Scenes described as data, so new ones can be added without new software.

    {"id": "campfire", "name": "Campfire", "group": "ambient", "desc": "embers with the odd spark",
     "layers": [
       {"pattern": "wobble",  "colors": ["#ff3000", "#ff8000"], "low": 0.4, "high": 0.9, "rate": 0.6},
       {"pattern": "sparkle", "colors": ["#ffd080"], "rate": 0.3, "decay": 0.25}
     ],
     "fog": {"every": 90, "for": 4}}

A scene is one to four layers that are added together. Each layer is a pattern with a list
of colours and a few numbers. Colours are "#rrggbb", or six numbers (red, green, blue,
lime, amber, UV; each 0..1) for fixtures with more than three colours.

Every pattern understands:
  colors   the palette (how it is used depends on the pattern)
  level    overall brightness of the layer, 0..1 (default 1)
  rate     how fast it moves; the Energy slider speeds this up or slows it down

Patterns:
  solid     colors[0], steady
  fade      drifts through the palette. rate = colours a second; spread = how far apart
            neighbouring lights are in the palette (0 = all together)
  rainbow   the colour wheel. rate = turns a second; spread as for fade (default: one turn
            across the rig)
  chase     a runner of colors[0] over colors[1]. rate = lights a second; width; bounce;
            beat = 1 moves it one light a beat while music is being followed
  pulse     thumps on a beat, taking the next colour each beat. rate = beats a second;
            floor = brightness between beats; decay; spread = delay from light to light
  snap      every light jumps to a random palette colour each beat. rate = beats a second;
            together = all lights take the same colour
  wobble    wanders between colors[0] and colors[1], each light in its own time.
            low / high = brightness range
  breathe   swells and fades. rate = breaths a second; low / high; spread
  sparkle   random glints. rate = glints a second per light; decay = seconds to fade
  strike    lightning: bursts of flashes on some of the lights. gap = [shortest, longest]
            seconds between bursts
  each      a still look: light n takes colour n of the list (up to 16 colours)
  sound     follows the microphone. band = 0 loudness, 1 bass, 2 mids, 3 highs; spread = 1
            fills the lights in order like a level meter (0 = all together); floor =
            brightness in silence. Light n takes colour n of the palette; with shift = 1
            the colour instead slides from the first of the palette to the last as it gets louder.

  formula   your own sums, worked out for every light on every frame (see formula.py for what
            they may use). bright = the brightness, 0 to 1; mix = where in the palette the
            colour is taken from, 0 for the first colour to 1 for the last, or with wheel = 1
            where on the colour wheel. rate = beats a second while no music is followed.
            {"pattern": "formula", "colors": ["#ff0000", "#0000ff"], "bright": "pulse(beat - x, 4)", "mix": "x"}

A layer may say "group": a name, to play only on the lights the user has put in that group.
A layer may say "only": "odd", "even", "first" or "second" to play on every other light, or on
one half of the rig. While music is being followed, pulse and snap take their beat from it.

A scene may name one or two sliders of its own, "knobs": {"a": "Width", "b": "Tilt"}: they
appear on the Live screen while it plays, can be driven by a MIDI knob, and its formulas
read them as a and b (0 to 1).

A scene may also set "strobe" (0..1, or "energy" to follow the Energy slider), which uses
the fixtures' own strobe, and "fog" ({"every": seconds, "for": seconds}), which the
controller only acts on when the user has allowed scenes to use the fog machine.

Anything not listed here is refused, so a controller never half-understands a scene; that
is what the format number is for.
"""
import math
import re

from . import formula
from . import scenes as SC

FORMAT = 1
MAX_LAYERS = 4
MAX_COLORS = 8
MAX_EACH = 16               # the "each" pattern holds a colour per light
GROUPS = ("ambient", "party", "spooky", "midi", "mine")
ONLY = ("all", "odd", "even", "first", "second")
PREFIX = "lib."             # keys of data scenes, so they can never collide with built-in ones

# pattern -> {parameter: (lowest, highest, default)}; "colors" and "level" are common to all
PATTERNS = {
    "solid": {},
    "fade": {"rate": (0, 5, .1), "spread": (-4, 4, 0)},
    "rainbow": {"rate": (0, 5, .1), "spread": (-4, 4, None)},
    "chase": {"rate": (0, 30, 2), "width": (.3, 16, 1.1), "bounce": (0, 1, 0), "beat": (0, 1, 0)},
    "pulse": {"rate": (.05, 10, 2), "floor": (0, 1, .1), "decay": (.2, 20, 3.5), "spread": (-1, 1, 0)},
    "snap": {"rate": (.05, 10, 2), "together": (0, 1, 0)},
    "wobble": {"rate": (0, 10, .15), "low": (0, 1, .6), "high": (0, 1, 1)},
    "breathe": {"rate": (0, 5, .17), "low": (0, 1, .2), "high": (0, 1, 1), "spread": (-1, 1, 0)},
    "sparkle": {"rate": (0, 20, .5), "decay": (.03, 5, .4)},
    "strike": {"gap": None},
    "sound": {"band": (0, 3, 0), "spread": (0, 1, 0), "floor": (0, 1, 0), "shift": (0, 1, 0)},
    "each": {},
    "formula": {"rate": (.05, 10, 2), "wheel": (0, 1, 0)},
    # MIDI notes: "how" 0 = a light per note, 1 = every light, 2 = the next light along;
    # "pitch" 1 = coloured by pitch, 0 = in the layer's own colours
    "notes": {"how": (0, 2, 0), "decay": (.03, 5, .4), "pitch": (0, 1, 1)},
}


# pattern -> {parameter: default}, for the parameters that are formulas
TEXTS = {"formula": {"bright": "wave(t / 4 + x)", "mix": "x"}}


def spec():
    """What a scene editor needs to know: every pattern's numbers as [lowest, highest, default]."""
    pats = {}
    for name, params in PATTERNS.items():
        pats[name] = {k: [.2, 600, [3, 10]] if v is None else list(v) for k, v in params.items()}
    return {"texts": TEXTS, "names": list(formula.NAMES), "funcs": {k: v[0] for k, v in formula.FUNCS.items()},
            "patterns": pats, "only": list(ONLY), "groups": list(GROUPS), "max_layers": MAX_LAYERS, "max_colors": MAX_COLORS}


def colour(v):
    if isinstance(v, str) and re.match(r"^#[0-9a-fA-F]{6}$", v):
        return tuple(int(v[i:i + 2], 16) / 255 for i in (1, 3, 5)) + (0.0, 0.0, 0.0)
    if (isinstance(v, list) and len(v) == 6
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 1 for x in v)):
        return tuple(float(x) for x in v)
    raise ValueError("a colour is \"#rrggbb\" or six numbers from 0 to 1")


def _num(v, lo, hi, what):
    if isinstance(v, bool):
        v = int(v)
    if not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ValueError("%s must be between %s and %s" % (what, lo, hi))
    return float(v)


def check(d):
    """A scene definition, checked and with defaults filled in. Raises ValueError."""
    if not isinstance(d, dict):
        raise ValueError("a scene is an object")
    sid, name, group, desc, layers = (d.get(k) for k in ("id", "name", "group", "desc", "layers"))
    if not isinstance(sid, str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,39}$", sid):
        raise ValueError("bad scene id")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 30:
        raise ValueError("a scene needs a name of up to 30 characters")
    if group == "music":        # there was a section for scenes that follow sound; they are marked now, not kept apart
        group = "party"
    if group not in GROUPS:
        raise ValueError("group is one of " + ", ".join(GROUPS))
    if not isinstance(layers, list) or not 1 <= len(layers) <= MAX_LAYERS:
        raise ValueError("a scene has 1 to %d layers" % MAX_LAYERS)
    out = {"id": sid, "name": name.strip(), "group": group, "desc": desc.strip()[:80] if isinstance(desc, str) else "", "layers": []}
    for i, layer in enumerate(layers):
        where = "layer %d" % (i + 1)
        if not isinstance(layer, dict) or layer.get("pattern") not in PATTERNS:
            raise ValueError("%s: unknown pattern" % where)
        spec = PATTERNS[layer["pattern"]]
        texts = TEXTS.get(layer["pattern"], {})
        extra = set(layer) - set(spec) - set(texts) - {"pattern", "colors", "level", "only", "group"}
        if extra:
            raise ValueError("%s: %s does not take %s" % (where, layer["pattern"], ", ".join(sorted(extra))))
        cols = layer.get("colors")
        if layer["pattern"] == "rainbow" and cols is None:
            cols = []
        elif not isinstance(cols, list) or not 1 <= len(cols) <= (MAX_EACH if layer["pattern"] == "each" else MAX_COLORS):
            raise ValueError("%s: needs 1 to %d colours" % (where, MAX_COLORS))
        try:
            new = {"pattern": layer["pattern"], "colors": [list(colour(c)) for c in cols],
                   "level": _num(layer.get("level", 1), 0, 1, "level")}
            for key, limits in spec.items():
                if key == "gap":
                    gap = layer.get("gap", [3, 10])
                    if not isinstance(gap, list) or len(gap) != 2:
                        raise ValueError("gap is [shortest, longest]")
                    new["gap"] = [_num(gap[0], .2, 600, "gap"), _num(gap[1], .2, 600, "gap")]
                    if new["gap"][0] > new["gap"][1]:
                        raise ValueError("gap is [shortest, longest]")
                elif key in layer or limits[2] is not None:
                    new[key] = _num(layer.get(key, limits[2]), limits[0], limits[1], key)
            for key, default in texts.items():
                text = layer.get(key, default)
                try:
                    formula.build(text)
                except ValueError as e:
                    raise ValueError("%s: %s" % (key, e))
                new[key] = text.strip()
            if layer.get("only", "all") != "all":
                if layer["only"] not in ONLY:
                    raise ValueError("only is one of " + ", ".join(ONLY))
                new["only"] = layer["only"]
            if layer.get("group"):                      # play on the lights of one named group
                g = layer["group"]
                if not isinstance(g, str) or not 1 <= len(g.strip()) <= 16 or not g.isprintable():
                    raise ValueError("a group's name is up to 16 characters")
                new["group"] = g.strip()
        except ValueError as e:
            raise ValueError("%s: %s" % (where, e))
        out["layers"].append(new)
    if "knobs" in d:
        knobs = d["knobs"]
        if not isinstance(knobs, dict) or set(knobs) - {"a", "b"} or any(
                not isinstance(v, str) or not 1 <= len(v.strip()) <= 14 or not v.isprintable() for v in knobs.values()):
            raise ValueError("knobs is {a: a name, b: a name}, each up to 14 characters")
        if knobs:
            out["knobs"] = {k: knobs[k].strip() for k in sorted(knobs)}
    if "strobe" in d:
        out["strobe"] = "energy" if d["strobe"] == "energy" else _num(d["strobe"], 0, 1, "strobe")
    if "fog" in d:
        fog = d["fog"]
        if not isinstance(fog, dict):
            raise ValueError("fog is {every, for}")
        out["fog"] = {"every": _num(fog.get("every"), 20, 3600, "fog every"), "for": _num(fog.get("for"), 1, 20, "fog for")}
        if out["fog"]["for"] > out["fog"]["every"] / 2:
            raise ValueError("fog may run for at most half the time")
    return out


# ------------------------------------------------------------------ the patterns
class Layer:
    def __init__(self, spec, n, rng, zones=None):
        self.s, self.n, self.rng = spec, n, rng
        self.cols = [tuple(c) for c in spec["colors"]] or [SC.WHITE]
        self.p, self.last = 0.0, None
        self.sync = self.sound = self._boff = None
        only = spec.get("only", "all")
        self.mask = None if only == "all" else [
            {"odd": i % 2 == 0, "even": i % 2 == 1, "first": i < (n + 1) // 2, "second": i >= (n + 1) // 2}[only] for i in range(n)]
        if spec.get("group"):
            there = [i < len(zones or ()) and zones[i] == spec["group"] for i in range(n)]
            self.mask = [a and b for a, b in zip(there, self.mask)] if self.mask else there
        self.setup()

    def setup(self):
        pass

    def advance(self, t, act):
        """Scene time, sped up or slowed by the Energy slider (half way = as written)."""
        dt = 0.0 if self.last is None else max(t - self.last, 0.0)
        self.last = t
        self.dt = dt * (.4 + 1.2 * act)
        self.p += self.dt * self.s.get("rate", 1.0)
        return self.p

    def beat(self):
        """The beat counter for patterns that have one: the music's while it is being followed."""
        if self.sync is None:
            self._boff = None
        else:
            if self._boff is None:
                self._boff = math.floor(self.p) - math.floor(self.sync)
            self.p = self.sync + self._boff
        return self.p

    def frame(self, t, act):
        p = self.advance(t, act)
        k = self.s["level"]
        out = [SC.scale(c, k) for c in self.draw(p, t, act)]
        if self.mask:
            out = [c if on else SC.BLACK for c, on in zip(out, self.mask)]
        return out


class Solid(Layer):
    def draw(self, p, t, act):
        return [self.cols[0]] * self.n


class Fade(Layer):
    def draw(self, p, t, act):
        return [SC.palette(self.cols, p + i * self.s["spread"]) for i in range(self.n)]


class Rainbow(Layer):
    def draw(self, p, t, act):
        spread = self.s.get("spread", 1 / max(self.n, 1))
        return [SC.hue(p + i * spread) for i in range(self.n)]


class Chase(Layer):
    def draw(self, p, t, act):
        fg, bg = self.cols[0], self.cols[1] if len(self.cols) > 1 else SC.BLACK
        n = self.n
        if self.s["beat"]:
            p = self.beat()
        if self.s["bounce"] and n > 1:
            pos = p % (2 * (n - 1))
            pos = pos if pos <= n - 1 else 2 * (n - 1) - pos
            dist = [abs(i - pos) for i in range(n)]
        else:
            dist = [min((i - p) % n, n - (i - p) % n) for i in range(n)]
        return [SC.lerp(bg, fg, max(0.0, 1 - d / self.s["width"])) for d in dist]


class Pulse(Layer):
    def draw(self, p, t, act):
        p = self.beat()
        out = []
        for i in range(self.n):
            q = p - i * self.s["spread"]
            env = self.s["floor"] + (1 - self.s["floor"]) * math.exp(-(q % 1) * self.s["decay"])
            out.append(SC.scale(self.cols[int(math.floor(q)) % len(self.cols)], env))
        return out


class Snap(Layer):
    def setup(self):
        self.at, self.now = None, [SC.BLACK] * self.n

    def draw(self, p, t, act):
        p = self.beat()
        if int(p) != self.at:
            self.at = int(p)
            if self.s["together"]:
                self.now = [self.rng.choice(self.cols)] * self.n
            else:
                self.now = [self.rng.choice(self.cols) for _ in range(self.n)]
        return self.now


class Wobble(Layer):
    def setup(self):
        self.mix = [SC.Wobble(self.rng) for _ in range(self.n)]
        self.lvl = [SC.Wobble(self.rng, 2.3) for _ in range(self.n)]

    def draw(self, p, t, act):
        a, b = self.cols[0], self.cols[1] if len(self.cols) > 1 else self.cols[0]
        lo, hi = self.s["low"], self.s["high"]
        return [SC.scale(SC.lerp(a, b, .5 + .5 * self.mix[i](p)), lo + (hi - lo) * (.5 + .5 * self.lvl[i](p))) for i in range(self.n)]


class Breathe(Layer):
    def draw(self, p, t, act):
        a, b = self.cols[0], self.cols[1] if len(self.cols) > 1 else self.cols[0]
        lo, hi = self.s["low"], self.s["high"]
        out = []
        for i in range(self.n):
            x = .5 - .5 * math.cos(6.283 * (p + i * self.s["spread"]))
            out.append(SC.scale(SC.lerp(a, b, x), lo + (hi - lo) * x))
        return out


class Sparkle(Layer):
    def setup(self):
        self.at = [None] * self.n
        self.col = [SC.BLACK] * self.n

    def draw(self, p, t, act):
        chance = self.s["rate"] * self.dt
        out = []
        for i in range(self.n):
            if self.rng.random() < chance:
                self.at[i], self.col[i] = t, self.rng.choice(self.cols)
            out.append(SC.scale(self.col[i], math.exp(-(t - self.at[i]) / self.s["decay"])) if self.at[i] is not None else SC.BLACK)
        return out


class Strike(Layer):
    def setup(self):
        self.next, self.flashes = None, []   # flashes: (light, start, end)

    def wait(self, act):
        lo, hi = self.s["gap"]
        return self.rng.uniform(lo, hi) / (.4 + 1.2 * act)

    def draw(self, p, t, act):
        if self.next is None:
            self.next = t + self.wait(act) / 2
        if t >= self.next:
            lights = self.rng.sample(range(self.n), self.rng.randint(1, self.n))
            s = t
            for _ in range(self.rng.randint(2, 5)):
                d = self.rng.uniform(.03, .09)
                self.flashes += [(i, s, s + d) for i in lights]
                s += d + self.rng.uniform(.04, .16)
            self.next = s + self.wait(act)
        self.flashes = [f for f in self.flashes if f[2] > t]
        lit = {i for i, s, e in self.flashes if s <= t < e}
        return [self.cols[0] if i in lit else SC.BLACK for i in range(self.n)]


class Each(Layer):
    def draw(self, p, t, act):
        return [self.cols[i % len(self.cols)] for i in range(self.n)]


class Sound(Layer):
    def draw(self, p, t, act):
        if self.sound is None:
            x = .3 + .2 * math.sin(t * .8)          # nothing to hear: idle gently
        else:
            x = self.sound[int(round(self.s["band"]))]
        spread, floor, n = self.s["spread"], self.s["floor"], self.n
        out = []
        for i in range(n):
            k = x + spread * (min(max(x * n - i, 0.0), 1.0) - x)
            col = self.cols[i % len(self.cols)]
            if self.s["shift"] >= .5 and len(self.cols) > 1:
                at = min(max(k, 0.0), 1.0) * (len(self.cols) - 1)
                a = min(int(at), len(self.cols) - 2)
                col = SC.lerp(self.cols[a], self.cols[a + 1], at - a)
            out.append(SC.scale(col, floor + (1 - floor) * k))
        return out


class Formula(Layer):
    knobs = (.5, .5)

    def setup(self):
        self.bright, self.mix, self.secs = formula.build(self.s["bright"]), formula.build(self.s["mix"]), 0.0

    def draw(self, p, t, act):
        self.secs += self.dt
        idle = .3 + .2 * math.sin(t * .8)           # nothing to hear: breathe gently
        snd = self.sound or [idle] * 4
        n, cols, wheel = self.n, self.cols, self.s["wheel"] >= .5
        env = {"t": self.secs, "beat": self.beat(), "n": float(n), "energy": float(act), "a": self.knobs[0], "b": self.knobs[1],
               "level": snd[0], "bass": snd[1], "mid": snd[2], "high": snd[3]}
        out = []
        for i in range(n):
            env["i"], env["x"] = float(i), i / (n - 1) if n > 1 else 0.0
            k, m = min(max(self.bright(env), 0.0), 1.0), self.mix(env)
            if wheel:
                col = SC.hue(m)
            elif len(cols) > 1:
                at = min(max(m, 0.0), 1.0) * (len(cols) - 1)
                a = min(int(at), len(cols) - 2)
                col = SC.lerp(cols[a], cols[a + 1], at - a)
            else:
                col = cols[0]
            out.append(SC.scale(col, k))
        return out


class Notes(Layer):
    notes = None

    def draw(self, p, t, act):
        how, decay, n = int(round(self.s["how"])), self.s["decay"], self.n
        out = [SC.BLACK] * n
        for k, v, age, serial in self.notes or []:
            if age < 6 * decay:
                col = SC.hue((k % 12) / 12) if self.s["pitch"] >= .5 else self.cols[k % len(self.cols)]
                col = SC.scale(col, (.35 + .65 * v / 127) * math.exp(-age / decay))
                for i in (range(n) if how == 1 else [(serial if how == 2 else k) % n]):
                    out[i] = tuple(max(a, b) for a, b in zip(out[i], col))
        return out


LAYERS = {"notes": Notes, "solid": Solid, "fade": Fade, "rainbow": Rainbow, "chase": Chase, "pulse": Pulse, "snap": Snap,
          "wobble": Wobble, "breathe": Breathe, "sparkle": Sparkle, "strike": Strike, "sound": Sound, "each": Each, "formula": Formula}


class DataScene(SC.Scene):
    """Plays a checked scene definition."""

    def __init__(self, n, rng, d, zones=None):
        self.d, self.zones = d, zones
        self.fog = (d["fog"]["every"], d["fog"]["for"]) if "fog" in d else None
        super().__init__(n, rng)

    def setup(self):
        self.layers = [LAYERS[spec["pattern"]](spec, self.n, self.rng, self.zones) for spec in self.d["layers"]]

    def frame(self, t, act):
        cols = None
        for layer in self.layers:
            layer.sync, layer.sound, layer.notes, layer.knobs = self.sync, self.sound, self.notes, self.knobs
            got = layer.frame(t, act)
            cols = got if cols is None else [SC.add(a, b) for a, b in zip(cols, got)]
        strobe = self.d.get("strobe")
        if strobe is not None:
            strobe = act if strobe == "energy" else strobe
        sh = None if not strobe else SC.STROBE_SLOW + round((SC.STROBE_FAST - SC.STROBE_SLOW) * strobe)
        return [(c, sh) for c in cols]


# ------------------------------------------------------------------ scenes that listen
BUILTIN = [check(d) for d in [
    {"id": "organ", "name": "Colour Organ", "group": "party", "desc": "bass in red, mids in green, highs in blue",
     "layers": [{"pattern": "sound", "band": 1, "colors": ["#ff0000", "#ff0030"]},
                {"pattern": "sound", "band": 2, "colors": ["#00ff30"], "only": "even"},
                {"pattern": "sound", "band": 3, "colors": ["#0050ff"], "only": "odd"}]},
    {"id": "vu", "name": "Level Meter", "group": "party", "desc": "the lights fill up with the volume",
     "layers": [{"pattern": "sound", "band": 0, "spread": 1, "colors": ["#00ff20", "#00ff20", "#ffb000", "#ff0000"]}]},
    {"id": "basshit", "name": "Bass Hit", "group": "party", "desc": "a deep violet glow that flashes magenta with the kick drum",
     "layers": [{"pattern": "solid", "colors": [[.25, 0, .6, 0, 0, .6]], "level": .35},
                {"pattern": "sound", "band": 1, "colors": [[1, .1, .85, 0, 0, .5]]}]},
    {"id": "beatwheel", "name": "Beat Wheel", "group": "party", "desc": "a new colour on every beat, as loud as the room",
     "layers": [{"pattern": "formula", "rate": 2, "colors": ["#ff0040", "#ff8000", "#00ff60", "#00d0ff", "#8000ff"],
                 "bright": ".3 + .7 * level", "mix": "floor(rand(floor(beat) * 7 + i) * 5) / 4"}]},
    {"id": "shimmer", "name": "Shimmer", "group": "ambient", "desc": "cool wash; cymbals and voices make it glitter in ice blue",
     "layers": [{"pattern": "fade", "rate": .05, "spread": .4, "colors": ["#0030ff", "#00b0a0", "#5000c0"], "level": .5},
                {"pattern": "sound", "band": 3, "colors": ["#60b0ff", "#90d0ff"], "level": .5}]},
    {"id": "heat", "name": "Heat Map", "group": "party", "desc": "one colour for the room: blue when quiet, through green and gold to red when loud",
     "layers": [{"pattern": "sound", "band": 0, "shift": 1, "floor": .3,
                 "colors": ["#0020ff", "#00c0ff", "#00ff40", "#ffd000", "#ff5000", "#ff0000"]}]},
    {"id": "sunburst", "name": "Sunburst", "group": "party", "desc": "smouldering orange; the kick drum throws gold",
     "layers": [{"pattern": "wobble", "rate": .3, "colors": [[1, .12, 0, 0, .3, 0], [.8, 0, 0, 0, .1, 0]], "low": .2, "high": .45},
                {"pattern": "sound", "band": 1, "colors": [[1, .55, .05, .25, 1, 0]]}]},
    {"id": "neon", "name": "Neon Pulse", "group": "party", "desc": "pink, cyan, lime and yellow thumping along the lights on the beat",
     "layers": [{"pattern": "pulse", "rate": 2, "spread": .25, "floor": .06, "decay": 3,
                 "colors": ["#ff00a0", "#00e0ff", [.3, 1, 0, 1, 0, 0], "#ffe000"]}]},
    {"id": "icefire", "name": "Ice and Fire", "group": "party", "desc": "bass burns orange on one side; cymbals and voices freeze the other",
     "layers": [{"pattern": "sound", "band": 1, "colors": [[1, .15, 0, 0, .5, 0]], "only": "first", "floor": .08},
                {"pattern": "sound", "band": 3, "colors": ["#30b0ff", "#b0f0ff"], "only": "second", "floor": .08}]},
    {"id": "runner", "name": "Beat Runner", "group": "party", "desc": "a lime runner steps along a deep blue rig, one light a beat",
     "layers": [{"pattern": "chase", "rate": 2, "beat": 1, "width": 1.3, "colors": [[.2, 1, 0, 1, 0, 0], "#0008a0"]},
                {"pattern": "sound", "band": 1, "colors": ["#2040ff"], "level": .35}]},
    {"id": "canopy", "name": "Canopy", "group": "ambient", "desc": "greens drifting like leaves; the melody lets the sun through",
     "layers": [{"pattern": "fade", "rate": .04, "spread": .3, "colors": ["#00a020", [.1, .6, 0, .8, 0, 0], "#00806a"], "level": .45},
                {"pattern": "sound", "band": 2, "colors": [[.8, 1, 0, .6, .7, 0], [1, .8, .1, .2, .8, 0]], "level": .8}]},
    {"id": "offbeat", "name": "Offbeat", "group": "party", "desc": "gold on the beat, violet in between, on alternate lights",
     "layers": [{"pattern": "pulse", "rate": 2, "spread": .5, "floor": .04, "decay": 4.5, "colors": [[1, .6, 0, 0, 1, 0]], "only": "odd"},
                {"pattern": "pulse", "rate": 2, "spread": .5, "floor": .04, "decay": 4.5, "colors": ["#7000ff"], "only": "even"}]},
    {"id": "ripple", "name": "Ripple", "group": "ambient", "desc": "teal to violet, rolling along the lights (made of formulas: share it to see how)",
     "layers": [{"pattern": "formula", "colors": ["#00c0a0", "#2040ff", "#9000ff"],
                 "bright": ".25 + .75 * wave(t / 5 - x * (.2 + 1.2 * a))", "mix": "wave(t / 11 + x * b)"}],
     "knobs": {"a": "Ripples", "b": "Colours"}},
    # high energy: something different on every beat, and a new idea every bar or so
    {"id": "scatter", "name": "Scatter", "group": "party", "desc": "a different handful of lights in different colours on every beat",
     "layers": [{"pattern": "formula", "wheel": 1, "colors": ["#ffffff"],
                 "bright": "step(.45, rand(floor(beat) * 7 + i)) * pulse(beat, 2.5)", "mix": "rand(floor(beat) * 13 + i * 3)"}]},
    {"id": "riot", "name": "Riot", "group": "party", "desc": "red, blue and white cutting at random on the beat, with a glint on the cymbals",
     "layers": [{"pattern": "snap", "rate": 2, "colors": ["#ff0000", "#0030ff", "#ffffff", "#000000", "#000000", "#ff0000"]},
                {"pattern": "sound", "band": 3, "colors": ["#ffffff"], "level": .25}]},
    {"id": "switchback", "name": "Switchback", "group": "party", "desc": "a new pattern and colour every bar: a sweep, then alternating lights, then all together",
     "layers": [{"pattern": "formula", "wheel": 1, "colors": ["#ffffff"],
                 "bright": "pick(rand(floor(beat / 4)) < .34, pulse(beat * 2 - x * 2, 5), pick(rand(floor(beat / 4)) < .67, (frac((i + floor(beat)) / 2) < .5) * pulse(beat, 3), pulse(beat, 4)))",
                 "mix": "rand(floor(beat / 4) + 50) + x * .15"}]},
    {"id": "pinball", "name": "Pinball", "group": "party", "desc": "one light fires on each beat, another on the half beat, never where you expect",
     "layers": [{"pattern": "formula", "colors": ["#ff0080", "#ffd000"],
                 "bright": "pulse(beat, 3) * (i == floor(rand(floor(beat)) * n))", "mix": "rand(floor(beat) + 9)"},
                {"pattern": "formula", "colors": ["#00e0ff", "#4000ff"],
                 "bright": "pulse(beat * 2, 5) * (i == floor(rand(floor(beat * 2) + 77) * n)) * .8", "mix": "rand(floor(beat * 2) + 5)"},
                {"pattern": "solid", "colors": ["#10002a"], "level": .5}]},
    {"id": "buildup", "name": "Build-up", "group": "party", "desc": "eight bars that wind up: on the beat, then twice, then four times as fast, from blue to white, and drop",
     "layers": [{"pattern": "formula", "colors": ["#0020ff", "#00c0ff", "#ffffff"],
                 "bright": "pulse(beat * pick(frac(beat / 32) > .75, 4, pick(frac(beat / 32) > .5, 2, 1)), 4) * (.5 + .5 * frac(beat / 32))",
                 "mix": "frac(beat / 32)"}]},
    {"id": "wildfire", "name": "Wildfire", "group": "party", "desc": "the two halves of the rig trade blows on the beat, in a new colour every bar; a harder kick hits brighter",
     "layers": [{"pattern": "formula", "wheel": 1, "colors": ["#ffffff"],
                 "bright": "pulse(beat, 4) * (.55 + .45 * bass) * ((x < .5) == (frac(floor(beat) / 2) < .5))", "mix": "frac(floor(beat / 4) * .37)"}]},
    {"id": "limelight", "name": "Limelight", "group": "ambient", "desc": "plain warm white that swells with the music: for a band, not a party",
     "layers": [{"pattern": "sound", "band": 0, "floor": .35, "colors": [[1, .62, .28, 0, .7, 0]]}]},
]]
BUILTIN_BY_KEY = {d["id"]: d for d in BUILTIN}


# ------------------------------------------------------------------ one list of built-in and data scenes
def on_beat(d):
    """Whether a scene described as data takes its timing from the beat (as against the sound itself, or nothing)."""
    return any(layer["pattern"] in ("pulse", "snap") or layer["pattern"] == "chase" and layer.get("beat")
               or layer["pattern"] == "formula" and re.search(r"\bbeat\b", layer["bright"] + " " + layer["mix"]) for layer in d["layers"])


def wants_mic(d):
    """Whether a scene is mostly what the microphone hears, so that without one it only idles."""
    hears = any(layer["pattern"] == "sound" or layer["pattern"] == "formula"
                and re.search(r"\b(level|bass|mid|high)\b", layer["bright"] + " " + layer["mix"]) for layer in d["layers"])
    return bool(hears) and not on_beat(d)


def listing(lib):
    out = [{"key": s.key, "name": s.name, "group": s.group, "desc": s.desc, "shuffle": s.shuffle} for s in SC.SCENES]
    for c, s in zip(out, SC.SCENES):
        if issubclass(s, SC.NoteScene):
            c["midi"] = True            # dark unless notes are being played
        if "beats" in s.frame.__code__.co_names:
            c["beat"] = True            # steps on the beat while music is followed
    out += [{"key": d["id"], "name": d["name"], "group": d["group"], "desc": d["desc"], "shuffle": True, "data": True, **({"knobs": d["knobs"]} if "knobs" in d else {}),
             **({"beat": True} if on_beat(d) else {}), **({"mic": True} if wants_mic(d) else {})} for d in BUILTIN]
    for sid in sorted(lib or {}):
        try:
            d = check(lib[sid])
        except ValueError:
            continue
        out.append({"key": PREFIX + sid, "name": d["name"], "group": d["group"], "desc": d["desc"], "shuffle": "strobe" not in d, "custom": True})
        if any(layer["pattern"] == "notes" for layer in d["layers"]):
            out[-1]["midi"] = True
        if "knobs" in d:
            out[-1]["knobs"] = d["knobs"]
        if on_beat(d):
            out[-1]["beat"] = True
        if wants_mic(d):
            out[-1]["mic"] = True
    return out


def known(key, lib):
    if key in SC.SCENE_BY_KEY or key in BUILTIN_BY_KEY:
        return True
    return isinstance(key, str) and key.startswith(PREFIX) and key[len(PREFIX):] in (lib or {})


def make(key, n, rng, lib, zones=None):
    """A running scene for a key. Falls back to the first built-in scene if the key is gone."""
    if key in SC.SCENE_BY_KEY:
        return SC.SCENE_BY_KEY[key](n, rng)
    try:
        return DataScene(n, rng, BUILTIN_BY_KEY[key] if key in BUILTIN_BY_KEY else check(lib[key[len(PREFIX):]]), zones)
    except (KeyError, TypeError, ValueError):
        return SC.SCENES[0](n, rng)
