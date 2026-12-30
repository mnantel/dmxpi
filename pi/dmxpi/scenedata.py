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

A scene may move the lights that can be aimed: "moves", a list of up to four of
{"kind": "circle", "size": .5, "rate": .12, "spread": .5, "hear": "bass", "group": "Truss"}: see moves.py. "beam": {"zoom": .3, "gobo": "Dots"} sets the
beams of the lights that have such things, each 0..1 or, for a gobo, prism or wheel, a number or a name.

Anything not listed here is refused, so a controller never half-understands a scene; that
is what the format number is for.
"""
import json
import math
import random
import re

from . import formula, profiles
from . import moves as MV
from . import parts
from . import scenes as SC

FORMAT = 1
MAX_LAYERS = 4
MAX_COLORS = 8
MAX_EACH = 16               # the "each" pattern holds a colour per light
GROUPS = ("ambient", "party", "moving", "spooky", "midi", "mine")
ONLY = ("all", "odd", "even", "first", "second")
OVER = "="                  # in the library, "=aurora" is the user's own version of the built-in scene "aurora"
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
            "moves": {"kinds": dict(MV.KINDS), "numbers": {k: list(v) for k, v in MV.NUMBERS.items()}, "hear": list(MV.BANDS)},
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
    if d.get("moves"):
        if not isinstance(d["moves"], (list, tuple)) or len(d["moves"]) > MV.MAX:
            raise ValueError("moves is a list of up to %d movements" % MV.MAX)
        out["moves"] = [MV.check(x) for x in d["moves"]]
    if d.get("beam"):
        if not isinstance(d["beam"], dict) or set(d["beam"]) - set(profiles.BEAM):
            raise ValueError("beam is {name: number}, of " + ", ".join(profiles.BEAM))
        out["beam"] = {k: v.strip()[:40] if isinstance(v, str) and k in profiles.SLOTTED else _num(v, 0, profiles.MAX_SLOTS if k in profiles.SLOTTED else 1, k) for k, v in d["beam"].items()}
    if d.get("heads") is not None:
        out["heads"] = parts.check(d["heads"]) if d["heads"] else False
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

    def __init__(self, n, rng, d, zones=None, lights=None):
        self.d, self.zones = d, zones
        self.fog = (d["fog"]["every"], d["fog"]["for"]) if "fog" in d else None
        super().__init__(n, rng, lights)

    def setup(self):
        self.parts = [LAYERS[spec["pattern"]](spec, self.n, self.rng, self.zones) for spec in self.d["layers"]]
        self.movers = [MV.Mover(self, **m) for m in self.d.get("moves", ())]

    def frame(self, t, act):
        cols = None
        for part in self.parts:
            part.sync, part.sound, part.notes, part.knobs = self.sync, self.sound, self.notes, self.knobs
            got = part.frame(t, act)
            cols = got if cols is None else [SC.add(a, b) for a, b in zip(cols, got)]
        strobe = self.d.get("strobe")
        if strobe is not None:
            strobe = act if strobe == "energy" else strobe
        sh = None if not strobe else SC.STROBE_SLOW + round((SC.STROBE_FAST - SC.STROBE_SLOW) * strobe)
        beam = self.d.get("beam") or {}
        if not self.movers and not beam:
            return [(c, sh) for c in cols]
        aim = [dict(beam) for _ in cols]
        for mover in self.movers:
            for mine, new in zip(aim, mover(t, act)):
                mine.update(new)
        return [(c, sh, a) for c, a in zip(cols, aim)]


def layer(pattern, **numbers):
    """One layer, for a Layers scene: layer("pulse", colors=["#ff0000"], rate=2). See PATTERNS."""
    return dict(numbers, pattern=pattern)


class Layers(DataScene):
    """A scene that is up to four layers added together, written as Python:

        class Embers(Layers):
            name, group, desc = "Embers", "ambient", "a slow orange flicker"
            layers = [layer("wobble", colors=["#ff3000", "#ff8000"], low=.4, high=.9, rate=.6)]

    With moves = [move("circle", hear="bass")] its moving heads move as well (see moves.py),
    and beam = {"zoom": .3, "gobo": "Dots"} sets the beams.
    frame() gives the finished colours, so a scene can call super().frame() and carry on from there."""
    layers = ()
    moves = ()
    beam = {}
    strobe = None

    @classmethod
    def definition(cls):
        d = {"id": cls.key, "name": cls.name, "group": cls.group, "desc": cls.desc, "layers": list(cls.layers)}
        if cls.sliders:
            d["knobs"] = dict(cls.sliders)
        if cls.moves:
            d["moves"] = [cls.moves] if isinstance(cls.moves, dict) else list(cls.moves)
        if cls.beam:
            d["beam"] = dict(cls.beam)
        if cls.heads is not None:
            d["heads"] = cls.heads
        if cls.strobe is not None:
            d["strobe"] = cls.strobe
        if cls.fog:
            d["fog"] = {"every": cls.fog[0], "for": cls.fog[1]}
        return check(d)

    def __init__(self, n, rng, lights=None):
        super().__init__(n, rng, self.definition(), [x.zone for x in lights or ()], lights)


def as_python(d):
    """The Python that plays a scene definition: what the editor shows for one made of layers."""
    def val(v):
        return repr(int(v)) if isinstance(v, float) and v == int(v) else json.dumps(v, ensure_ascii=False)

    def colour_text(c):
        return "#" + "".join("%02x" % round(255 * x) for x in c[:3]) if not any(c[3:]) else [round(x, 3) for x in c]
    d = check(d)
    name = "".join(w.capitalize() for w in re.findall(r"[A-Za-z0-9]+", d["name"])) or "Mine"
    out = ["from dmxkit import *", "", "", "class %s(Layers):" % (name if name[0].isalpha() else "Scene" + name),
           "    name = " + val(d["name"]), "    group = " + val(d["group"]), "    desc = " + val(d["desc"])]
    if "knobs" in d:
        out.append("    sliders = " + val(d["knobs"]))
    if "strobe" in d:
        out.append("    strobe = " + val(d["strobe"]))
    if "fog" in d:
        out.append("    fog = (%s, %s)" % (val(d["fog"]["every"]), val(d["fog"]["for"])))
    out.append("    layers = [")
    for x in d["layers"]:
        args = [val(x["pattern"])] + (["colors=" + val([colour_text(c) for c in x["colors"]])] if x.get("colors") else [])
        args += ["%s=%s" % (k, val(v)) for k, v in x.items() if k not in ("pattern", "colors") and not (k == "level" and v == 1)]
        out.append("        layer(%s)," % ", ".join(args))
    out.append("    ]")
    if "moves" in d:
        args = [", ".join([val(m["kind"])] + ["%s=%s" % (k, val(v)) for k, v in m.items() if k != "kind" and not (k in MV.NUMBERS and v == MV.NUMBERS[k][2])]) for m in d["moves"]]
        out.append("    moves = [%s]" % ", ".join("move(%s)" % a for a in args))
    if "beam" in d:
        out.append("    beam = {%s}" % ", ".join("%s: %s" % (val(k), val(v)) for k, v in d["beam"].items()))
    if "heads" in d:
        out.append("    heads = " + (parts.text(d["heads"]) if d["heads"] else "False"))
    return "\n".join(out + [""])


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


def about(d):
    """The marks a scene made of layers gets in the listing."""
    out = {"knobs": d["knobs"]} if "knobs" in d else {}
    if any(layer["pattern"] == "notes" for layer in d["layers"]):
        out["midi"] = True
    if "moves" in d:
        out["moves"] = True
    if "heads" in d:
        out["heads"] = d["heads"]
    if on_beat(d) or any(m["kind"] == "jump" for m in d.get("moves", ())):
        out["beat"] = True
    if wants_mic(d):
        out["mic"] = True
    return out


def heads_of(scene):
    """The part moving heads play beside a running scene, or None. Built-in scenes have one only where it was written
    for them; the user's own get one that suits their group until they name another."""
    entry = getattr(scene, "meta", None)
    if entry is not None:                       # Python in a process of its own
        return parts.of(entry.get("heads"), entry.get("group"))
    if isinstance(scene, DataScene) and not isinstance(scene, Layers):
        return parts.of(scene.d.get("heads"), scene.d["group"])
    return parts.of(scene.heads, scene.group, False)


