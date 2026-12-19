#!/usr/bin/env python3
"""Convert fixtures from Open Fixture Library (https://open-fixture-library.org, MIT) into
library/fixtures/.

    git clone --depth 1 https://github.com/OpenLightingProject/open-fixture-library /some/dir
    python3 -I tools/import_ofl.py /some/dir

Only fixture modes this controller can drive correctly are taken, and the converter is
deliberately cautious: a mode is skipped unless every one of its channels is either a
colour, a dimmer, a strobe or a fog output, or can be parked at a value the fixture's own
data marks as "no function". So moving heads, multi-cell bars, colour wheels and anything
with a channel that must be set just right are left out rather than guessed at.

Files written here carry "source": "open-fixture-library"; a re-run replaces them and
never touches hand-written files (which also win when both describe the same fixture).
"""
import collections
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pi"))
from dmxpi import profiles  # noqa: E402

SOURCE = "open-fixture-library"
COLOURS = {"Red": "red", "Green": "green", "Blue": "blue", "White": "white", "Amber": "amber", "UV": "uv", "Lime": "lime",
           "Warm White": "white", "Cold White": "white"}
# channels that only tune an effect; with the effect itself parked, any value is harmless
WANTED = {"Color Changer", "Dimmer", "Strobe", "Blinder", "Smoke", "Hazer", "Other"}
UNWANTED = {"Moving Head", "Scanner", "Barrel Scanner", "Laser", "Fan", "Stand"}   # out of scope for now
HARMLESS = {"Speed", "EffectSpeed", "EffectDuration", "EffectParameter", "SoundSensitivity", "StrobeSpeed", "StrobeDuration"}


class Skip(Exception):
    pass


def caps_of(ch):
    caps = [ch["capability"]] if "capability" in ch else ch.get("capabilities") or []
    out = []
    for c in caps:
        lo, hi = c.get("dmxRange", [0, 255])
        if not (isinstance(lo, int) and isinstance(hi, int) and 0 <= lo <= hi <= 255):
            raise Skip("a channel is not plain 8-bit")
        out.append((lo, hi, c))
    if not out:
        raise Skip("a channel has no description")
    return out


def at(caps, value):
    for lo, hi, c in caps:
        if lo <= value <= hi:
            return c
    raise Skip("a channel has a gap in its ranges")


def speed(text):
    text = str(text).strip().lower()
    if text.startswith("slow"):
        return 0.0
    if text.startswith("fast"):
        return 1e9
    m = re.match(r"^([0-9.]+)\s*(hz|%|bpm)$", text)
    if not m:
        raise Skip("strobe speed not understood")
    return float(m.group(1)) / (60 if m.group(2) == "bpm" else 1)


def strobe_channel(caps):
    """(off, slow, fast) for a shutter channel, or None when it has nothing we would use."""
    off = None
    for lo, hi, c in caps:
        if c["type"] == "ShutterStrobe" and c.get("shutterEffect") == "Open" or c["type"] == "NoFunction":
            off = 0 if lo == 0 else (lo + hi) // 2
            if c["type"] != "NoFunction":
                break
    if off is None:
        for lo, hi, c in caps:   # "strobe 0 Hz .. 20 Hz": the bottom of the range is not strobing at all
            if (c["type"] == "ShutterStrobe" and c.get("shutterEffect") == "Strobe" and hi - lo > 1
                    and re.match(r"^0(\.0+)?\s*hz$", str(c.get("speedStart", "")).strip().lower()) and speed(c["speedEnd"]) > 0):
                return (lo, lo + 1, hi)
        raise Skip("no way to hold the shutter open")
    for lo, hi, c in caps:
        if (c["type"] == "ShutterStrobe" and c.get("shutterEffect") == "Strobe" and not c.get("randomTiming")
                and not c.get("soundControlled") and "speedStart" in c and hi > lo):
            return (off, lo, hi) if speed(c["speedStart"]) <= speed(c["speedEnd"]) else (off, hi, lo)
    return off


def fog_channel(caps):
    top, zero = at(caps, 255), at(caps, 0)
    if top["type"] not in ("Fog", "FogOutput") or str(top.get("fogOutput", "")).lower() == "off":
        raise Skip("fog channel does not fog at full")
    quiet = (zero["type"] == "NoFunction" or str(zero.get("fogOutput", "")).lower() == "off"
             or str(zero.get("fogOutputStart", "")).lower() in ("off", "0%", "0m^3/min"))
    if not quiet:
        raise Skip("fog channel is not off at zero")


