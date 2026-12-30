"""Turns a fixture from the Open Fixture Library (https://open-fixture-library.org, its "OFL JSON")
into a definition for profiles.py, one of the fixture's modes at a time.

It takes whatever it can use. A channel it has no role for is held at the value the fixture's own
data gives as its default, with its name and ranges kept, so the user can try it out and set it.
(tools/import_ofl.py, which fills the library in bulk with nobody looking, is stricter.)
"""
import re

from . import profiles

COLOURS = {"Red": "red", "Green": "green", "Blue": "blue", "White": "white", "Warm White": "white", "Cold White": "white", "Amber": "amber",
           "UV": "uv", "Lime": "lime", "Cyan": "cyan", "Magenta": "magenta", "Yellow": "yellow"}
SINGLE = {"Pan": "pan", "Tilt": "tilt", "PanTiltSpeed": "move_speed", "Zoom": "zoom", "Focus": "focus", "Iris": "iris", "Frost": "frost",
          "ColorTemperature": "cto", "PrismRotation": "prism_rot", "Prism": "prism", "Intensity": "dimmer", "Fog": "fog", "FogOutput": "fog"}
BIG = 10 ** 9


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:24] or "mode"


def modes(fx):
    """[(name, channels)] of a fixture, for the user to choose from."""
    if not isinstance(fx, dict) or not isinstance(fx.get("modes"), list) or not isinstance(fx.get("name"), str):
        raise ValueError("that is not a fixture from the Open Fixture Library")
    out = []
    for m in fx["modes"]:
        try:
            out.append({"name": str(m.get("name") or m.get("shortName")), "channels": len(_names(fx, m))})
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return out


def _pixels(fx):
    mx = fx.get("matrix") or {}
    if mx.get("pixelKeys"):
        return [str(k) for z in mx["pixelKeys"] for y in z for k in y if k is not None]
    n = 1
    for v in mx.get("pixelCount") or [0]:
        n *= int(v)
    return [str(k + 1) for k in range(min(n, profiles.MAX_CHANNELS))]


def _names(fx, mode):
    """A mode's channel names, with those of the cells of a bar written out."""
    out = []
    for c in mode.get("channels") or []:
        if not isinstance(c, dict):
            out.append(c)
            continue
        if c.get("insert") != "matrixChannels":
            raise ValueError("this mode has a kind of channel that is not known here")
        keys = c.get("repeatFor")
        keys = [str(k) for k in keys] if isinstance(keys, list) else _pixels(fx)
        each = c.get("templateChannels") or []
        pairs = [(k, t) for k in keys for t in each] if c.get("channelOrder", "perPixel") == "perPixel" else [(k, t) for t in each for k in keys]
        out += [t.replace("$pixelKey", k) if isinstance(t, str) else None for k, t in pairs]
    if not 1 <= len(out) <= profiles.MAX_CHANNELS:
        raise ValueError("this mode has %d channels; up to %d work here" % (len(out), profiles.MAX_CHANNELS))
    return out


def _find(fx, name):
    """(the channel's description, which fine byte it is: 0 for the channel itself)."""
    here = dict(fx.get("availableChannels") or {})
    for t, ch in (fx.get("templateChannels") or {}).items():
        pat = re.escape(t).replace(re.escape("$pixelKey"), "(.+)")
        if re.match("^" + pat + "$", name):
            here[name] = ch
        for k, a in enumerate(ch.get("fineChannelAliases") or []):
            if re.match("^" + re.escape(a).replace(re.escape("$pixelKey"), "(.+)") + "$", name):
                return ch, k + 1
    if name in here:
        return here[name], 0
    for ch in here.values():
        if name in (ch.get("fineChannelAliases") or []):
            return ch, ch["fineChannelAliases"].index(name) + 1
    return None, 0


