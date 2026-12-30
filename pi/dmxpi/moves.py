"""Ready-made movement for the lights that can be aimed.

A Layers scene names what it wants, beside its layers:

    moves = [move("circle", size=.6, hear="bass")]

Any other scene makes a Mover in setup() and gives look() what it says:

    def setup(self):
        self.go = Mover(self, "circle", size=.6, hear="bass")

    def frame(self, t, energy):
        aim = self.go(t, energy)
        return [look(RED, **aim[light.i]) for light in self.lights]

It works in the room itself, so it is right however a light is mounted: lights up high
play on the floor, lights standing on the floor play on the ceiling. Pars are left alone.
"""
import math

KINDS = {
    "circle": "each head draws a circle of its own",
    "eight": "each head draws a figure of eight",
    "sweep": "side to side",
    "nod": "towards the audience and back",
    "ring": "all heads on one spot, which walks round the room",
    "fan": "together in the middle, then opened out wide",
    "jump": "a new place every few beats, or on every hit of what it hears",
}
NUMBERS = {                 # name: (lowest, highest, default)
    "size": (0, 1, .5),     # how far it goes: 1 is the whole room
    "rate": (0, 2, .12),    # times round a second, at the middle of the Energy slider
    "spread": (0, 1, .5),   # how far each head lags the one before; 0 is all together
    "every": (1, 64, 4),    # jump: beats between jumps
}
BANDS = {"loudness": 0, "bass": 1, "mids": 2, "highs": 3}
MAX = 4
REST = .5                   # seconds a jumping head gets at the least, so that its motors arrive


def move(kind, **more):
    """One movement, for a scene's `moves`: move("fan", size=.8, hear="bass"). hear is "loudness",
    "bass", "mids" or "highs": the movement grows with it. group keeps it to one named group."""
    return dict(more, kind=kind)


def check(d):
    """A movement with its defaults filled in. Raises ValueError."""
    if not isinstance(d, dict) or d.get("kind") not in KINDS:
        raise ValueError("a movement is one of " + ", ".join(KINDS))
    extra = set(d) - set(NUMBERS) - {"kind", "hear", "group"}
    if extra:
        raise ValueError("a movement does not take " + ", ".join(sorted(extra)))
    out = {"kind": d["kind"]}
    for k, (lo, hi, default) in NUMBERS.items():
        v = d.get(k, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError("%s is a number from %g to %g" % (k, lo, hi))
        out[k] = float(v)
    if d.get("hear") is not None:
        if d["hear"] not in BANDS:
            raise ValueError("hear is one of " + ", ".join(BANDS))
        out["hear"] = d["hear"]
    if d.get("group"):
        if not isinstance(d["group"], str) or not 1 <= len(d["group"].strip()) <= 16 or not d["group"].isprintable():
            raise ValueError("a group's name is up to 16 characters")
        out["group"] = d["group"].strip()
    return out


class Mover:
    """Where the heads point, frame by frame. Call it once a frame with t and energy: it gives
    one dict per light, {"at": (x, y, z)} for the heads it moves and {} for the rest."""

    def __init__(self, scene, kind, **more):
        self.scene, self.s = scene, check(dict(more, kind=kind))
        self.p, self.last = 0.0, None
        self.beat = self.jumped = None
        self.own = 0.0
        self.places = {}

    def _jump(self, t, dt, act):
        s, scene = self.s, self.scene
        self.own += dt * (1 + 2 * act)              # beats of its own, while no music is followed
        if s.get("hear") and scene.sound is not None:
            go = scene.hit(t, s["hear"])
        else:
            n = int((self.own if scene.sync is None else scene.sync) // s["every"])
            go, self.beat = n != self.beat, n
        if self.jumped is None or go and not 0 <= t - self.jumped < REST:
            self.jumped, self.places = t, {}

    def __call__(self, t, energy):
        s, scene = self.s, self.scene
        dt = 0.0 if self.last is None else min(max(t - self.last, 0.0), .5)
        self.last = t
        self.p += dt * s["rate"] * (.4 + 1.2 * energy)
        kind, size = s["kind"], s["size"]
        if kind == "jump":
            self._jump(t, dt, energy)
        heard = scene.hear(t, s["hear"], .8) if s.get("hear") and scene.sound is not None else None
        if s.get("hear") and kind != "jump":
            size *= .5 if heard is None else .1 + .9 * heard      # no microphone: half size, on its own
        out = [{} for _ in scene.lights]
        heads = [(j, x) for j, x in enumerate(scene.lights) if x.head and s.get("group") in (None, x.zone)]
        for k, (j, light) in enumerate(heads):
            w, d, h = (light.room[a] for a in "wdh")
            u = k / (len(heads) - 1) if len(heads) > 1 else .5
            a = 6.2832 * (self.p - (0 if kind in ("ring", "fan") else s["spread"] * k / len(heads)))
            x, z, reach = light.x, d * .5, .45 * size
            if kind == "circle":
                r = reach * min(w, d)
                x, z = x + r * math.cos(a), z + r * math.sin(a)
            elif kind == "eight":
                r = reach * min(w, d)
                x, z = x + r * math.sin(a), z + r * math.sin(2 * a)
            elif kind == "sweep":
                x += reach * w * math.sin(a)
            elif kind == "nod":
                z += reach * d * math.sin(a)
            elif kind == "ring":
                x, z = w / 2 + reach * w * math.cos(a), z + reach * d * math.sin(a)
            elif kind == "fan":
                wide = size if heard is not None else size * (.5 - .5 * math.cos(a))
                x = w / 2 + (u - .5) * w * wide
            else:
                if j not in self.places:
                    self.places[j] = scene.rng.uniform(-1, 1), scene.rng.uniform(-1, 1)
                a, b = self.places[j]
                x, z = w / 2 + reach * w * a, z + reach * d * b
            out[j] = {"at": (min(max(x, 0.0), w), 0.0 if light.y > h / 2 else h, min(max(z, 0.0), d))}
        return out