def parked(ch, caps, kind):
    """The value to hold a channel at when the controller does not drive it."""
    value = ch.get("defaultValue", 0)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 255:
        value = 0
    if at(caps, value)["type"] == "NoFunction":
        return value
    if at(caps, 0)["type"] == "NoFunction":
        return 0
    if kind == "light" and all(c["type"] in HARMLESS for _, _, c in caps):
        return value
    raise Skip("channel %r cannot be parked safely" % at(caps, value)["type"])


def convert(mode, available):
    fine = {a for ch in available.values() for a in ch.get("fineChannelAliases", [])}
    names = mode.get("channels") or []
    if not 1 <= len(names) <= profiles.MAX_CHANNELS:
        raise Skip("too many channels")
    kinds = set()
    for name in names:
        if isinstance(name, str) and name in available:
            kinds |= {c["type"] for _, _, c in caps_of(available[name])}
    kind = "fog" if kinds & {"Fog", "FogOutput"} else "light"
    channels, strobe, whites = [], None, 0
    for name in names:
        if name is None or isinstance(name, str) and name in fine:
            channels.append(0)
            continue
        if not isinstance(name, str) or name not in available:
            raise Skip("uses matrix or switching channels")
        ch = available[name]
        caps = caps_of(ch)
        types = {c["type"] for _, _, c in caps}
        whole = len(caps) == 1
        first = caps[0][2]
        if kind == "fog":
            if types & {"Fog", "FogOutput"}:
                if "fog" in channels:
                    raise Skip("more than one fog channel")
                fog_channel(caps)
                channels.append("fog")
            else:
                channels.append(parked(ch, caps, kind))
        elif types & {"Intensity", "ColorIntensity"}:
            if not whole:
                raise Skip("a colour or dimmer shares its channel with something else")
            if first["type"] == "Intensity":
                role = "dimmer"
            else:
                role = COLOURS.get(first.get("color"))
                whites += first.get("color") in ("White", "Warm White", "Cold White")
            if not role or role in channels or whites > 1:
                raise Skip("colour %r is not supported, or appears more than once" % first.get("color", "dimmer"))
            channels.append(role)
        elif "ShutterStrobe" in types and strobe is None:
            if types - {"ShutterStrobe", "NoFunction"}:
                raise Skip("the shutter shares its channel with something else")
            got = strobe_channel(caps)
            if isinstance(got, tuple):
                strobe = got
                channels.append("strobe")
            else:
                channels.append(got)
        else:
            channels.append(parked(ch, caps, kind))
    out = {"kind": kind, "channels": channels}
    if strobe:
        out["strobe"] = dict(zip(("off", "slow", "fast"), strobe))
    return out


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "mode"


def main():
    src = Path(sys.argv[1]) / "fixtures"
    makers = json.loads((src / "manufacturers.json").read_text())
    dest = ROOT / "library" / "fixtures"
    own = set()
    for path in dest.rglob("*.json"):
        d = json.loads(path.read_text())
        if d.get("source") == SOURCE:
            path.unlink()
        else:
            own.add(d["id"])
    why, taken, fixtures = collections.Counter(), 0, 0
    for path in sorted(src.glob("*/*.json")):
        fx = json.loads(path.read_text())
        maker_key, fx_key = path.parent.name, path.stem
        maker = makers.get(maker_key, {}).get("name", maker_key)
        seen, got = set(), 0
        cats = set(fx.get("categories", []))
        if not cats & WANTED or cats & UNWANTED:
            why["a kind of fixture that is out of scope"] += len(fx.get("modes", []))
            continue
        for mode in fx.get("modes", []):
            label = mode.get("shortName") or mode.get("name") or "mode"
            try:
                d = convert(mode, fx.get("availableChannels", {}))
                n = len(d["channels"])
                name = "%s (%s)" % (fx["name"], label if re.search(r"ch", label, re.I) else "%s, %d ch" % (label, n))
                if len(name) > 60:
                    name = "%s (%d ch)" % (fx["name"][:50], n)
                key = slug(label)
                while key in seen:
                    key += "-x"
                seen.add(key)
                d = dict(id="%s/%s/%s" % (maker_key, fx_key, key), name=name, maker=maker[:40], **d)
                d = profiles.Profile(d).data          # the same check the controller applies
            except Skip as e:
                why[re.sub(r"'.*?'", "…", str(e))] += 1
                continue
            except ValueError as e:
                why["not valid here: " + re.sub(r"\d+", "N", str(e))[:50]] += 1
                continue
            if d["id"] in own:
                continue
            out = dest / maker_key / ("%s.%s.json" % (fx_key, key))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(dict(d, source=SOURCE), indent=2) + "\n")
            taken += 1
            got = 1
        fixtures += got
    print("imported %d modes of %d fixtures" % (taken, fixtures))
    for reason, n in why.most_common():
        print("  skipped %4d: %s" % (n, reason))


if __name__ == "__main__":
    main()
