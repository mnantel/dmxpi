"""What the moving heads do in a scene that does not aim them itself.

A scene names it in one line, whichever kind of scene it is:

    heads = part("jump", every=4, pattern="change", prism="hits")

The engine plays the part on top of the colours the scene works out, so a scene made for pars
moves as well. A scene that aims its lights itself is left alone, and so is a light that has
been told not to follow. heads = False keeps them where the user has aimed them.

The part takes its cues from the scene: "change" is a sudden change in what the lights show,
so heads move on the same instant as the colours, with music and without.
"""
import math

from . import moves

KINDS = dict({k: v for k, v in moves.KINDS.items() if k != "jump"},
             jump="somewhere new on every few changes in the scene, by turns in the dark and with the light on",
             creep="slowly to somewhere new, then still for a while",
             strike="somewhere new each time the light has gone dark",
             mix="all the lively ones in turn: whirls, whips, spirals, drops and jumps, a new one every so often",
             still="stays where it is aimed; only the beam plays")
NUMBERS = {                  # name: (lowest, highest, default)
    "size": (0, 1, .5),      # how far it goes: 1 is the whole room, or as far over as a light on the floor is let
    "rate": (0, 1, .06),     # times round a second
    "spread": (0, 1, .5),    # how far each head lags the one before
    "every": (1, 64, 4),     # jump: changes in the scene between jumps
    "level": (0, 1, 1),      # brightness of the heads next to the other lights
    "colour": (1, 60, 5),    # a head with a colour wheel: seconds a colour stays at the least (jump: it changes as it jumps)
    "wind": (0, 64, 0),      # beats over which it winds up, narrower and faster, before it bursts open
}
WORDS = {"pattern": ("none", "one", "change"), "prism": ("off", "on", "hits"), "ring": ("same", "contrast")}
PRISM = 2.0, 8.0             # seconds it stays in after a hit, and from one time to the next at the least
MIX = {"whirl": 1.2, "whip": 1.4, "spiral": 1, "drop": 1, "eight": 1.6, "jump": 1}      # and how fast each goes round, next to `rate`
MIX_FOR = 7, 12              # seconds of each, in the middle of the Energy slider
PATTERN_EVERY = 4            # moves (jumps, strikes...) between new patterns
AFTER = {"ambient": dict(kind="eight", size=.7, rate=.035, zoom=.8, pattern="one"),
         "party": dict(kind="mix", size=.95, rate=.12, pattern="change", prism="hits", ring="contrast"),
         "spooky": dict(kind="creep", size=.9, zoom=.3, level=.6),
         "moving": dict(kind="whirl", size=.9, rate=.09),
         "midi": dict(kind="jump", size=.9),
         "mine": dict(kind="eight", size=.8, rate=.07, pattern="one")}


def part(kind, **more):
    """What moving heads do, for a scene's `heads`: part("sweep", hear="bass", prism="hits")."""
    return check(dict(more, kind=kind))


def check(d):
    """A part with its defaults filled in. Raises ValueError."""
    if not isinstance(d, dict) or d.get("kind") not in KINDS:
        raise ValueError("heads is part(...) of " + ", ".join(KINDS))
    extra = set(d) - set(NUMBERS) - set(WORDS) - {"kind", "hear", "zoom", "turn", "frost"}
    if extra:
        raise ValueError("a part does not take " + ", ".join(sorted(extra)))
    num = lambda v, lo, hi: not isinstance(v, bool) and isinstance(v, (int, float)) and lo <= v <= hi
    out = {"kind": d["kind"]}
    for k, (lo, hi, default) in NUMBERS.items():
        if not num(d.get(k, default), lo, hi):
            raise ValueError("%s is a number from %g to %g" % (k, lo, hi))
        out[k] = float(d.get(k, default))
    for k, words in WORDS.items():
        if d.get(k, words[0]) not in words:
            raise ValueError("%s is one of %s" % (k, ", ".join(words)))
        out[k] = d.get(k, words[0])
    if d.get("hear") is not None:
        if d["hear"] not in moves.BANDS:
            raise ValueError("hear is one of " + ", ".join(moves.BANDS))
        out["hear"] = d["hear"]
    for k in ("zoom", "turn", "frost"):
        if d.get(k) is not None:
            if not num(d[k], 0, 1):
                raise ValueError("%s is a number from 0 to 1" % k)
            out[k] = float(d[k])
    return out


