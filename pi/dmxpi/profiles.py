"""Fixture definitions: what each DMX channel of a light or fog machine does.

A definition is plain data, so new fixtures can be added without new software:

    {"id": "generic/rgbw", "name": "RGBW par", "maker": "Generic", "kind": "light",
     "channels": ["red", "green", "blue", "white"]}

`channels` lists the fixture's channels in order. Each entry is a role, or a number
(0..255) for a channel that should simply be held at that value.

  colour      red green blue white amber lime uv, or cyan magenta yellow, or wheel (a colour wheel)
  brightness  dimmer dimmer_fine strobe power
  movement    pan pan_fine tilt tilt_fine move_speed
  beam        zoom zoom_fine focus focus_fine iris frost cto gobo gobo_rot gobo2 gobo2_rot prism prism_rot
  LED ring    ring_red ring_green ring_blue: small lights round the lens of a head, with a colour of their own.
              They show the colour the scene asks for, also on a head whose own colours come from a wheel
  fog roles   fog (how hard the machine is told to pump)

A bar with several cells repeats a role with a number: "red", "green", "blue", "red#2",
"green#2", "blue#2"; every cell then shows the light's one colour. (For a colour per cell,
add one light per cell instead.)

A light with a "strobe" channel also says how that channel works:
    "strobe": {"off": 0, "slow": 16, "fast": 255}

Optional, all of it only needed by fixtures that have such things:

  "slots"  named ranges of a channel, by role or by channel number (from 0):
           {"wheel": [{"from": 0, "to": 31, "name": "Open", "color": "#ffffff"}, ...],
            "gobo":  [{"from": 0, "to": 31, "name": "Open"}, {"from": 32, "to": 63, "name": "Dots"}],
            "9":     [{"from": 200, "to": 209, "name": "Reset"}]}
           A wheel needs them, with a colour each. A position between two colours, half and half,
           has the other one as "second": it can be picked by hand, but never stands in for a colour. The first slot of a wheel, gobo or prism
           is what it rests on, so list the open position first.
  "labels" names for channels that are held: {"9": "Function"}
  "rest"   where a beam or speed channel sits when nothing sets it: {"focus": 128}
  "sharp"  where focus is sharp at each zoom, per pattern wheel, as channel values: {"gobo": [[0, 23], [255, 189]]}.
           With it, focus follows zoom and pattern by itself
  "flip"   roles whose channel runs the other way: ["zoom"] when 0 is wide and 255 narrow
  "move"   how far it turns, in degrees: {"pan": 540, "tilt": 270}
  "beam"   the beam's angle in degrees: 13, or [narrowest, widest] with a zoom
  "body"   what it looks like in the room: par, head, bar, strobe, panel, laser or fog

The controller thinks in six colours (red, green, blue, lime, amber, UV), a brightness and
a strobe rate. A definition that lacks some of those gets the closest equivalent: missing
colours are mixed from the ones it has or matched to the nearest slot of its wheel, a
missing dimmer is done by scaling the colours, and a missing strobe channel by blinking.
"""
import colorsys
import math
import re

FORMAT = 2                  # 2 added movement, wheels and beam channels; a format-1 definition is still a good one
EMITTERS = ("red", "green", "blue", "white", "amber", "lime", "uv")
OLD_ROLES = EMITTERS + ("dimmer", "strobe", "pan", "tilt", "power")   # all there was in format 1. power: a switch, on while the light shows anything
CMY = ("cyan", "magenta", "yellow")
FINE = {"pan_fine": "pan", "tilt_fine": "tilt", "dimmer_fine": "dimmer", "zoom_fine": "zoom", "focus_fine": "focus"}
SLOTTED = ("wheel", "gobo", "gobo2", "prism")            # channels that pick one of several things
SMOOTH = ("zoom", "focus", "iris", "frost", "cto", "gobo_rot", "gobo2_rot", "prism_rot", "move_speed")   # beam channels that slide
RING = ("ring_red", "ring_green", "ring_blue")
BEAM = SMOOTH + SLOTTED + ("ring",)                                  # everything a light's "beam" settings, or a scene, may set
REST = {"focus": 128, "iris": 255, "zoom": 128}          # where they sit unless a definition says otherwise (0 for the others)
LIGHT_ROLES = OLD_ROLES + CMY + SMOOTH + SLOTTED + RING + tuple(FINE)
BODIES = ("par", "head", "bar", "strobe", "panel", "laser", "fog")
MOVE = {"pan": 540, "tilt": 270}
MAX_SLOTS = 40
SETTLED = .3                # seconds a colour must hold still for a wheel to go to the nearest slot, however small the gain
FOG_ROLES = ("fog",)
MAX_CHANNELS = 64
DEFAULT_LIGHT = "eliminator/mega-hex-l-par/17ch"
DEFAULT_FOG = "generic/fog-1ch"