def _caps(ch):
    """[(from, to, capability)], with ranges written for 16 bits brought back to 8."""
    if "capability" in ch:
        return [(0, 255, ch["capability"])]
    out = []
    res = str(ch.get("dmxValueResolution", ""))
    caps = ch.get("capabilities") or []
    wide = res != "8bit" and any(max(c.get("dmxRange", [0, 0])) > 255 for c in caps)
    for c in caps:
        lo, hi = c.get("dmxRange", [0, 255])
        out.append((lo >> 8, hi >> 8, c) if wide else (lo, hi, c))
    return out


def _speed(v):
    v = str(v).lower().strip()
    if v.startswith(("slow", "stop", "0")):
        return 0.0
    if v.startswith("fast"):
        return BIG
    m = re.match(r"^-?([0-9.]+)", v)
    return float(m.group(1)) if m else 1.0


def _name(c):
    for k in ("comment", "effectName", "shutterEffect", "colorPreset"):
        if c.get(k):
            return re.sub(r"[^\x20-\x7e]", " ", str(c[k])).strip()[:40] or c["type"]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", c.get("type", "?"))[:40]


def _slots(fx, name, caps):
    """(role, slots) for a channel that turns a wheel, or None."""
    kinds = {c["type"] for _, _, c in caps}
    if not kinds & {"WheelSlot", "ColorPreset", "WheelShake"}:
        return None
    wheels = fx.get("wheels") or {}
    rows, colours, gobos = [], 0, 0
    for lo, hi, c in caps:
        if c["type"] == "ColorPreset":
            cols = c.get("colors") or c.get("colorsStart") or []
            rows.append((lo, hi, _name(c), cols[0] if len(cols) == 1 else None, len(cols) == 1))
            colours += bool(cols)
        elif c["type"] == "WheelSlot" and "slotNumber" in c and float(c["slotNumber"]).is_integer():
            which = c.get("wheel", name)
            which = which[0] if isinstance(which, list) else which
            slots = (wheels.get(which) or {}).get("slots") or []
            k = int(c["slotNumber"]) - 1
            s = slots[k] if 0 <= k < len(slots) else {"type": "?"}
            t = s.get("type")
            cols = s.get("colors") or []
            label = s.get("name") or ("Open" if t in ("Open", "Closed") else c.get("comment") or ("Gobo %d" % k if t == "Gobo" else "Slot %d" % (k + 1)))
            rows.append((lo, hi, re.sub(r"[^\x20-\x7e]", " ", str(label)).strip()[:40] or "Slot", "#ffffff" if t == "Open" else cols[0] if len(cols) == 1 else None, True))
            colours += t == "Color"
            gobos += t in ("Gobo", "AnimationGoboStart", "Iris", "Frost") or t == "Prism"
        else:
            rows.append((lo, hi, _name(c), None, False))
    if colours > gobos:
        good = [r for r in rows if r[4] and r[3] and re.match(r"^#[0-9a-fA-F]{6}$", r[3])]
        seen, out = set(), []
        for lo, hi, n, col, _ in good:           # a split colour or a second open position is no use for matching
            if n not in seen:
                seen.add(n)
                out.append({"from": lo, "to": hi, "name": n, "color": col})
        out.sort(key=lambda s: s["color"].lower() != "#ffffff")      # the open position first
        return ("wheel", out[:profiles.MAX_SLOTS]) if out else None
    out = [{"from": lo, "to": hi, "name": n} for lo, hi, n, _, ok in rows if ok] + [{"from": lo, "to": hi, "name": n} for lo, hi, n, _, ok in rows if not ok]
    return ("gobo", out[:profiles.MAX_SLOTS]) if out else None


