"""Zoom and focus tuned to the room.

Where a beam is sharp depends on its zoom, on which of its pattern wheels is in use, and on how far away it lands.
The first two are the light's own optics: a fixture definition can carry them as "sharp" (see profiles). The rest is
the room, so the user tunes a few reference directions: straight out, and towards each wall. A light keeps that as

    {"type":  the fixture type it was tuned as,
     "stops": [{"name", "pan", "tilt", "zoom", "focus", "wheel": the pattern wheel it was tuned with, or ""}],
     "sharp": {wheel: [[zoom, focus], ...]}}              only where the type has none of its own

From then on zoom and focus are asked for around those references: .5 is as tuned, less is narrower, more is wider.
"""
import math

from . import stage

WHEELS = ("gobo", "gobo2")
NAMES = ("Straight out", "Front wall", "Back wall", "Left wall", "Right wall")
TRIM = .6           # how much of the focus channel the whole of its slider covers, once focus follows by itself


def number(v, what, lo=0.0, hi=1.0):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ValueError("%s is a number from %g to %g" % (what, lo, hi))
    return round(float(v), 4)


def check(d):
    """A light's tuning as it is stored, or {} for none."""
    if not d:
        return {}
    if not isinstance(d, dict) or not isinstance(d.get("type"), str) or len(d["type"]) > 120:
        raise ValueError("bad tuning")
    stops, sharp = d.get("stops"), d.get("sharp") or {}
    if not isinstance(stops, list) or not 1 <= len(stops) <= 5 or any(not isinstance(s, dict) for s in stops):
        raise ValueError("a tuning has 1 to 5 stops")
    out = []
    for s in stops:
        if s.get("name") not in NAMES or s["name"] in [x["name"] for x in out]:
            raise ValueError("a stop is one of: " + ", ".join(NAMES))
        if s.get("wheel", "") not in WHEELS + ("",):
            raise ValueError("a stop's wheel is gobo or gobo2")
        out.append(dict({k: number(s.get(k), k) for k in ("pan", "tilt", "zoom", "focus")}, name=s["name"], wheel=s.get("wheel", "")))
    if not isinstance(sharp, dict) or any(k not in WHEELS + ("",) or not isinstance(v, list) or not 1 <= len(v) <= 12
                                          or any(not isinstance(p, list) or len(p) != 2 for p in v) for k, v in sharp.items()):
        raise ValueError("sharp is {wheel: [[zoom, focus], ...]}")
    return {"type": d["type"], "stops": out, "sharp": {k: sorted([number(a, "zoom"), number(b, "focus")] for a, b in v) for k, v in sharp.items()}}


def along(points, x):
    """The value at x on a line through [[x, y], ...], in order of x."""
    if x <= points[0][0]:
        return points[0][1]
    for (a, p), (b, q) in zip(points, points[1:]):
        if x <= b:
            return p + (q - p) * (x - a) / (b - a) if b > a else q
    return points[-1][1]


def curve(curves, wheel):
    return curves.get(wheel) or next(iter(curves.values()), None)


def heading(pan, tilt, move):
    p, t = math.radians((pan - .5) * move["pan"]), math.radians((tilt - .5) * move["tilt"])
    return math.sin(t) * math.sin(p), math.cos(t), math.sin(t) * math.cos(p)


def shares(stops, pan, tilt, move):
    """How much each stop counts for where the head points: the near ones most, and the one it is on all but alone."""
    here, out = heading(pan, tilt, move), []
    for s in stops:
        far = math.degrees(math.acos(min(max(sum(a * b for a, b in zip(here, heading(s["pan"], s["tilt"], move))), -1.0), 1.0)))
        out.append(1 / (far * far + 1))
    return [v / sum(out) for v in out]


def settle(prof, tune, pan, tilt, beam):
    """`beam` with its zoom and focus worked out: around the references, and sharp whatever the zoom and the pattern."""
    tune = tune if tune and tune.get("type") == prof.id else {}
    stops, curves = tune.get("stops") or [], tune.get("sharp") or prof.sharp
    if not stops and not curves:
        return beam
    out, part = dict(beam), shares(stops, pan, tilt, prof.move)
    if stops and "zoom" in prof.can:
        base, ask = sum(k * s["zoom"] for k, s in zip(part, stops)), beam.get("zoom")
        ask = .5 if ask is None else min(max(ask, 0.0), 1.0)
        out["zoom"] = base * ask * 2 if ask < .5 else base + (1 - base) * (ask * 2 - 1)
    if "focus" in prof.can:
        zoom = out.get("zoom")
        zoom = prof.rest.get("zoom", 0) / 255 if zoom is None else zoom
        wheel = next((w for w in reversed(WHEELS) if int(beam.get(w) or 0)), "gobo")
        if curves:
            sharp = along(curve(curves, wheel), zoom) + sum(k * (s["focus"] - along(curve(curves, s["wheel"]), s["zoom"])) for k, s in zip(part, stops))
        else:
            sharp = sum(k * s["focus"] for k, s in zip(part, stops))
        ask = beam.get("focus")
        out["focus"] = min(max(sharp + ((.5 if ask is None else ask) - .5) * TRIM, 0.0), 1.0)
    return out