BUILTIN = [
    {"id": DEFAULT_LIGHT, "name": "Mega Hex L Par (17 ch)", "maker": "Eliminator", "kind": "light",
     "channels": ["red", "green", "blue", "lime", "amber", "uv", 0, 0, 0, "strobe", "dimmer", 0, 0, 0, 0, 0, 0],
     "strobe": {"off": 40, "slow": 64, "fast": 95}},
    {"id": "generic/switch-1ch", "name": "On/off device (1 ch)", "maker": "Generic", "kind": "light", "channels": ["power"]},
    {"id": "generic/rgb", "name": "RGB (3 ch)", "maker": "Generic", "kind": "light",
     "channels": ["red", "green", "blue"]},
    {"id": "generic/dimmer-rgb", "name": "Dimmer + RGB (4 ch)", "maker": "Generic", "kind": "light",
     "channels": ["dimmer", "red", "green", "blue"]},
    {"id": "generic/rgbw", "name": "RGBW (4 ch)", "maker": "Generic", "kind": "light",
     "channels": ["red", "green", "blue", "white"]},
    {"id": "generic/rgba", "name": "RGBA (4 ch)", "maker": "Generic", "kind": "light",
     "channels": ["red", "green", "blue", "amber"]},
    {"id": "generic/rgbwa-uv", "name": "RGBWA+UV (6 ch)", "maker": "Generic", "kind": "light",
     "channels": ["red", "green", "blue", "white", "amber", "uv"]},
    {"id": "generic/head-spot", "name": "Moving head, colour wheel + gobos (12 ch)", "maker": "Generic", "kind": "light",
     "channels": ["pan", "pan_fine", "tilt", "tilt_fine", "move_speed", "wheel", "strobe", "dimmer", "gobo", 0, 0, 0],
     "strobe": {"off": 0, "slow": 16, "fast": 131}, "body": "head", "move": {"pan": 540, "tilt": 270}, "beam": 13,
     "slots": {"wheel": [{"from": 32 * i, "to": 32 * i + 31, "name": n, "color": c} for i, (n, c) in enumerate([
         ("Open", "#ffffff"), ("Red", "#ff0000"), ("Green", "#00ff00"), ("Blue", "#0000ff"), ("Yellow", "#ffee00"),
         ("Magenta", "#ff00ff"), ("Amber", "#ff8800"), ("Cyan", "#00ffff")])],
         "gobo": [{"from": 32 * i, "to": 32 * i + 31, "name": "Gobo %d" % i if i else "Open"} for i in range(8)]}},
    {"id": "generic/head-wash", "name": "Moving head, RGBW wash (9 ch)", "maker": "Generic", "kind": "light",
     "channels": ["pan", "tilt", "dimmer", "strobe", "red", "green", "blue", "white", "move_speed"],
     "strobe": {"off": 0, "slow": 10, "fast": 250}, "body": "head", "move": {"pan": 540, "tilt": 270}, "beam": 25},
    {"id": "generic/dimmer", "name": "Single dimmer (1 ch)", "maker": "Generic", "kind": "light",
     "channels": ["dimmer"]},
    {"id": DEFAULT_FOG, "name": "Fog machine (1 ch)", "maker": "Generic", "kind": "fog",
     "channels": ["fog"]},
]


