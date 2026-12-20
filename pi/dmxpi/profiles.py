"""Fixture definitions: what each DMX channel of a light or fog machine does.

A definition is plain data, so new fixtures can be added without new software:

    {"id": "generic/rgbw", "name": "RGBW par", "maker": "Generic", "kind": "light",
     "channels": ["red", "green", "blue", "white"]}

`channels` lists the fixture's channels in order. Each entry is a role, or a number
(0..255) for a channel that should simply be held at that value.

  light roles: red green blue white amber lime uv dimmer strobe pan tilt
  fog roles:   fog (how hard the machine is told to pump)

A light with a "strobe" channel also says how that channel works:
    "strobe": {"off": 0, "slow": 16, "fast": 255}

The controller thinks in six colours (red, green, blue, lime, amber, UV), a brightness and
a strobe rate. A definition that lacks some of those gets the closest equivalent: missing
colours are mixed from the ones it has, a missing dimmer is done by scaling the colours,
and a missing strobe channel is done by blinking.
"""
import re

FORMAT = 1
EMITTERS = ("red", "green", "blue", "white", "amber", "lime", "uv")
LIGHT_ROLES = EMITTERS + ("dimmer", "strobe", "pan", "tilt", "power")   # power: a switch, on while the light shows anything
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
    {"id": "generic/dimmer", "name": "Single dimmer (1 ch)", "maker": "Generic", "kind": "light",
     "channels": ["dimmer"]},
    {"id": DEFAULT_FOG, "name": "Fog machine (1 ch)", "maker": "Generic", "kind": "fog",
     "channels": ["fog"]},
]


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
        seen = {}
        for i, c in enumerate(chans):
            if isinstance(c, str):
                if c not in roles or c in seen:
                    raise ValueError("channel %d: %r is unknown or used twice" % (i + 1, c))
                seen[c] = i
            elif isinstance(c, bool) or not isinstance(c, int) or not 0 <= c <= 255:
                raise ValueError("channel %d: a role or a value 0..255" % (i + 1))
        if kind == "light" and not seen:
            raise ValueError("a light needs a colour or a dimmer channel")
        if kind == "fog" and "fog" not in seen:
            raise ValueError("a fog machine needs a fog channel")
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
        self.where = seen
        self.base = bytes(c if isinstance(c, int) else 0 for c in chans)
        self.coloured = any(e in seen for e in EMITTERS)
        self.held = [i for i, c in enumerate(chans) if not isinstance(c, str)]   # channels with no role: a light may set them itself
        self.data = {"id": pid, "name": self.name, "maker": self.maker, "kind": kind, "channels": list(chans)}
        if self.strobe:
            self.data["strobe"] = dict(zip(("off", "slow", "fast"), self.strobe))

    def summary(self):
        return {"id": self.id, "name": self.name, "maker": self.maker, "kind": self.kind, "channels": self.n,
                "held": self.held, "aim": "pan" in self.where or "tilt" in self.where}

    def light(self, col, rate, dim, now, pan=.5, tilt=.5, uv_ok=True):
        """Channel values for a six-colour mix, a strobe rate (None = steady) and a brightness.
        With uv_ok False the UV emitters stay dark, and UV is shown as the violet a light without
        any would use."""
        r, g, b, lime, amber, uv = (min(max(c, 0.0), 1.0) for c in col)
        has = self.where if uv_ok or "uv" not in self.where else {k: v for k, v in self.where.items() if k != "uv"}
        peak = max(r, g, b)        # a colour mixed from others should come out as bright as it was asked for
        if "lime" not in has:
            r, g, peak = r + .55 * lime, g + lime, max(peak, lime)
        if "amber" not in has:
            r, g, peak = r + .9 * amber, g + .5 * amber, max(peak, amber)
        if "uv" not in has:
            r, b, peak = r + .3 * uv, b + .8 * uv, max(peak, uv)
        top = max(r, g, b)
        if top > 0:
            r, g, b = r * peak / top, g * peak / top, b * peak / top
        white = 0.0
        if "white" in has:
            white = min(r, g, b)
            r, g, b = r - white, g - white, b - white
        powered = dim * max(r, g, b, white, lime, amber, uv) > .05      # decided before any blinking: a relay should not chatter
        if rate is not None and not self.strobe and (now * (3 + 9 * rate)) % 1 >= .5:
            dim = 0.0                                 # no strobe channel: blink instead
        if not self.coloured:
            dim *= max(r, g, b, lime, amber, uv)      # one dimmer: follow the brightness of the look
        scale = 1.0 if "dimmer" in has else dim
        out = bytearray(self.base)
        for role, v in (("red", r), ("green", g), ("blue", b), ("white", white), ("amber", amber), ("lime", lime), ("uv", uv)):
            if role in has:
                out[has[role]] = round(v * scale * 255)
        if "dimmer" in has:
            out[has["dimmer"]] = round(dim * 255)
        if "power" in has:
            out[has["power"]] = 255 if powered else 0
        if "pan" in has:
            out[has["pan"]] = round(min(max(pan, 0.0), 1.0) * 255)
        if "tilt" in has:
            out[has["tilt"]] = round(min(max(tilt, 0.0), 1.0) * 255)
        if self.strobe:
            off, slow, fast = self.strobe
            out[has["strobe"]] = off if rate is None else round(slow + (fast - slow) * min(max(rate, 0.0), 1.0))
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


def catalogue(library):
    out = [p.summary() for p in BUILTIN_BY_ID.values()]
    for pid in sorted(library or {}):
        if pid not in BUILTIN_BY_ID:
            p = lookup(pid, library)
            if p:
                out.append(dict(p.summary(), custom=True))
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