def pattern(prof, wheel):
    """A slot that shows well whether it is sharp: one from the middle of the wheel that keeps still."""
    slots = prof.slots.get(wheel) or []
    plain = [i for i, s in enumerate(slots) if i and not any(w in s["name"].lower() for w in ("shak", "scroll", "open", "rainbow", "rotat"))]
    return plain[len(plain) // 2] if plain else min(1, max(len(slots) - 1, 0))


def flip_of(light):
    return light.get("flip") or []


LEAN = 20           # degrees it leans for the user to see to which side: enough to tell, and not far


def leans(prof, light):
    """Two ways to point it, a quarter turn apart, for the user to say which side of the room each is."""
    if not {"pan", "tilt"} <= set(prof.where):
        return []
    limit = light.get("limit") or [LEAN, 360]
    lean, turn = min(LEAN, limit[0]), min(90, limit[1], prof.move["pan"] / 2)
    return [{"pan": .5, "tilt": round(.5 + lean / prof.move["tilt"], 4)}, {"pan": round(.5 + turn / prof.move["pan"], 4), "tilt": round(.5 + lean / prof.move["tilt"], 4)}] if lean >= 5 and turn >= 90 else []


def plan(prof, pos, rot, light, room):
    """What to step through for this light: [{"kind": "stop" | "sharp", "name", "pan", "tilt", "zoom", "focus", "wheel", "slot", "short"}].
    "sharp" steps come first, for a type that does not say how its focus follows its zoom. "short": its limit keeps it from the wall. A side it is to avoid has no step."""
    if not {"pan", "tilt"} & set(prof.where):
        raise ValueError("this light has no head to aim")
    if not {"zoom", "focus"} & set(prof.can):
        return []
    fence = stage.Fence(rot, prof.move, flip_of(light), light["avoid"], light.get("limit") or ()) if light.get("avoid") else None
    wheels = [w for w in WHEELS if w in prof.can]
    first, limit, flip = (wheels or [""])[0], light.get("limit") or [], light.get("flip") or []
    old = light.get("tune") or {}
    old = {s["name"]: s for s in old.get("stops", [])} if old.get("type") == prof.id else {}

    def step(kind, name, pan, tilt, zoom, wheel, short=False):
        focus = along(curve(prof.sharp, wheel), zoom) if prof.sharp else .5
        return {"kind": kind, "name": name, "pan": round(pan, 4), "tilt": round(tilt, 4), "zoom": zoom, "focus": round(focus, 4), "wheel": wheel,
                "slot": pattern(prof, wheel) if wheel else 0, "short": short}
    out = []
    if "focus" in prof.can and not prof.sharp:
        for w in wheels or [""]:
            for z in (0.0, .5, 1.0) if "zoom" in prof.can else (0.0,):
                out.append(step("sharp", NAMES[0], .5, .5, z, w))
    w, d, h = room["w"], room["d"], room["h"]
    out.append(step("stop", NAMES[0], .5, .5, .4, first))
    for name, spot, ahead in ((NAMES[1], (w / 2, h / 2, d), (0, 0, 1)), (NAMES[2], (w / 2, h / 2, 0), (0, 0, -1)), (NAMES[3], (0, h / 2, d / 2), (-1, 0, 0)), (NAMES[4], (w, h / 2, d / 2), (1, 0, 0))):
        if name.split()[0].lower() in (light.get("avoid") or []):
            continue
        pan, tilt = stage.aim(pos, rot, spot, prof.move, flip)
        short = bool(limit) and abs(tilt - .5) * prof.move["tilt"] > limit[0] + .5
        if short:                       # as far as it may lean, straight at that wall: aimed at the middles, several would end up on one side
            pan, tilt = stage.aim(pos, rot, [p + 9 * a for p, a in zip(pos, ahead)], prof.move, flip)
            tilt = .5 + math.copysign(min(abs(tilt - .5), limit[0] / prof.move["tilt"]), tilt - .5)
        if limit:
            pan = min(max(pan, .5 - limit[1] / prof.move["pan"]), .5 + limit[1] / prof.move["pan"])
        if fence:
            pan, tilt = fence(pan, tilt)
        out.append(step("stop", name, min(max(pan, 0.0), 1.0), min(max(tilt, 0.0), 1.0), .4, first, short))
    for s in out:
        if s["kind"] == "stop" and s["name"] in old:
            s.update({k: old[s["name"]][k] for k in ("zoom", "focus", "wheel")}, slot=pattern(prof, old[s["name"]]["wheel"]) if old[s["name"]]["wheel"] else 0, known=True)
    return out
