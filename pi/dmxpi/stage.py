"""The room the lights are in: where each one is, which way it faces, and where it points.

Metres and degrees throughout. x runs across the room from the left wall, y up from the
floor, and z from the back wall towards whoever is watching.

A light is mounted by its base. `rot` is [turn, lean, spin]: with [0, 0, 0] it stands on the
floor and shines straight up; `lean` tips it over (180 hangs it upside down, shining
straight down), `turn` is the direction it leans in (0 = towards the audience, 90 = towards
the right wall), and `spin` turns it on its own base, which matters for a moving head: it
says which way the middle of its pan faces.

A moving head's pan and tilt are 0..1 over its whole travel, with .5 the middle: there it
points straight away from its base. web/index.html does the same sums in JavaScript.
"""
import math

ROOM = {"w": 8.0, "d": 6.0, "h": 3.0}
SIZE = (1.0, 100.0)


def check_room(d):
    if not isinstance(d, dict):
        raise ValueError("a room is {w, d, h} in metres")
    out = {}
    for k, name in (("w", "width"), ("d", "depth"), ("h", "height")):
        v = d.get(k, ROOM[k])
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not SIZE[0] <= v <= SIZE[1]:
            raise ValueError("the room's %s is %d to %d metres" % (name, SIZE[0], SIZE[1]))
        out[k] = round(float(v), 2)
    return out


def triple(v, what, lo, hi):
    if not isinstance(v, (list, tuple)) or len(v) != 3 or any(isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or not lo <= x <= hi for x in v):
        raise ValueError("%s is three numbers from %g to %g" % (what, lo, hi))
    return [round(float(x), 2) for x in v]


def spread(i, n, room, head=False):
    """Where light i of n goes until someone says: along a truss at the back, or for a big rig along
    several, hanging and leaning a little towards the room."""
    rows = (n + 11) // 12
    per = math.ceil(n / rows)
    row, k = divmod(i, per)
    count = min(per, n - row * per)
    x = room["w"] * (k + .5) / count
    z = room["d"] * (.12 + (.6 * row / max(rows - 1, 1) if rows > 1 else 0))
    return [round(x, 2), round(room["h"] * .92, 2), round(z, 2)], [0.0, 180.0, 0.0] if head else [0.0, 150.0, 0.0]


# ---- turning a direction about an axis
def _y(v, a):
    c, s = math.cos(a), math.sin(a)
    return (v[0] * c + v[2] * s, v[1], -v[0] * s + v[2] * c)


def _x(v, a):
    c, s = math.cos(a), math.sin(a)
    return (v[0], v[1] * c - v[2] * s, v[1] * s + v[2] * c)


def to_room(v, rot):
    turn, lean, spin = (math.radians(a) for a in rot)
    return _y(_x(_y(v, spin), lean), turn)


def to_light(v, rot):
    turn, lean, spin = (math.radians(a) for a in rot)
    return _y(_x(_y(v, -turn), -lean), -spin)


# How big each kind of light is: from its position, which is what a head turns about, to its furthest
# corners, in metres. "swing" is the ball a head's lamp sweeps through. web/index.html has the same and draws them so.
SIZES = {"head": ((-.165, -.365, -.165), (.165, .075, .165)), "par": ((-.145, -.175, -.115), (.145, .11, .115)), "bar": ((-.475, -.045, -.05), (.475, .057, .05)),
         "strobe": ((-.22, -.05, -.13), (.22, .061, .13)), "panel": ((-.22, -.05, -.13), (.22, .061, .13)), "laser": ((-.11, -.12, -.08), (.11, .13, .08))}
SWING, GAP = .185, .005


def limits(body, rot, room):
    """[(lowest, highest)] for x, y and z that keep all of a light, turned as it is, inside the room."""
    lo, hi = SIZES.get(body, SIZES["par"])
    corners = [to_room([(lo, hi)[k >> a & 1][a] for a in range(3)], rot) for k in range(8)]
    out = []
    for a, top in enumerate((room["w"], room["h"], room["d"])):
        v = [c[a] for c in corners] + ([-SWING, SWING] if body == "head" else [])
        low, high = GAP - min(v), top - GAP - max(v)
        out.append((low, high) if low <= high else ((low + high) / 2,) * 2)
    return out


def place(i, n, room, light, prof):
    """Where light i of n really is, and how it is mounted: as the user has it or laid out, but never through a wall."""
    head = "pan" in prof.where or "tilt" in prof.where
    pos, rot = spread(i, n, room, head)
    pos, rot = light.get("pos") or pos, light.get("rot") or rot
    return [round(min(max(p, lo), hi), 3) for p, (lo, hi) in zip(pos, limits("head" if head else prof.body, rot, room))], rot