def _hex(v):
    return tuple(int(v[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _hue_sat(rgb):
    return colorsys.rgb_to_hsv(*rgb)[:2]


def _apart(a, b):
    """How different two on-screen colours look, brightness aside. 0 is the same."""
    (ha, sa), (hb, sb) = _hue_sat(a), _hue_sat(b)
    xa, ya, xb, yb = sa * math.cos(6.2832 * ha), sa * math.sin(6.2832 * ha), sb * math.cos(6.2832 * hb), sb * math.sin(6.2832 * hb)
    pale = max(sa - sb, 0.0)                    # white is a poor stand-in for a colour: a neighbour in hue is better
    return (xa - xb) ** 2 + (ya - yb) ** 2 + .5 * pale * pale


class Profile:
    """A checked definition, ready to turn a look into channel values."""

    def __init__(self, d):
        if not isinstance(d, dict):
            raise ValueError("a fixture definition is an object")
        pid, name, maker, kind, chans = (d.get(k) for k in ("id", "name", "maker", "kind", "channels"))
        if not isinstance(pid, str) or not re.match(r"^[a-z0-9][a-z0-9._/-]{0,79}$", pid):
            raise ValueError("bad fixture id")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60:
            raise ValueError("a fixture needs a name")
        if kind not in ("light", "fog"):
            raise ValueError("kind is light or fog")
        if not isinstance(chans, list) or not 1 <= len(chans) <= MAX_CHANNELS:
            raise ValueError("a fixture has 1 to %d channels" % MAX_CHANNELS)
        roles = LIGHT_ROLES if kind == "light" else FOG_ROLES
        seen, more = {}, []
        for i, c in enumerate(chans):
            if isinstance(c, str):
                base, _, cell = c.partition("#")
                if base not in roles or c in seen or cell and (not cell.isdigit() or not 2 <= int(cell) <= 64):
                    raise ValueError("channel %d: %r is unknown or used twice" % (i + 1, c))
                seen[c] = i
                if cell:
                    more.append((i, base))
            elif isinstance(c, bool) or not isinstance(c, int) or not 0 <= c <= 255:
                raise ValueError("channel %d: a role or a value 0..255" % (i + 1))
        self.where = {k: i for k, i in seen.items() if "#" not in k}
        if kind == "light" and not set(self.where) & set(OLD_ROLES + CMY + ("wheel",)):
            raise ValueError("a light needs a colour or a dimmer channel")
        if kind == "fog" and "fog" not in seen:
            raise ValueError("a fog machine needs a fog channel")
        for i, base in more:
            if base not in self.where:
                raise ValueError("channel %d: %s#2 needs a plain %s channel as well" % (i + 1, base, base))
        for f, whole in FINE.items():
            if f in self.where and whole not in self.where:
                raise ValueError("a %s channel needs a %s channel" % (f, whole))
        if any(c in self.where for c in CMY) and not all(c in self.where for c in CMY):
            raise ValueError("cyan, magenta and yellow come together")
        if any(c in self.where for c in RING) and not all(c in self.where for c in RING):
            raise ValueError("the red, green and blue of an LED ring come together")
        self.ring = RING[0] in self.where
        self.can = [r for r in BEAM if r in self.where or r == "ring" and self.ring]     # what of BEAM it has
        self.strobe = None
        if "strobe" in seen:
            st = d.get("strobe")
            if not isinstance(st, dict) or any(isinstance(st.get(k), bool) or not isinstance(st.get(k), int)
                                               or not 0 <= st[k] <= 255 for k in ("off", "slow", "fast")):
                raise ValueError("strobe needs off, slow and fast values 0..255")
            self.strobe = (st["off"], st["slow"], st["fast"])
        self.id, self.name, self.kind = pid, name.strip(), kind
        self.maker = maker.strip()[:40] if isinstance(maker, str) else ""
        self.n = len(chans)
        self.more = more
        self.base = bytes(c if isinstance(c, int) else 0 for c in chans)
        self.held = [i for i, c in enumerate(chans) if not isinstance(c, str)]   # channels with no role: a light may set them itself
        self.data = {"id": pid, "name": self.name, "maker": self.maker, "kind": kind, "channels": list(chans)}
        if self.strobe:
            self.data["strobe"] = dict(zip(("off", "slow", "fast"), self.strobe))
        self._extras(d)
        self.wheel, self.whole = [], []             # what each slot looks like, and which are one colour all over
        for k, s in enumerate(self.slots.get("wheel", []) if "wheel" in self.where else []):
            one = _hex(s["color"])
            if "second" in s:
                both = [a + b for a, b in zip(one, _hex(s["second"]))]
                one = tuple(v / max(max(both), 1e-6) for v in both)
            else:
                self.whole.append(k)
            self.wheel.append(one)
        if self.wheel and not self.whole:
            raise ValueError("a colour wheel needs at least one position that is a single colour")
        self.mixes = any(e in self.where for e in EMITTERS) or "cyan" in self.where     # makes its own colours
        self.coloured = self.mixes or bool(self.wheel)

    def _extras(self, d):
        """The optional parts: slots, labels, rest, flip, move, beam, body."""
        def table(key):
            v = d.get(key)
            if v is not None and not isinstance(v, dict):
                raise ValueError("%s is an object" % key)
            return v or {}

        def text(v, most, what):
            if not isinstance(v, str) or not 1 <= len(v.strip()) <= most or not v.isprintable():
                raise ValueError("%s is 1 to %d characters" % (what, most))
            return v.strip()

        def held(key):
            return isinstance(key, str) and key.isdigit() and int(key) in self.held
        self.slots = {}
        for key, rows in table("slots").items():
            if not (key in self.where or held(key)) or key in FINE:
                raise ValueError("slots: this fixture has no %r channel" % key)
            if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SLOTS:
                raise ValueError("slots for %s: 1 to %d of them" % (key, MAX_SLOTS))
            out = []
            for r in rows:
                if not isinstance(r, dict) or any(isinstance(r.get(k), bool) or not isinstance(r.get(k), int) for k in ("from", "to")) or not 0 <= r["from"] <= r["to"] <= 255:
                    raise ValueError("slots for %s: each has from and to, 0..255" % key)
                s = {"from": r["from"], "to": r["to"], "name": text(r.get("name"), 40, "a slot's name")}
                if key == "wheel" or r.get("color"):
                    if not isinstance(r.get("color"), str) or not re.match(r"^#[0-9a-fA-F]{6}$", r["color"]):
                        raise ValueError("slots for %s: %s needs a colour like #ff0000" % (key, s["name"]))
                    s["color"] = r["color"].lower()
                if key == "wheel" and r.get("second"):
                    if not isinstance(r["second"], str) or not re.match(r"^#[0-9a-fA-F]{6}$", r["second"]):
                        raise ValueError("slots for wheel: %s needs its second colour like #ff0000" % s["name"])
                    s["second"] = r["second"].lower()
                out.append(s)
            self.slots[key] = out
        if "wheel" in self.where and not self.slots.get("wheel"):
            raise ValueError("a colour wheel needs its slots, each with a colour")
        labels = {}
        for key, v in table("labels").items():
            if not held(key):
                raise ValueError("labels: channel %r is not a held one" % key)
            labels[key] = text(v, 30, "a label")
        self.rest = {k: v for k, v in REST.items() if k in self.where}
        for key, v in table("rest").items():
            if key not in SMOOTH or key not in self.where or isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255:
                raise ValueError("rest: %r is not a beam channel of this fixture, or not 0..255" % key)
            self.rest[key] = v
        flip = d.get("flip") or []
        if not isinstance(flip, list) or any(f not in SMOOTH + ("pan", "tilt", "dimmer") or f not in self.where for f in flip):
            raise ValueError("flip lists channels that run the other way")
        self.flip = sorted(set(flip))
        self.sharp, sharp = {}, table("sharp")
        for key, rows in sharp.items():
            if key not in ("gobo", "gobo2") or not {key, "zoom", "focus"} <= set(self.where) or not isinstance(rows, list) or not 1 <= len(rows) <= 12 \
                    or any(not isinstance(p, list) or len(p) != 2 or any(isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 255 for v in p) for p in rows):
                raise ValueError("sharp is {gobo or gobo2: [[zoom, focus], ...]}, 0..255 each, for a fixture that has them")
            self.sharp[key] = sorted([round(1 - v / 255 if role in self.flip else v / 255, 4) for role, v in zip(("zoom", "focus"), p)] for p in rows)
        move = table("move")
        for k, v in move.items():
            if k not in MOVE or isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= v <= 720:
                raise ValueError("move is {pan: degrees, tilt: degrees}")
        self.move = dict(MOVE, **move)
        beam = d.get("beam")
        if beam is not None:
            rng = beam if isinstance(beam, list) else [beam, beam]
            if len(rng) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not .5 <= v <= 180 for v in rng) or rng[0] > rng[1]:
                raise ValueError("beam is an angle, or [narrowest, widest]")
        aim = "pan" in self.where or "tilt" in self.where
        self.beam = [float(v) for v in rng] if beam is not None else [12.0, 12.0] if aim else [25.0, 25.0]
        body = d.get("body")
        if body is not None and body not in BODIES:
            raise ValueError("body is one of " + ", ".join(BODIES))
        self.body = body or ("fog" if self.kind == "fog" else "head" if aim else "bar" if len({b for _, b in self.more}) >= 3 else "par")
        given = {"slots": self.slots, "labels": labels, "rest": {k: v for k, v in table("rest").items()}, "flip": self.flip, "sharp": sharp, "move": move, "beam": beam, "body": body}
        self.data.update({k: v for k, v in given.items() if v})
        self.labels = labels

    @property
    def format(self):
        """The oldest format this definition can be written in."""
        plain = all(not isinstance(c, str) or c in OLD_ROLES + FOG_ROLES for c in self.data["channels"])
        return 1 if plain and not set(self.data) & {"slots", "labels", "rest", "flip", "sharp", "move", "beam", "body"} else 2

    def summary(self, full=False):
        """What a client needs to list it; full adds what it needs to operate and draw one."""
        out = {"id": self.id, "name": self.name, "maker": self.maker, "kind": self.kind, "channels": self.n,
               "held": self.held, "aim": "pan" in self.where or "tilt" in self.where, "body": self.body}
        if full:
            out.update(beam=self.beam, move=self.move, can=self.can, mixes=self.mixes)
            if self.sharp:
                out["sharp"] = self.sharp
            for k, v in (("slots", self.slots), ("labels", self.labels)):
                if v:
                    out[k] = v
        return out

    @property
    def kit(self):
        """What a scene is told of this type of light: see stage.Light."""
        if not hasattr(self, "_kit"):
            names = {k: [s["name"] for s in v] for k, v in self.slots.items() if k in SLOTTED}
            self._kit = {"type": self.id, "body": self.body, "emits": [r for r in EMITTERS + CMY + ("wheel",) if r in self.where], "beam": self.beam,
                         "reach": self.move, "slots": names, "channels": [self.labels.get(str(i), str(i + 1)) for i in self.held if str(i) in self.labels or str(i) in self.slots]}
        return self._kit

    def slot(self, role, v):
        """A slot by number or by name; a name this light does not have is its first, the open one."""
        if not isinstance(v, str):
            return v
        names = [s["name"].lower() for s in self.slots.get(role, ())]
        return names.index(v.strip().lower()) if v.strip().lower() in names else 0

    def by_hand(self, ch):
        """{a held channel's name, or its number as the manual counts: 0..255 or the name of a range} as {index: value}."""
        out = {}
        for key, v in ch.items():
            i = next((int(k) for k, name in self.labels.items() if name.lower() == str(key).strip().lower()), int(key) - 1 if str(key).isdigit() else -1)
            if i in self.held:
                if isinstance(v, str):
                    v = next(((s["from"] + s["to"]) // 2 for s in self.slots.get(str(i), ()) if s["name"].lower() == v.strip().lower()), None)
                if v is not None:
                    out[i] = min(max(int(v), 0), 255)
        return out

    def _slide(self, out, role, v):
        """Write a 0..1 value to a channel, and to its fine half if it has one."""
        v = min(max(v, 0.0), 1.0)
        if role in self.flip:
            v = 1 - v
        fine = self.where.get(role + "_fine")
        if fine is None:
            out[self.where[role]] = round(v * 255)
        else:
            whole = round(v * 65535)
            out[self.where[role]], out[fine] = whole >> 8, whole & 255

    def _pick(self, rgb, lit, mem, now=0.0):
        """The slot of the colour wheel nearest a colour. A wheel is a slow thing that shows every
        colour in between as it turns, so it stays where it is until another slot is clearly
        better, and does not move for a light that is dark. Once the colour asked for has stopped
        changing it goes to the nearest there is, so a colour looks the same whatever came before."""
        at = mem.get("wheel")
        if at is not None and at < len(self.wheel) and not lit:
            return at
        was, since = mem.get("asked", (None, now))
        if was is None or _apart(rgb, was) > .0005:
            mem["asked"] = was, since = rgb, now
        far = {k: _apart(rgb, self.wheel[k]) for k in self.whole}
        best = min(far, key=far.__getitem__)
        if at not in far or far[at] > far[best] + (.12 if now - since < SETTLED else 0):
            mem["wheel"] = at = best
        return at

    def light(self, col, rate, dim, now, pan=.5, tilt=.5, uv_ok=True, beam=None, mem=None):
        """Channel values for a six-colour mix, a strobe rate (None = steady) and a brightness.
        With uv_ok False the UV emitters stay dark, and UV is shown as the violet a light without
        any would use. `beam` sets zoom, gobo and so on (see BEAM; slots by number, the rest 0..1;
        "ring" is how brightly an LED ring follows the look, or a colour of six numbers for it alone).
        `mem` is a dict kept per light: where its wheel is, and in "shown" what colour that makes;
        in "ring" what its LED ring shows."""
        mem = {} if mem is None else mem
        r, g, b, lime, amber, uv = (min(max(c, 0.0), 1.0) for c in col)
        has = self.where if uv_ok or "uv" not in self.where else {k: v for k, v in self.where.items() if k != "uv"}
        peak = max(r, g, b)        # a colour mixed from others should come out as bright as it was asked for
        more = 1 - max(min(r, g, b), 0.0)      # what is white already is not tinted by the emitters that help it along
        if "lime" not in has:
            lime = lime * more
            r, g, peak = r + .55 * lime, g + lime, max(peak, lime)
        if "amber" not in has:
            amber = amber * more
            r, g, peak = r + .9 * amber, g + .5 * amber, max(peak, amber)
        if "uv" not in has:
            uv = uv * more
            r, b, peak = r + .3 * uv, b + .8 * uv, max(peak, uv)
        top = max(r, g, b)
        if top > 0:
            r, g, b = r * peak / top, g * peak / top, b * peak / top
        white = 0.0
        rgb = (r, g, b)
        if "white" in has:
            white = min(r, g, b)
            r, g, b = r - white, g - white, b - white
        powered = dim * max(r, g, b, white, lime, amber, uv) > .05      # decided before any blinking: a relay should not chatter
        if rate is not None and not self.strobe and (now * (3 + 9 * rate)) % 1 >= .5:
            dim = 0.0                                 # no strobe channel: blink instead
        out = bytearray(self.base)
        beam = beam or {}
        if self.ring:
            own, k = beam.get("ring"), dim
            ring = rgb
            if isinstance(own, (list, tuple)):                # a colour of its own, still under the light's brightness
                a, b2, c2, li, am, u = own
                li, am, u = (x * (1 - min(a, b2, c2)) for x in (li, am, u))
                ring = [min(x, 1.0) for x in (a + .55 * li + .9 * am + .3 * u, b2 + li + .5 * am, c2 + .8 * u)]
            elif own is not None:
                k *= min(max(own, 0.0), 1.0)
            mem["ring"] = [min(max(v * k, 0.0), 1.0) for v in ring]
            for role, v in zip(RING, mem["ring"]):
                out[has[role]] = round(255 * v)
        if self.wheel:
            slot = 0
            if beam.get("wheel") is not None:
                slot = min(max(int(beam["wheel"]), 0), len(self.wheel) - 1)
                mem["wheel"] = slot
            elif not self.mixes:
                slot = self._pick(rgb, dim * peak > .02, mem, now)
            s = self.slots["wheel"][slot]
            out[has["wheel"]] = (s["from"] + s["to"]) // 2
            if not self.mixes:
                mem["shown"] = self.wheel[slot]
        if not any(e in has for e in EMITTERS):
            dim *= max(r, g, b, white, lime, amber, uv)     # one lamp: follow the brightness of the look
        if "cyan" in has:                             # filters in front of a white lamp take away what is not wanted
            m = max(rgb)
            for role, v in zip(CMY, rgb):
                out[has[role]] = round(255 * (1 - v / m)) if m > 0 else 0
        scale = 1.0 if "dimmer" in has else dim
        for role, v in (("red", r), ("green", g), ("blue", b), ("white", white), ("amber", amber), ("lime", lime), ("uv", uv)):
            if role in has:
                out[has[role]] = round(v * scale * 255)
        if "dimmer" in has:
            self._slide(out, "dimmer", dim)
        if "power" in has:
            out[has["power"]] = 255 if powered else 0
        if "pan" in has:
            self._slide(out, "pan", pan)
        if "tilt" in has:
            self._slide(out, "tilt", tilt)
        for role in SMOOTH:
            if role in has:
                if beam.get(role) is not None:
                    self._slide(out, role, beam[role])
                else:
                    out[has[role]] = self.rest.get(role, 0)
        for role in ("gobo", "gobo2", "prism"):
            if role in has:
                slots = self.slots.get(role)
                k = int(beam.get(role) or 0)
                out[has[role]] = (lambda s: (s["from"] + s["to"]) // 2)(slots[min(max(k, 0), len(slots) - 1)]) if slots else min(max(k, 0), 255)
        if self.strobe:
            off, slow, fast = self.strobe
            out[has["strobe"]] = off if rate is None else round(slow + (fast - slow) * min(max(rate, 0.0), 1.0))
        for i, role in self.more:                     # the other cells of a bar
            if role in has:
                out[i] = out[has[role]]
        return bytes(out)

    def fog(self, level):
        out = bytearray(self.base)
        out[self.where["fog"]] = round(min(max(level, 0.0), 1.0) * 255)
        return bytes(out)


BUILTIN_BY_ID = {p["id"]: Profile(p) for p in BUILTIN}


def lookup(pid, library):
    """The definition for an id: built in, or one stored on this controller."""
    if pid in BUILTIN_BY_ID:
        return BUILTIN_BY_ID[pid]
    try:
        return Profile(library[pid])
    except (KeyError, TypeError, ValueError):
        return None


def catalogue(library, used=()):
    """Every type this controller knows; those in `used` with what it takes to operate and draw them."""
    out = [p.summary(p.id in used) for p in BUILTIN_BY_ID.values()]
    for pid in sorted(library or {}):
        if pid not in BUILTIN_BY_ID:
            p = lookup(pid, library)
            if p:
                out.append(dict(p.summary(pid in used), custom=True))
    return out


def rig(cfg):
    """([(address, Profile)] lights, [(address, Profile)] fog) for a settings dict. Unknown ids fall back."""
    lib = cfg.get("library") or {}
    ids = cfg.get("profiles") or []
    lights = []
    for i, addr in enumerate(cfg["fixtures"]):
        p = lookup(ids[i], lib) if i < len(ids) else None
        lights.append((addr, p if p and p.kind == "light" else BUILTIN_BY_ID[DEFAULT_LIGHT]))
    fog = []
    for f in cfg.get("fog") or []:
        p = lookup(f.get("profile"), lib)
        fog.append((f["addr"], p if p and p.kind == "fog" else BUILTIN_BY_ID[DEFAULT_FOG]))
    return lights, fog
