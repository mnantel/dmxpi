"""The controller as a set of tools for an AI assistant, over the Model Context Protocol.

An assistant that speaks MCP is pointed at http://<this controller>/mcp with the key made in
Setup, and can then do whatever the page can: set up fixtures, place them in the room, write
scenes, build shows, and run it all. Off until the user switches it on; the PIN, the updates and
this switch itself stay out of its reach.

Plain JSON-RPC over one POST each: this server keeps no session and never speaks first.
"""
import inspect
import json
from pathlib import Path

from .version import __version__

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
KEEP_OUT = ("pin.", "update.", "mcp.", "auth", "config.export", "config.import")      # not through `command`; backups have tools of their own

ABOUT = """This is DMXPi, a stage-light controller running on a Raspberry Pi. It plays scenes (each a small Python \
codebase) on DMX lights and moving heads, in a room it knows the shape of.

Start with get_status and get_rig. Before writing or changing a scene, read the resource dmxpi://guide/scenes (or call scene_guide): it covers movement, sound, fog, gobos, MIDI and the rest; before \
describing a fixture, read dmxpi://guide/fixtures. Lights are real and people may be standing under them: \
prefer check_scene and look before playing something new, avoid fast strobing unless asked, and say what \
you are about to change when a show is running. `sel` picks lights: "all", "heads", "zone:<group>", \
"type:<type id>", "light:<id>", or a list of ids. Positions are metres: x from the left wall, y up, z from \
the back wall towards the audience."""

S, N, I, B = {"type": "string"}, {"type": "number"}, {"type": "integer"}, {"type": "boolean"}
SEL = {"description": 'Which lights: "all", "heads", "zone:<group>", "type:<type id>", "light:<id>", or a list of light ids', "anyOf": [S, {"type": "array", "items": S}]}
XYZ = {"type": "array", "items": N, "minItems": 3, "maxItems": 3}
UNIT = {"type": "number", "minimum": 0, "maximum": 1}
FILES = {"type": "object", "additionalProperties": S, "description": 'The scene\'s files, {file name: text}, with a "scene.py"'}
TOOLS = {}


class Refused(Exception):
    pass


def tool(desc, needs=(), reads=False, removes=False, **props):
    def keep(fn):
        TOOLS[fn.__name__] = (fn, {
            "name": fn.__name__, "description": desc,
            "inputSchema": {"type": "object", "properties": props, "required": list(needs), "additionalProperties": False},
            "annotations": {"readOnlyHint": reads, "destructiveHint": removes, "openWorldHint": False}})
        return fn
    return keep


def do(c, op, **m):
    out = c.handle(dict({k: v for k, v in m.items() if v is not None}, op=op))
    if not out.pop("ok"):
        raise Refused(out.get("err", "refused"))
    return out


def hexed(col):
    from .engine import display_rgb
    return "#" + "".join("%02x" % round(255 * x) for x in display_rgb(col))


def six(v):
    """"#rrggbb" or six numbers as the six-colour mix, with anything white given to the warm and lime emitters too."""
    from . import scenedata
    try:
        return list(scenedata.colour(v))
    except ValueError as e:
        raise Refused(str(e))


# ---------------------------------------------------------------- looking
@tool("What is playing, the main settings, and any problem with the hardware.", reads=True)
def get_status(c):
    st = c.state()
    keys = ("name", "version", "on", "master", "mode", "scene", "scene_level", "speed", "strobe", "shuffle", "show", "show_step", "music", "mic", "dmx", "midi", "blackout", "fade",
            "dwell", "palette", "zones", "zone_levels", "no_strobe", "no_uv", "scene_err", "taken", "favs", "hidden", "units", "fog_every", "fog_for", "fog_level", "knob_a", "knob_b")
    return {k: st[k] for k in keys}