def is_code(entry):
    """Whether something in the controller's scene library is Python (see scenecode.py) rather than layers."""
    return isinstance(entry, dict) and "files" in entry


def listing(lib):
    """Every scene, built-in ones first. Those the user has rewritten in Python say "code", and those in which
    moving heads move, by the scene's own doing or by its part, say "mover"."""
    return [dict(x, mover=True) if x.get("moves") or x.get("heads", x.get("custom") or x.get("edited")) else x for x in _listing(lib)]


def _listing(lib):
    lib = lib or {}
    out = []
    for s in SC.SCENES:
        mine = lib.get(OVER + s.key)
        out.append(dict(mine["meta"], key=s.key, code=True, edited=True) if is_code(mine) else dict(s.about))
    for sid in sorted(lib):
        if sid.startswith(OVER):
            continue
        if is_code(lib[sid]):
            out.append(dict(lib[sid]["meta"], key=PREFIX + sid, custom=True, code=True))
            continue
        try:
            d = check(lib[sid])
        except ValueError:
            continue
        out.append(dict({"key": PREFIX + sid, "name": d["name"], "group": d["group"], "desc": d["desc"], "shuffle": "strobe" not in d, "custom": True}, **about(d)))
    return out


LOOK_LIGHTS, LOOK_STEPS = 4, 12