def text(d):
    """A part as the Python that makes it."""
    val = lambda v: '"%s"' % v if isinstance(v, str) else "%g" % v
    same = lambda k, v: k in NUMBERS and v == NUMBERS[k][2] or k in WORDS and v == WORDS[k][0]
    return "part(%s)" % ", ".join([val(d["kind"])] + ["%s=%s" % (k, val(v)) for k, v in d.items() if k != "kind" and not same(k, v)])


def of(heads, group, default=True):
    """The part to play for what a scene says: its own, none, or the one that suits its group."""
    if heads:
        return check(heads)
    return check(AFTER.get(group, AFTER["mine"])) if heads is None and default else None


def designs(names):
    """The numbers of the patterns worth showing on a gobo wheel: not the open hole, nor shaking or scrolling ones."""
    return [k for k, n in enumerate(names) if not any(w in n.lower() for w in ("open", "shak", "scroll", "circle", "closed", "rotat", "slot"))]


PRIVATE = ("at", "lean", "rest", "level", "now", "colour", "leap")      # for the engine; the rest is for the beam


class Player:
    """Plays a part beside a scene. Call it once a frame with what the scene showed; it gives a
    dict per light: {"lean": (x, z)}, or {"at": (x, y, z), "rest": (x, y, z)} for one up high, with "level": 1, "now": True as it jumps, "leap": whether it does, and zoom, gobo and so on},
    or {} for a light that cannot be aimed."""

    def __init__(self, spec, ear):
        self.s, self.ear = spec, ear              # ear: a bare Scene, for hear(), hit() and chance
        self.kind, self.until, self.gos, self.seen = spec["kind"], None, {}, set()
        self.old, self.changed, self.changes = None, -9.0, 0
        self.spot, self.dark, self.picked, self.steps = {}, {}, {}, {}
        self.prism = -9.0
        self.last = None
        self.wound = 0.0
        self.places = moves.Mover(ear, "jump")          # for the places it picks

    def _go(self):
        """What works out the path for what is played now, or None for a kind that is not one."""
        s, kind = self.s, self.kind
        if kind not in moves.KINDS or kind == "jump":
            return None
        if kind not in self.gos:
            self.gos[kind] = moves.Mover(self.ear, kind, size=s["size"], rate=s["rate"], spread=s["spread"], every=4 if s["kind"] == "mix" else s["every"], **({"hear": s["hear"]} if s.get("hear") else {}))
        return self.gos[kind]

    def _mix(self, t, energy, cue):
        """Goes on to the next movement when its time is up, on a change in the scene if one comes soon. True when it does."""
        if self.until is not None and t < self.until and self.until - t < 60 or self.until is not None and not cue and 0 <= t - self.until < 3:
            return False
        self.seen = self.seen if len(self.seen) < len(MIX) else {self.kind}
        self.kind = self.ear.rng.choice([k for k in MIX if k not in self.seen])
        self.seen.add(self.kind)
        first, self.until = self.until is None, t + self.ear.rng.uniform(*MIX_FOR) / (.6 + .8 * energy)
        return not first

    def _somewhere(self, light, j):
        if light.lands:
            x, z = self.places._place(j)
            return self.s["size"] * x, self.s["size"] * z
        r, k = light.room, .45 * self.s["size"]
        a, b = self.ear.rng.uniform(-1, 1), self.ear.rng.uniform(-1, 1)
        clip = lambda v, top: min(max(v, 0.0), top)
        x, z = (light.x + r["w"] / 2) / 2, (light.z + r["d"] / 2) / 2          # about half way from its own spot to the middle of the room
        return (clip(x + k * r["w"] * a, r["w"]), 0.0 if light.y > r["h"] / 2 else r["h"], clip(z + k * r["d"] * b, r["d"]))

    def _gobo(self, j, light, fresh):
        """{which wheel: which pattern} for a light."""
        s = self.s
        role = next((r for r in ("gobo2", "gobo") if r in light.can and designs(light.slots.get(r, ()))), None)
        if role is None or s["pattern"] == "none":
            return {}
        if j not in self.picked or fresh and s["pattern"] == "change":
            all_of = designs(light.slots[role])
            self.picked[j] = self.ear.rng.choice([k for k in all_of if k != self.picked.get(j)] or all_of)
        out = {role: self.picked[j]}
        other = "gobo" if role == "gobo2" else "gobo2"
        if other in light.can:
            out[other] = 0
        if role + "_rot" in light.can:
            out[role + "_rot"] = s.get("turn", .8)
        return out

    def __call__(self, t, energy, shown, beat=None):
        """shown: [(r, g, b)] as each light has it. beat: the scene's own count of beats, where it has one."""
        s, ear = self.s, self.ear
        dt = 0.0 if self.last is None else min(max(t - self.last, 0.0), .5)
        self.last = t
        rise = max((max(b - a for a, b in zip(x, y)) for x, y in zip(self.old or shown, shown)), default=0)
        self.old = shown
        cue = rise > .3 and not 0 <= t - self.changed < .2
        if cue:
            self.changed, self.changes = t, self.changes + 1
        wind = None
        if s["wind"]:
            self.wound = beat if beat is not None else self.wound + dt * 2
            wind = self.wound / s["wind"] % 1
        turned = s["kind"] == "mix" and self._mix(t, energy, cue)
        kind, go = self.kind, self._go()
        if go:
            go.s["rate"] = s["rate"] * (MIX[kind] if s["kind"] == "mix" else 1) * (1 if wind is None else .3 + 1.4 * wind)
        paths = go(t, energy) if go else None
        if s["prism"] == "hits" and (ear.hit(t, "bass") if ear.sound is not None else cue and self.changes % 8 == 0):
            self.prism = t if not 0 <= t - self.prism < PRISM[1] else self.prism
        out = []
        for j, light in enumerate(ear.lights):
            if not light.head:
                out.append({})
                continue
            lum = max(shown[j])
            on, since = self.dark.get(j, (False, t))
            if lum > .3:
                on, since = True, t
            struck = on and lum < .15 and t - since > .15
            self.dark[j] = (False if struck else on), since
            fresh, leap = turned, False
            if paths:
                at = paths[j].get("lean") or paths[j].get("at")
            elif kind == "still":
                at, fresh = None, cue and self.changes % (4 * PATTERN_EVERY) == 0
            elif kind == "creep":
                a, b, t0, secs, wait = self.spot.get(j, (None,) * 5)
                if a is None or t > t0 + secs + wait or t < t0:
                    a, b = b or self._somewhere(light, j), self._somewhere(light, j)
                    secs, wait = ear.rng.uniform(4, 9) / (.5 + energy), ear.rng.uniform(2, 7)
                    self.spot[j], t0 = (a, b, t, secs, wait), t
                k = min(max((t - t0) / secs, 0.0), 1.0)
                k = k * k * (3 - 2 * k)
                at = tuple(p + (q - p) * k for p, q in zip(a, b))
            else:
                move = struck if kind == "strike" else cue and self.changes % int(4 if s["kind"] == "mix" else s["every"]) == 0
                if j not in self.spot or move:
                    self.spot[j] = self._somewhere(light, j)
                    self.steps[j] = self.steps.get(j, 0) + 1
                    fresh = fresh or self.steps[j] % PATTERN_EVERY == 0
                at = self.spot[j]
                leap = kind == "strike" or self.steps[j] % 2 == 1           # every other jump is a flight across with the light on
            mine = {"level": s["level"], "colour": s["colour"], "leap": leap}
            if kind == "jump":
                mine["now"] = move and leap         # in the dark already: the moment for a colour wheel to turn as well
            if at and len(at) == 2:
                mine["lean"] = at
            elif at:
                mine.update(at=at, rest=(light.x, at[1], light.z))
            mine.update(self._gobo(j, light, fresh))
            zoom = s.get("zoom")
            if wind is not None:
                zoom = 1.0 if self.wound % s["wind"] < 2 else .9 * (1 - wind)
            elif zoom is not None and s.get("hear") and ear.sound is not None:
                zoom = min(zoom + .4 * ear.hear(t, s["hear"], .8), 1.0)
            if zoom is not None:
                mine["zoom"] = zoom
            if s.get("frost") is not None:
                mine["frost"] = s["frost"]
            if "prism" in light.can:
                mine["prism"] = 1 if s["prism"] == "on" or t - self.prism < PRISM[0] or wind is not None and self.wound % s["wind"] < 4 and s["prism"] == "hits" else 0
            if s["ring"] == "contrast" and "ring" in light.can and lum > 0:
                r, g, b = (x / lum for x in shown[j])
                pale = min(r, g, b)
                mine["ring"] = [0.0, .2 * lum, lum, 0.0, 0.0, 0.0] if pale > .6 else [lum * (1 + pale - x) for x in (r, g, b)] + [0.0, 0.0, 0.0]
            out.append({k: v for k, v in mine.items() if k in PRIVATE or k in light.can})
        return out