@tool("The room, every light and fog machine (type, address, group, position, orientation, aim), saved head positions, and what the fixture types in use can do.", reads=True)
def get_rig(c):
    from . import stage
    st = c.state()
    lights, rig = [], c.engine.lights
    where = lambda i, x: [round(v, 2) for v in stage.place(i, len(st["lights"]), st["room"], x, rig[i][1])[0]] if x["pos"] and len(rig) == len(st["lights"]) else x["pos"] or None   # noqa: E731
    for i, x in enumerate(st["lights"]):
        lights.append({"id": x["id"], "name": x["name"] or "Light %d" % (i + 1), "type": st["profiles"][i], "unit": (st["fixtures"][i] - 1) // 512, "address": (st["fixtures"][i] - 1) % 512 + 1,
                       "group": x["zone"], "level": x["level"], "in_scenes": x["scenes"], "position": where(i, x), "orientation": x["rot"] or None, "pan": x["pan"], "tilt": x["tilt"], "home": x["home"],
                       "reversed": x["flip"], "avoids": x["avoid"], "beam": x["beam"], "color": hexed(st["colors"][i]), "sway": x["move"]})
    used = {x["type"] for x in lights} | {f["profile"] for f in st["fog"]}
    return {"room": st["room"], "lights": lights, "fog_machines": st["fog"], "saved_positions": [{"id": a["id"], "name": a["name"]} for a in st["aims"]],
            "types": [t for t in c._types() if t["id"] in used], "note": "A light with no position is laid out automatically along the back of the room. A position is what a head turns about, and is moved in from walls, floor and ceiling as far as the light's body needs."}


@tool("What the stage looks like at this moment: the colour and brightness each light is showing, how it strobes, and for moving heads the spot in the room its beam lands on.", reads=True)
def look(c):
    from . import stage
    e, st = c.engine, c.state()
    out, room = [], st["room"]
    for i, (px, s) in enumerate(zip(e.preview(), e.stage())):
        row = {"id": st["lights"][i]["id"], "shows": "#%02x%02x%02x" % tuple(px[:3])}
        if s[2] is not None:
            row["strobe"] = s[2]
        pos, rot, reach, flip, head = e.mounts[i]
        d = stage.heading(rot, s[0], s[1], reach, flip) if head else stage.heading(rot)
        far = min([(edge - p) / v for p, v, size in zip(pos, d, (room["w"], room["h"], room["d"])) for edge in (0, size) if v and (edge - p) / v > .01] or [0])
        row["beam_lands_at"] = [round(p + v * far, 1) for p, v in zip(pos, d)]
        if s[3]:
            row["beam"] = s[3]
        out.append(row)
    return {"playing": st["scene"] if st["mode"] == "scene" else "plain colours", "lights": out, "fog": e.fogging}


# ---------------------------------------------------------------- fixtures
def every_type(c):
    """The types this controller knows, and the library that came with it."""
    from . import profiles
    out = {p["id"]: p for p in list(profiles.BUILTIN)}
    path = Path(__file__).parent / "web" / "library.json"
    try:
        d = json.loads(path.read_text())
        out.update({p["id"]: p for p in (json.loads(d["body"]) if "body" in d else d)["fixtures"]})
    except (OSError, ValueError, KeyError):
        pass
    out.update(c.cfg["library"])
    return out


@tool("Search the fixture library by maker and model. Gives ids and channel lists.", needs=("query",), reads=True, query=S)
def find_fixture_types(c, query):
    words = query.lower().split()
    hits = [p for p in every_type(c).values() if all(w in ("%s %s %s" % (p.get("maker", ""), p["name"], p["id"])).lower() for w in words)]
    return {"found": len(hits), "types": [{"id": p["id"], "maker": p.get("maker", ""), "name": p["name"], "kind": p["kind"], "channels": p["channels"]} for p in hits[:25]]}


@tool("The full definition of a fixture type.", needs=("id",), reads=True, id=S)
def get_fixture_type(c, id):
    d = every_type(c).get(id)
    if not d:
        raise Refused("unknown fixture type")
    return d


@tool("Add or change a fixture definition. Read dmxpi://guide/fixtures first. Check it against the real light with test_channels.", needs=("definition",), definition={"type": "object"})
def save_fixture_type(c, definition):
    do(c, "type.put", type=definition)
    return {"saved": definition.get("id")}


@tool("Remove a fixture definition that nothing uses.", needs=("id",), removes=True, id=S)
def delete_fixture_type(c, id):
    do(c, "type.remove", id=id)
    return {"removed": id}


@tool("Turn a fixture file from open-fixture-library.org (its OFL JSON) into a definition. Without a mode it lists the modes. Check the result, then save_fixture_type.", needs=("fixture",), reads=True,
      fixture={"type": "object"}, mode=S, maker=S)
def convert_fixture_file(c, fixture, mode=None, maker=""):
    return do(c, "type.convert", fixture=fixture, mode=mode, maker=maker)


def rig_now(c):
    st = c.state()
    return list(st["fixtures"]), list(st["profiles"]), [dict(f) for f in st["fog"]], [dict(x) for x in st["lights"]]