def look(key, lib):
    """What a scene looks like, for drawing it on a button: the on-screen colours of four lights at
    twelve moments, half a second apart, as hex (light by light within a moment). Each is the
    brightest of its half second, so that a flash does not fall in between."""
    scene = make(key, LOOK_LIGHTS, random.Random(7), lib)
    return look_of(scene)


def look_of(scene):
    from .engine import display_rgb
    out = bytearray()
    for k in range(LOOK_STEPS):
        best = [(0.0, 0.0, 0.0)] * LOOK_LIGHTS
        for j in range(8):
            for i, item in enumerate(SC.tidy(scene.frame((k + j / 8) / 2, .5), LOOK_LIGHTS)):
                rgb = display_rgb(item[0])
                if max(rgb) > max(best[i]):
                    best[i] = rgb
        for rgb in best:
            out += bytes(round(255 * min(max(v, 0.0), 1.0)) for v in rgb)
    return out.hex()


def known(key, lib):
    if not isinstance(key, str):
        return False
    return key in SC.SCENE_BY_KEY or key.startswith(PREFIX) and key[len(PREFIX):] in (lib or {}) and not key.startswith(PREFIX + OVER)


def code_of(key, lib):
    """The user's own Python for a scene, if that is what plays it: {"files", "meta"}, or None."""
    entry = (lib or {}).get(key[len(PREFIX):] if key.startswith(PREFIX) else OVER + key)
    return entry if is_code(entry) else None


def make(key, n, rng, lib, zones=None, lights=None, host=None):
    """A running scene for a key. Falls back to the first built-in scene if the key is gone. The
    user's own Python runs in `host`, a process of its own; without one it is not run at all."""
    entry = code_of(key, lib)
    if entry is not None and host is not None:
        return host.scene(key, entry, n, rng, lights)
    if key in SC.SCENE_BY_KEY:
        return SC.SCENE_BY_KEY[key](n, rng, lights)
    try:
        return DataScene(n, rng, check(lib[key[len(PREFIX):]]), zones or [x.zone for x in lights or ()], lights)
    except (KeyError, TypeError, ValueError):
        return SC.SCENES[0](n, rng, lights)


from . import scenecode  # noqa: E402  (the built-in scenes use what is above)

scenecode.load_builtin()
BUILTIN_BY_KEY = {s.key: s.definition() for s in SC.SCENES if issubclass(s, Layers) and s.about.get("data")}    # those that are only layers can be shared as data