def _strobe(caps):
    off = next(((lo + hi) // 2 if lo else 0 for lo, hi, c in caps if c["type"] == "ShutterStrobe" and c.get("shutterEffect") == "Open"),
               next(((lo + hi) // 2 if lo else 0 for lo, hi, c in caps if c["type"] == "NoFunction"), None))
    for lo, hi, c in caps:
        if c["type"] == "ShutterStrobe" and c.get("shutterEffect") == "Strobe" and not c.get("randomTiming") and not c.get("soundControlled") and hi > lo:
            slow, fast = (lo, hi) if _speed(c.get("speedStart", "slow")) <= _speed(c.get("speedEnd", "fast")) else (hi, lo)
            return {"off": lo if off is None else off, "slow": min(slow + 1, 255) if off is None else slow, "fast": fast}
    return off


def convert(fx, mode, maker="", key=""):
    """(definition, [what to look at]) for one of a fixture's modes, by its name."""
    found = next((m for m in fx.get("modes") or [] if mode in (m.get("name"), m.get("shortName"))), None)
    if not found:
        raise ValueError("that fixture has no such mode")
    names = _names(fx, found)
    maker = str(maker or "")[:40]
    chans, slots, labels, rest, flip, notes, strobe = [], {}, {}, {}, [], [], None
    cells = {}

    def hold(i, name, ch, caps):
        v = ch.get("defaultValue", 0) if ch else 0
        m = re.match(r"^(\d+(\.\d+)?)%$", str(v))
        v = round(float(m.group(1)) * 2.55) if m else v if isinstance(v, int) and not isinstance(v, bool) else 0
        if v > 255:
            v >>= 8
        idle = next(((lo + hi) // 2 if lo else 0 for lo, hi, c in caps if c["type"] == "NoFunction"), None)
        if ch and "defaultValue" not in ch and idle is not None:
            v = idle
        chans.append(min(max(v, 0), 255))
        labels[str(i)] = re.sub(r"[^\x20-\x7e]", " ", str(name)).strip()[:30] or "Channel"
        if len(caps) > 1:
            slots[str(i)] = [{"from": lo, "to": hi, "name": _name(c)} for lo, hi, c in caps][:profiles.MAX_SLOTS]
        elif caps and caps[0][2]["type"] == "NoFunction":
            return
        notes.append("Channel %d, %s, is held at %d." % (i + 1, labels[str(i)], chans[-1]))
    for i, name in enumerate(names):
        ch, fine = _find(fx, name) if isinstance(name, str) else (None, 0)
        if ch is None:
            chans.append(0)
            if name:
                notes.append("Channel %d, %s, is not described." % (i + 1, name))
            continue
        caps = _caps(ch)
        kinds = {c["type"] for _, _, c in caps} - {"NoFunction"}
        first = next((c for _, _, c in caps if c["type"] != "NoFunction"), {"type": "NoFunction"})
        role = None
        if fine:
            role = {"Pan": "pan_fine", "Tilt": "tilt_fine", "Intensity": "dimmer_fine", "Zoom": "zoom_fine", "Focus": "focus_fine"}.get(first["type"]) if fine == 1 else None
            if role in chans or role and profiles.FINE[role] not in chans and not any(
                    isinstance(n, str) and _find(fx, n) == (ch, 0) for n in names):
                role = None
            if role is None:
                chans.append(0)
                continue
        elif len(kinds) == 1 and first["type"] == "ColorIntensity":
            role = COLOURS.get(first.get("color"))
        elif len(kinds) == 1 and first["type"] in SINGLE:
            role = SINGLE[first["type"]]
            if role in profiles.SMOOTH and len(caps) == 1:
                a, b = (str(first.get(k, "")).lower() for k in ({"zoom": "angleStart", "move_speed": "speedStart", "focus": "distanceStart"}.get(role, "-"),
                                                                 {"zoom": "angleEnd", "move_speed": "speedEnd", "focus": "distanceEnd"}.get(role, "-")))
                if role == "zoom" and (a.startswith("wide") or _deg(a) > _deg(b)) or role == "move_speed" and a.startswith("fast"):
                    flip.append(role)
            if role == "move_speed":        # sits at its fastest
                rest[role] = 0 if role in flip else 255
        elif "Prism" in kinds and kinds <= {"Prism", "PrismRotation"}:
            role = "prism"
        elif "ShutterStrobe" in kinds and strobe is None:
            got = _strobe(caps)
            if isinstance(got, dict):
                strobe, role = got, "strobe"
                if len(kinds) > 1:
                    notes.append("Channel %d does more than strobe: try the strobe out." % (i + 1))
            elif got is not None:
                hold(i, name, dict(ch, defaultValue=got), caps)
                continue
        elif kinds & {"WheelSlotRotation", "WheelRotation"} and "WheelSlot" not in kinds:
            role = "gobo_rot"
        got = _slots(fx, name, caps) if role is None else None
        if got:
            role = got[0]
            if role == "gobo" and "gobo" in chans:
                role = "gobo2"
            slots[role] = got[1]
        elif role == "prism":
            slots["prism"] = [{"from": lo, "to": hi, "name": "Open" if c["type"] == "NoFunction" else _name(c)} for lo, hi, c in caps]
            if caps[0][2]["type"] != "NoFunction":
                slots["prism"].sort(key=lambda s: s["name"] != "Open")
        if role == "gobo_rot" and "gobo_rot" in chans:
            role = "gobo2_rot"
        if role is None or role in chans and role not in COLOURS.values() and role != "dimmer":
            slots.pop(role, None) if role and role not in chans else None
            hold(i, name, ch, caps)
            continue
        if role in chans:                   # the same colour again: another cell of a bar
            cells[role] = cells.get(role, 1) + 1
            role = "%s#%d" % (role, cells[role])
        chans.append(role)
    kind = "fog" if "fog" in chans else "light"
    if kind == "fog":
        chans = [c if c == "fog" or isinstance(c, int) else 0 for c in chans]
        slots, rest, flip, strobe = {k: v for k, v in slots.items() if k.isdigit()}, {}, [], None
    if any(c in chans for c in profiles.CMY) and not all(c in chans for c in profiles.CMY):
        chans = [0 if c in profiles.CMY else c for c in chans]
    label = str(found.get("shortName") or found["name"])
    title = "%s (%s)" % (fx["name"], label if re.search(r"ch", label, re.I) else "%s, %d ch" % (label, len(names)))
    d = {"id": "%s/%s/%s" % (slug(maker) if maker else "mine", slug(key or fx["name"]), slug(label)), "name": title if len(title) <= 60 else "%s (%d ch)" % (fx["name"][:48], len(names)),
         "maker": maker, "kind": kind, "channels": chans}
    if strobe:
        d["strobe"] = strobe
    phys = dict(fx.get("physical") or {}, **(found.get("physical") or {}))
    lens = (phys.get("lens") or {}).get("degreesMinMax")
    if isinstance(lens, list) and len(lens) == 2 and 0 < lens[0] <= lens[1] <= 180:
        d["beam"] = [max(lens[0], .5), max(lens[1], .5)]
    move, focus = {}, phys.get("focus") or {}
    for k, own in (("pan", "panMax"), ("tilt", "tiltMax")):
        if k in chans:
            ch = _find(fx, names[chans.index(k)])[0]
            c = _caps(ch)[0][2]
            turn = abs(_deg(c.get("angleEnd", "")) - _deg(c.get("angleStart", "")))
            v = focus.get(own) if isinstance(focus.get(own), (int, float)) else turn
            if 1 <= v <= 720:
                move[k] = v
    cats = set(fx.get("categories") or [])
    body = "head" if move or "Moving Head" in cats else "laser" if "Laser" in cats else "bar" if "Pixel Bar" in cats else "strobe" if cats == {"Strobe"} else "panel" if "Blinder" in cats else None
    if kind == "light":
        d.update({k: v for k, v in (("move", move), ("body", body), ("rest", {k: v for k, v in rest.items() if k in chans}), ("flip", flip)) if v})
    for k, v in (("slots", slots), ("labels", labels)):
        if v:
            d[k] = v
    return profiles.Profile(d).data, notes


def _deg(v):
    m = re.match(r"^(-?[0-9.]+)", str(v))
    return float(m.group(1)) if m else 0.0