def have_type(c, pid):
    from . import profiles
    if not profiles.lookup(pid, c.cfg["library"]):
        d = every_type(c).get(pid)
        if not d:
            raise Refused("unknown fixture type %s: look for it with find_fixture_types, or describe it with save_fixture_type" % pid)
        do(c, "type.put", type=d)
    return profiles.lookup(pid, c.cfg["library"])


@tool("Add one or more lights, or a fog machine, of one type. Without an address, the next free channels are used; the real fixture must then be set to that address.", needs=("type",),
      type=S, count={"type": "integer", "minimum": 1, "maximum": 64}, address=I, unit={"type": "integer", "description": "0 is the controller's own adapter, 1 and up its network units"}, name=S, group=S)
def add_fixtures(c, type, count=1, address=None, unit=0, name="", group=""):
    prof = have_type(c, type)
    if address is None:
        addrs = do(c, "dmx.free", channels=prof.n, unit=unit, count=count)["addrs"]
        if len(addrs) < count:
            raise Refused("there is only room for %d more of those on that unit" % len(addrs))
    else:
        addrs = [512 * unit + address + k * prof.n for k in range(count)]
    a, ids, fog, lights = rig_now(c)
    if prof.kind == "fog":
        do(c, "fixtures.set", addrs=a, types=ids, fog=fog + [{"addr": x, "profile": type} for x in addrs])
        return {"fog_machines_at": addrs}
    n = len(a)
    do(c, "fixtures.set", addrs=a + addrs, types=ids + [type] * count, order=list(range(n)) + [-1] * count)
    for k in range(count):
        do(c, "light.set", index=n + k, name=(name + (" %d" % (k + 1) if count > 1 else ""))[:20] if name else None, zone=group or None)
    now = c.state()
    return {"added": [{"id": now["lights"][n + k]["id"], "unit": (now["fixtures"][n + k] - 1) // 512, "address": (now["fixtures"][n + k] - 1) % 512 + 1} for k in range(count)]}


@tool("Take lights out of the setup.", needs=("sel",), removes=True, sel=SEL)
def remove_fixtures(c, sel):
    gone = set(picked(c, sel))
    a, ids, fog, lights = rig_now(c)
    keep = [i for i in range(len(a)) if i not in gone]
    do(c, "fixtures.set", addrs=[a[i] for i in keep], types=[ids[i] for i in keep], order=keep)
    return {"removed": len(gone), "left": len(keep)}


def picked(c, sel):
    from .controller import Err
    try:
        return c._pick(sel)
    except Err as e:
        raise Refused(str(e))


@tool("Change lights: name, group, address, type, place in the room, orientation, where heads point, zoom, gobo and so on. Only what is given changes.", needs=("sel",),
      sel=SEL, name=S, group=S, address=I, unit=I, type=S, level=UNIT,
      in_scenes={"enum": ["join", "hold", "off"], "description": "while a scene plays: take part, keep its own colour, or stay dark"},
      position=dict(XYZ, description="metres: across, up, towards the audience"),
      orientation=dict(XYZ, description="degrees: [turn, lean, spin]. [0,0,0] stands pointing up; [0,180,0] hangs pointing down; turn is the direction it leans in (0 the audience, 90 the right wall)"),
      aim_at=dict(XYZ, description="point heads at this spot in the room"), pan=UNIT, tilt=UNIT, home={"type": "array", "items": UNIT, "description": "[pan, tilt] of its home position"},
      go_home=B, reversed={"type": "array", "items": {"enum": ["pan", "tilt"]}}, fan={"type": "object", "description": "spread several evenly: {\"pan\": 0.2}"},
      beam={"type": "object", "description": "zoom, focus, iris, frost, gobo_rot, prism_rot, ring (LED ring brightness) 0..1; gobo, prism, wheel by slot number; null to clear"},
      sway={"enum": ["still", "circle", "sweep", "nod", "eight"]}, sway_size=UNIT,
      follow_scene={"type": "boolean", "description": "whether a head plays the part a scene has for moving heads"}, follow_amount=dict(UNIT, description="how far it moves when it does; 0.7 is as written"),
      limit={"type": "array", "items": N, "description": "[lean, turn]: the most degrees a head may go either side of the middle of its tilt and pan, whatever is playing, to keep beams out of eyes; [] for no limit"},
      avoid={"type": "array", "items": {"enum": ["front", "back", "left", "right", "ceiling", "floor"]}, "description": "sides of the room a head must never lean towards, whatever is playing or on its way there; right only once tune_focus has settled which side is which. [] for none"}, over={"type": "number", "description": "seconds for heads to get there"})
def update_fixtures(c, sel, address=None, unit=None, type=None, **m):
    which = picked(c, sel)
    if not which:
        raise Refused("that picks no lights")
    if address is not None or unit is not None or type is not None:
        a, ids, fog, lights = rig_now(c)
        if type is not None:
            have_type(c, type)
            for i in which:
                ids[i] = type
        if address is not None or unit is not None:
            if len(which) > 1:
                raise Refused("set the address of one light at a time")
            i = which[0]
            a[i] = 512 * (unit if unit is not None else (a[i] - 1) // 512) + (address if address is not None else (a[i] - 1) % 512 + 1)
        do(c, "fixtures.set", addrs=a, types=ids)
    names = {"group": "zone", "in_scenes": "scenes", "position": "pos", "orientation": "rot", "aim_at": "at", "reversed": "flip", "sway": "move", "sway_size": "swing", "follow_scene": "follow", "follow_amount": "amount"}
    msg = {names.get(k, k): v for k, v in m.items() if k != "go_home"}
    if m.get("go_home"):
        msg["to"] = "home"
    if msg:
        do(c, "light.set", sel=which, **msg)
    return {"changed": len(which)}


@tool("Set the size of the room in metres: width, depth (back wall to audience) and height.", needs=("width", "depth", "height"), width=N, depth=N, height=N)
def set_room(c, width, depth, height):
    do(c, "set", room={"w": width, "d": depth, "h": height})
    return c.state()["room"]


@tool("Tune a moving head's zoom and focus to the room, so that patterns are sharp wherever it points and whatever a scene does with zoom. First plan: it gives the steps, "
      "straight out and towards each wall. For each step show it, let the user say how it looks, change zoom and focus and show it again. Then save every stop with what they settled on. "
      "Afterwards zoom and focus 0.5 mean as tuned. Beams are bright: ask that nobody stands in the way first. "
      "Before all that, settle which side is which: plan also gives two leans. Show each with free true, ask which side of the room it leans to, and send both answers as action sides with seen. "
      "Then ask which sides to stay away from (update_fixtures avoid), and plan again.", needs=("sel", "action"),
      sel=SEL, action={"enum": ["plan", "sides", "show", "stop", "save", "forget"]}, pan=UNIT, tilt=UNIT, zoom=UNIT, focus=UNIT, wheel={"enum": ["", "gobo", "gobo2"]}, slot=I,
      stops={"type": "array", "items": {"type": "object"}, "description": "for save: {name, pan, tilt, zoom, focus, wheel} each, from the plan's steps of kind stop"},
      seen={"type": "array", "items": S, "description": "for sides: [the side the first lean went to, the side the second did]"}, free={"type": "boolean", "description": "for show, only with the plan's leans"},
      sharp={"type": "object", "description": "for save, when the plan had steps of kind sharp: {wheel: [[zoom, focus], ...]}"})
def tune_focus(c, sel, action, **m):
    which = picked(c, sel)
    if len(which) != 1:
        raise Refused("tune one light at a time")
    if action == "save" and not m.get("stops"):
        raise Refused("save needs the stops")
    out = do(c, {"forget": "tune.save"}.get(action, "tune." + action), index=which[0], **({} if action == "forget" else m))
    return {k: v for k, v in out.items() if k != "ok"} if action in ("plan", "sides") else {"done": action}


@tool("Hold DMX channels at raw values for a while, to find out what a fixture's channels do. Ends by itself. The user has to tell you what they see.", needs=("address",),
      address=I, unit=I, values={"type": "array", "items": {"type": ["integer", "null"]}, "description": "0..255 from that address on; null lets a channel go"}, seconds=N, stop=B)
def test_channels(c, address, values=None, unit=0, seconds=20, stop=False):
    do(c, "dmx.test", **({"stop": True} if stop else {"addr": 512 * unit + address, "values": values or [], "secs": seconds}))
    return {"holding": 0 if stop else len(values or [])}


@tool("The raw DMX values going out now.", needs=("address",), reads=True, address=I, unit=I, count=I)
def read_channels(c, address, unit=0, count=32):
    return do(c, "dmx.read", addr=512 * unit + address, count=count)


@tool("Saved positions for moving heads. save: keep where they point now under a name; go: send them there; delete.", needs=("action", "id"),
      action={"enum": ["save", "go", "delete"]}, id=S, name=S, sel=SEL, over=N)
def head_positions(c, action, id, name=None, sel=None, over=None):
    if action == "save":
        do(c, "aim.put", id=id, name=name or id, sel=sel or "heads")
    elif action == "go":
        do(c, "aim.go", id=id, over=over)
    else:
        do(c, "aim.remove", id=id)
    return {"done": action}


# ---------------------------------------------------------------- running it
@tool("Play a scene or a show, on everything or one group. With seconds, the scene plays over everything that long and then what was playing comes back.",
      scene=S, show=S, step=I, group={"type": "string", "description": "only this group of lights; scene \"\" puts it back with the rest"}, seconds=N, stop_show=B)
def play(c, scene=None, show=None, step=None, group=None, seconds=None, stop_show=False):
    if stop_show:
        do(c, "show.stop")
    elif show:
        do(c, "show.play", id=show, step=step)
    elif scene is None:
        raise Refused("which scene or show?")
    elif group:
        do(c, "set", zone_scene={"zone": group, "scene": scene})
    elif seconds:
        do(c, "cue", scene=scene, secs=seconds)
    else:
        do(c, "set", scene=scene, on=True)
    return {"playing": scene if scene is not None else show}


@tool("Set the overall controls. color paints lights in one plain colour (which stops the scene).",
      on=B, brightness=UNIT, energy=dict(UNIT, description="how lively scenes are"), scene_brightness=UNIT, strobe=UNIT, blackout=B, shuffle=B, music=B,
      movers={"type": "boolean", "description": "list and shuffle only scenes that move the heads, from every group"},
      color={"description": '"#rrggbb", or [red, green, blue, lime, amber, uv] each 0..1', "anyOf": [S, {"type": "array", "items": N}]}, sel=SEL, crossfade=N,
      group=S, group_brightness=UNIT, palette={"type": "array", "items": S, "description": "colours to play every scene in; [] for its own"}, slider_a=UNIT, slider_b=UNIT, no_strobe=B, no_uv=B, fog_seconds=N)
def set_controls(c, color=None, sel=None, group=None, group_brightness=None, blackout=None, fog_seconds=None, **m):
    names = {"brightness": "master", "energy": "speed", "scene_brightness": "scene_level", "crossfade": "fade", "slider_a": "knob_a", "slider_b": "knob_b"}
    msg = {names.get(k, k): v for k, v in m.items()}
    if "palette" in msg:
        msg["palette"] = [six(v) for v in msg["palette"]]
    if color is not None:
        msg["color"], msg["sel"] = six(color), sel or "all"
    if group_brightness is not None:
        msg["zone_level"] = {"zone": group or "", "level": group_brightness}
    if msg:
        do(c, "set", **msg)
    if blackout is not None:
        do(c, "live", blackout=blackout)
    if fog_seconds is not None:
        do(c, "fog.burst", seconds=fog_seconds)
    return get_status(c)


# ---------------------------------------------------------------- scenes
@tool("Every scene: key, name, group and what it is.", reads=True)
def list_scenes(c):
    from . import scenedata
    return {"scenes": scenedata.listing(c.cfg["scene_lib"])}


@tool("The Python files of a scene, built-in or the user's own.", needs=("key",), reads=True, key=S, original=dict(B, description="a built-in scene as it came, not as it was changed"))
def get_scene_code(c, key, original=False):
    return do(c, "scene.code", key=key, original=original)


@tool("How to write a scene in Python: everything a scene can read and do, with examples. The same as the resource dmxpi://guide/scenes, for tools that cannot read resources.", reads=True)
def scene_guide(c):
    return {"guide": guide_scenes()}


@tool("Run a scene's code without keeping it: finds errors, and says how long a frame takes (it should stay well under 10 ms) and whether it moves the heads (aims). With play_seconds it also plays on the real lights for that long.",
      needs=("files",), files=FILES, play_seconds=N)
def check_scene(c, files, play_seconds=0):
    return do(c, "scene.try", files=files, secs=play_seconds) if play_seconds else do(c, "scene.check", files=files)


@tool("Keep a scene's code. Give key to change an existing scene (a built-in one keeps its original, see restore_scene), or id for a new one. Code that fails is not kept.", needs=("files",),
      key=S, id={"type": "string", "description": "for a new scene: small letters, digits, dashes"}, files=FILES)
def save_scene(c, files, key=None, id=None):
    out = do(c, "scene.save", key=key, id=id, files=files)
    out.pop("scenes", None)
    out.pop("look", None)
    return out


@tool("Put a built-in scene back as it came.", needs=("key",), removes=True, key=S)
def restore_scene(c, key):
    do(c, "scene.restore", key=key)
    return {"restored": key}


@tool("Delete one of the user's own scenes.", needs=("key",), removes=True, key=S)
def delete_scene(c, key):
    do(c, "scene.remove", id=key[4:] if key.startswith("lib.") else "")
    return {"removed": key}


# ---------------------------------------------------------------- shows and automation
@tool("Shows (sequences of scenes), schedule entries, triggers (buttons, sensors, MIDI notes) and the boards of live controls.", reads=True)
def get_shows_and_automation(c):
    out = do(c, "show.list")
    out["board"], out["buttons"], out["midi_knobs"] = c.state()["board"], c.state()["pads"], c.state()["midi_cc"]
    return out


@tool("Add or replace a show.", needs=("show",), show={"type": "object", "description": '{"id", "name", "order": "loop"|"shuffle"|"once", "fade": seconds, "steps": [{"scene": key, "secs": 60, '
      '"level": 0..1 or null, "speed": 0..1 or null, "fog": bool, "aim": saved position id, "palette": [colours], "move": sway, "mood": "any"|"calm"|"lively"}]}'})
def save_show(c, show):
    do(c, "show.put", show=show)
    return {"saved": show.get("id")}


@tool("Add or replace a schedule entry or a trigger.", needs=("kind", "entry"), kind={"enum": ["schedule", "trigger"]},
      entry={"type": "object", "description": 'schedule: {"id", "on", "days": [0=Monday..6], "at": "18:30" or "sun": "sunset" with "offset" minutes, "do": ...}. '
             'trigger: {"id", "on", "name", "pin" with "when": "low"|"high", or "note": 0..127, "quiet": seconds, "do": ...}. do: on, off, toggle, scene {"scene"}, show {"show"}, cue {"scene", "secs", "fog"}, fog {"secs"}'})
def save_automation(c, kind, entry):
    do(c, "schedule.put", entry=entry) if kind == "schedule" else do(c, "trigger.put", trigger=entry)
    return {"saved": entry.get("id")}


@tool("Delete a show, a schedule entry or a trigger.", needs=("kind", "id"), removes=True, kind={"enum": ["show", "schedule", "trigger"]}, id=S)
def delete_show_or_automation(c, kind, id):
    do(c, kind + ".remove", id=id)
    return {"removed": id}


@tool("Lay out the pages of live controls the user operates from a phone or a desk. Replaces all pages: get them first.", needs=("pages",), removes=True, pages={"type": "array", "items": {"type": "object"}, "description":
      '[{"id", "name", "items": [{"id", "type", "w": 1..4, "h": 1..4, "name"?, ...}]}]. Types: scene {scene}, show {show}, aim {aim}, pad {pad}, text {name}, play, stage, lights {sel}, color {sel}, level {sel}, xy {sel}, '
      'beam {sel, what: zoom...}, fader {what: master|speed|scene_level|fog_level|knob_a|knob_b|music_depth|music_dyn|music_kick}. sel is a string as elsewhere'})
def save_boards(c, pages):
    do(c, "set", board=pages)
    return {"pages": len(pages)}


# ---------------------------------------------------------------- all of it
@tool("A backup of this controller's setup, for keeping or for another controller. Parts: rig, scenes, shows, plan, board, settings, name.", reads=True, parts={"type": "array", "items": S})
def export_backup(c, parts=None):
    from .controller import Err
    try:
        return c.backup(c._parts(parts))
    except Err as e:
        raise Refused(str(e))


@tool("Use a backup. Replaces the parts named with what the backup holds; undo_import puts things back. With apply false it only says what is in it.", needs=("backup",), removes=True,
      backup={"type": "object"}, parts={"type": "array", "items": S}, apply=B)
def import_backup(c, backup, parts=None, apply=False):
    return do(c, "config.import", text=json.dumps(backup), at=0, parts=parts, apply=apply)


@tool("Put back what was there before the last import_backup.", removes=True)
def undo_import(c):
    do(c, "config.undo")
    return {"done": True}


@tool("Any other command the controller knows, as {\"op\": ..., ...}: see dmxpi://guide/commands. For what no other tool does.", needs=("message",), removes=True, message={"type": "object"})
def command(c, message):
    op = message.get("op")
    if not isinstance(op, str) or any(op == k or op.startswith(k) for k in KEEP_OUT):
        raise Refused("that command is not for AI tools")
    return do(c, **message)


# ---------------------------------------------------------------- reading matter
def guide_scenes():
    from . import guide, scenes
    return guide.markdown() + "\n\nThe class says what it is with name, group (%s) and desc. Read other scenes with get_scene_code to see how they are done." % ", ".join(k for k, _ in scenes.GROUPS)


def guide_commands():
    from . import controller
    rows = []
    for name, fn in sorted(vars(controller.Controller).items()):
        op = name[3:].replace("_", ".", 1) if name.startswith("op_") else None
        if op and not any(op == k or op.startswith(k) for k in KEEP_OUT):
            rows.append("- `%s`: %s" % (op, " ".join((inspect.getdoc(fn) or "").split()) or "no notes"))
    return "# Commands\n\nEach is {\"op\": name, ...}.\n\n" + "\n".join(rows)


def guides():
    from . import profiles, stage
    return {
        "dmxpi://guide/scenes": ("Writing scenes", guide_scenes),
        "dmxpi://guide/fixtures": ("Describing fixtures", lambda: "# Fixture definitions\n\n" + inspect.getdoc(profiles)),
        "dmxpi://guide/room": ("The room, positions and aiming", lambda: "# The room\n\n" + inspect.getdoc(stage)),
        "dmxpi://guide/commands": ("Every command", guide_commands),
    }


# ---------------------------------------------------------------- the protocol
def answer(c, msg):
    """One JSON-RPC message in, the reply out (None for a notification)."""
    if isinstance(msg, list):               # batches were in one early version of the protocol
        out = [x for x in (answer(c, m) for m in msg[:20]) if x]
        return out or None
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "not a JSON-RPC request"}}
    if "id" not in msg:
        return None
    method, p = msg["method"], msg.get("params") if isinstance(msg.get("params"), dict) else {}
    fail = None
    if method == "initialize":
        want = p.get("protocolVersion")
        res = {"protocolVersion": want if want in VERSIONS else VERSIONS[0], "capabilities": {"tools": {}, "resources": {}},
               "serverInfo": {"name": "dmxpi", "title": c.cfg["name"], "version": __version__}, "instructions": ABOUT}
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": [d for _, d in TOOLS.values()]}
    elif method == "tools/call":
        res = call(c, p.get("name"), p.get("arguments") or {})
        if res is None:
            fail = (-32602, "unknown tool")
    elif method == "resources/list":
        res = {"resources": [{"uri": u, "name": n, "mimeType": "text/markdown"} for u, (n, _) in guides().items()]}
    elif method == "resources/templates/list":
        res = {"resourceTemplates": []}
    elif method == "resources/read":
        g = guides().get(p.get("uri"))
        if g:
            res = {"contents": [{"uri": p["uri"], "mimeType": "text/markdown", "text": g[1]()}]}
        else:
            fail = (-32002, "no such resource")
    else:
        fail = (-32601, "unknown method")
    out = {"jsonrpc": "2.0", "id": msg["id"]}
    out.update({"error": {"code": fail[0], "message": fail[1]}} if fail else {"result": res})
    return out


def call(c, name, args):
    if name not in TOOLS or not isinstance(args, dict):
        return None
    fn, d = TOOLS[name]
    known = d["inputSchema"]["properties"]
    try:
        odd = [k for k in args if k not in known]
        if odd:
            raise Refused("%s takes %s, not %s" % (name, ", ".join(known) or "nothing", ", ".join(odd)))
        lacks = [k for k in d["inputSchema"]["required"] if k not in args]
        if lacks:
            raise Refused("%s needs %s" % (name, ", ".join(lacks)))
        got = fn(c, **{k: v for k, v in args.items() if v is not None})
        return {"content": [{"type": "text", "text": json.dumps(got, ensure_ascii=False)}], "isError": False}
    except Refused as e:
        text = str(e)
    except (TypeError, ValueError, AttributeError, KeyError, IndexError) as e:
        text = "that did not make sense: %s" % e
    return {"content": [{"type": "text", "text": text}], "isError": True}