def heading(rot, pan=.5, tilt=.5, move=None, flip=()):
    """The way a light points in the room, as a unit vector."""
    if move is None:
        return to_room((0.0, 1.0, 0.0), rot)
    p, t = (pan - .5) * move["pan"] * (-1 if "pan" in flip else 1), (tilt - .5) * move["tilt"] * (-1 if "tilt" in flip else 1)
    return to_room(_y(_x((0.0, 1.0, 0.0), math.radians(t)), math.radians(p)), rot)


def over(rot, lean, top):
    """The way a light points in the room when it leans (towards the right, towards the audience), -1 to 1 each and 1 together
    at the most, where 1 is `top` degrees from straight out. For a light on a wall, up stands in for the side it cannot lean to."""
    out = to_room((0.0, 1.0, 0.0), rot)
    ways = [(1.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
    for k, w in enumerate(ways):
        if abs(sum(a * b for a, b in zip(out, w))) > .8:
            w = (0.0, 1.0, 0.0)
        part = sum(a * b for a, b in zip(out, w))
        w = [b - part * a for a, b in zip(out, w)]
        size = math.sqrt(sum(a * a for a in w))
        ways[k] = [a / size for a in w]
    far = math.hypot(*lean)
    if far < 1e-6:
        return out
    a = math.radians(min(far, 1.0) * top)
    return tuple(math.cos(a) * o + math.sin(a) * (lean[0] * x + lean[1] * z) / far for o, x, z in zip(out, *ways))


def aim(pos, rot, target, move, flip=(), near=(.5, .5)):
    """(pan, tilt) that points a moving head at a spot in the room: of the several ways there, the
    one closest to where it points now. A spot it cannot reach gets the nearest it can do."""
    d = [t - p for t, p in zip(target, pos)]
    size = math.sqrt(sum(x * x for x in d))
    if size < .05:
        return near
    x, y, z = to_light([v / size for v in d], rot)
    lean = math.degrees(math.acos(min(max(y, -1.0), 1.0)))
    turn = math.degrees(math.atan2(x, z)) if lean > .05 else (near[0] - .5) * move["pan"] * (-1 if "pan" in flip else 1)
    best = None
    for t, p in ((lean, turn), (-lean, turn + 180)):
        for k in (-720, -360, 0, 360):
            u = .5 + (p + k) / move["pan"] * (-1 if "pan" in flip else 1)
            v = .5 + t / move["tilt"] * (-1 if "tilt" in flip else 1)
            cu, cv = min(max(u, 0.0), 1.0), min(max(v, 0.0), 1.0)
            miss = abs(u - cu) * move["pan"] + abs(v - cv) * move["tilt"]
            far = abs(cu - near[0]) * move["pan"] + abs(cv - near[1]) * move["tilt"]
            if best is None or (miss * 1000 + far) < best[0]:
                best = (miss * 1000 + far, (cu, cv))
    return best[1]


# ---------------------------------------------------------------- which side is which, and which to stay away from
SIDES = {"front": (0, 0, 1), "back": (0, 0, -1), "left": (-1, 0, 0), "right": (1, 0, 0), "ceiling": (0, 1, 0), "floor": (0, -1, 0)}


def around(rot):
    """The four sides a light can lean towards, mounted as it is, as they are drawn: top, right, bottom, left."""
    v = [abs(x) for x in to_room((0.0, 1.0, 0.0), rot)]
    return (("ceiling", "front", "floor", "back"), ("back", "right", "front", "left"), ("ceiling", "right", "floor", "left"))[v.index(max(v))]


def _bearing(side, rot):
    """Which way round its own axis a side of the room is, in radians."""
    x, _, z = to_light(SIDES[side], rot)
    return math.atan2(x, z)


def _wrap(a):
    return (a + 180) % 360 - 180


def leaning(rot, pan, tilt, move, flip=()):
    """The side of the room a head leans towards, pointed like that."""
    out, over = heading(rot, pan, tilt, move, flip), heading(rot)
    return max(around(rot), key=lambda k: sum((a - b) * c for a, b, c in zip(out, over, SIDES[k])))


def learn(rot, move, flip, seen):
    """What the user saw settles how a head is turned: seen = the side it leaned to at the middle of its pan, and then the
    side a quarter turn further on. Gives (rot, flip)."""
    sides = around(rot)
    if len(seen) != 2 or any(s not in sides for s in seen):
        raise ValueError("say which of these it leaned to, twice: " + ", ".join(sides))
    if (sides.index(seen[0]) - sides.index(seen[1])) % 2 == 0:
        raise ValueError("the second time it goes a quarter turn round, so it cannot be the same side or the one across. Look again")
    if list(seen) == [leaning(rot, .5 + p / move["pan"], .5 + 20 / move["tilt"], move, flip) for p in (0, 90)]:
        return list(rot), sorted(flip)              # as it was already, and perhaps set more exactly than to a side
    base = [rot[0], rot[1], 0.0]
    a, b = (math.degrees(_bearing(s, base)) for s in seen)
    return [rot[0], rot[1], round(a % 360, 1)], [] if _wrap(b - a) > 0 else ["pan"]


class Fence:
    """Keeps a head from leaning towards some sides of the room. Its two motors move on their own, so it is not enough that
    where it starts and where it ends are both allowed. Here pan and tilt each keep to one range, and everything within both
    is allowed: whatever the way between two places, it stays clear."""

    def __init__(self, rot, move, flip, avoid, limit=()):
        sides, no = around(rot), set(avoid)
        self.move, self.sign = move, (-1 if "pan" in flip else 1, -1 if "tilt" in flip else 1)
        self.up = _bearing(sides[0], rot)
        self.over = self.up + math.copysign(math.pi / 2, math.sin(_bearing(sides[1], rot) - self.up))
        self.open = ((sides[0] not in no, sides[2] not in no), (sides[1] not in no, sides[3] not in no))     # (towards, away) for each axis
        top, turn = min([move["tilt"] / 2] + list(limit[:1])), min([move["pan"] / 2] + list(limit[1:]))
        ways = [(1, 0), (-1, 0), (0, 1), (0, -1)]
        free = [w for w, ok in zip(ways, self.open[0] + self.open[1]) if ok]
        half, signs, best = {3: 90, 2: 45, 1: 0}.get(len(free), 0), (1, -1), None
        if len(free) == 2 and free[0][0] == -free[1][0] and free[0][1] == -free[1][1]:      # only two sides left, across from each other
            free, half, self.both = free[:1], 0, True
        else:
            self.both = False
        if free:
            mid = math.degrees(self._round(sum(w[0] for w in free), sum(w[1] for w in free)))
            for s in signs:
                for k in range(-3, 4):
                    c = _wrap(mid - (0 if s > 0 else 180)) + 360 * k
                    lo, hi = max(c - half, -turn), min(c + half, turn)
                    if lo <= hi and (best is None or (round(lo - hi, 3), round(abs(c), 3)) < best[0]):
                        best = ((round(lo - hi, 3), round(abs(c), 3)), c, s, lo, hi)
        self.mid, self.lean, self.lo, self.hi = best[1:] if best else (0.0, 1, 0.0, 0.0)
        self.top = top if best else 0.0

    def _round(self, a, b):
        """The bearing of a towards the first side and b towards the second."""
        return math.atan2(a * math.sin(self.up) + b * math.sin(self.over), a * math.cos(self.up) + b * math.cos(self.over))

    def __call__(self, pan, tilt, mirror=False):
        """(pan, tilt) as near as is allowed. mirror: what would go to a side to avoid goes as far the other way, which keeps a movement moving."""
        p, t = (pan - .5) * self.move["pan"] * self.sign[0], (tilt - .5) * self.move["tilt"] * self.sign[1]
        way, t = math.radians(p + (180 if t < 0 else 0)), abs(t)
        part = []
        for v, (to, away) in zip((math.cos(way - self.up), math.cos(way - self.over)), self.open):
            if v > 0 and not to or v < 0 and not away:
                v = -v if mirror and (to or away) else 0.0
            part.append(v)
        size = min(math.hypot(*part), 1.0)
        t = min(t * size, self.top)
        way = math.degrees(self._round(*part)) if size > 1e-6 else self.mid + (0 if self.lean > 0 else 180)
        lean = self.lean
        if self.both and abs(_wrap(way - (0 if lean > 0 else 180) - self.mid)) > 90:
            lean = -lean
        p = min(max(self.mid + _wrap(way - (0 if lean > 0 else 180) - self.mid), self.lo), self.hi)
        return .5 + p * self.sign[0] / self.move["pan"], .5 + t * lean * self.sign[1] / self.move["tilt"]


class Motors:
    """Where a moving head has got to, on its way to where it was told to go: it takes time to get going, to turn round
    and to stop. In degrees and seconds, fitted to how a real 200 W head was filmed to move; others are much alike."""
    LIKE = {"pan": (290.0, 800.0), "tilt": (130.0, 360.0)}        # the most it does: degrees a second, and a second squared
    PULL = 7.0                                                    # how hard it is drawn to its place: less is softer and later

    def __init__(self):
        self.now = None

    def __call__(self, want, move, dt):
        """want: (pan, tilt), 0..1 each, as sent. Gives the same for where the head is."""
        if self.now is None or not 0 < dt < .5:
            self.now = [[want[0], 0.0], [want[1], 0.0]]
            return tuple(want)
        h = dt / 3                                                # in small steps, so that it stops where it should
        for axis, k, to in zip(self.now, ("pan", "tilt"), want):
            top, push = (v / move[k] for v in self.LIKE[k])
            for _ in range(3):
                left = to - axis[0]
                speed = math.copysign(min(top, math.sqrt(2 * push * abs(left)), self.PULL / 2 * abs(left)), left)
                axis[1] += min(max(self.PULL * 2 * (speed - axis[1]), -push), push) * h
                axis[0] += axis[1] * h
        return min(max(self.now[0][0], 0.0), 1.0), min(max(self.now[1][0], 0.0), 1.0)


class Light:
    """What a scene knows of one light it plays on.

    i      its place in the scene, from 0           name, zone   as set up
    x y z  where it is, in metres                   u v w        the same, 0..1 across the room
    head   whether it can be aimed                  can          what else it has: "zoom", "gobo", ...
    room   the room, {"w", "d", "h"} in metres      rot          how it is mounted: [turn, lean, spin]
    to(x, z)  how to send it that far across and towards the audience, -1 to 1 each: look(RED, **light.to(.8, -.5))
    lands  the height its beams should land at: the floor for a light up high, the ceiling for one standing low
    pan tilt  where the user has aimed it, 0..1     spots        the saved positions it is in, by name: {"Drums": {"pan", "tilt", ...}}

    and of its type:
    type   its fixture definition's id              body         "par", "head", "bar", "strobe", "panel" or "laser"
    emits  its colours: "red", "uv", "wheel", ...   beam         [narrowest, widest] in degrees
    reach  how far it turns: {"pan", "tilt"}        slots        the names on its wheels: {"gobo": ["Open", "Dots"], ...}
    channels  its channels that have no job, by name, for look(ch={...})
    """
    __slots__ = ("i", "id", "name", "zone", "x", "y", "z", "u", "v", "w", "head", "can", "room", "rot", "pan", "tilt", "spots", "kind")
    KIND = {"type": "", "body": "par", "emits": ["red", "green", "blue"], "beam": [25.0, 25.0], "reach": {"pan": 540, "tilt": 270}, "slots": {}, "channels": []}

    def __init__(self, i=0, id="", name="", zone="", pos=(4.0, 2.7, .7), room=ROOM, head=False, can=(), rot=(0.0, 180.0, 0.0), aim=(.5, .5), spots=None, kind=None):
        self.rot, (self.pan, self.tilt), self.spots, self.kind = list(rot), aim, spots or {}, kind or self.KIND
        self.i, self.id, self.name, self.zone, self.head, self.can = i, id, name, zone, head, tuple(can)
        self.x, self.y, self.z = pos
        self.room = room            # {"w", "d", "h"}
        self.u, self.v, self.w = (min(max(p / room[k], 0.0), 1.0) for p, k in zip(pos, ("w", "h", "d")))

    def to(self, x, z):
        """A light standing low leans that way, as far as its owner lets it at 1; one up high points at that part of the floor."""
        if self.lands:
            return {"lean": (x, z)}
        return {"at": (self.room["w"] * (.5 + .5 * min(max(x, -1.0), 1.0)), 0.0, self.room["d"] * (.5 + .5 * min(max(z, -1.0), 1.0)))}

    def pack(self):
        return [self.id, self.name, self.zone, [self.x, self.y, self.z], self.room, self.head, list(self.can), self.rot, [self.pan, self.tilt], self.spots, self.kind["type"]]


Light.lands = property(lambda self: 0.0 if self.y > self.room["h"] / 2 else self.room["h"])
for _name in Light.KIND:
    setattr(Light, _name, property(lambda self, k=_name: self.kind[k]))


def pack(lights):
    """Lights as plain data, for the process that runs the user's scenes; what they share is said once."""
    return {"rows": [x.pack() for x in lights or ()], "kinds": {x.kind["type"]: x.kind for x in lights or ()}}


def unpack(d):
    return [Light(i, *r[:-1], kind=d["kinds"][r[-1]]) for i, r in enumerate(d["rows"])] or None


def lineup(n, room=ROOM):
    """n lights for a scene to play on when there is no rig to go by: pars, and moving heads that have everything."""
    head = dict(Light.KIND, type="head", body="head", beam=[8.0, 30.0], slots={"gobo": ["Open", "Dots"], "prism": ["Open", "3-facet"]})
    return [Light(i, "l%d" % (i + 1), pos=spread(i, n, room)[0], room=room, rot=spread(i, n, room, i % 2 == 1)[1], head=i % 2 == 1,
                  can=("zoom", "focus", "gobo", "prism") if i % 2 else (), kind=head if i % 2 else None) for i in range(n)]
