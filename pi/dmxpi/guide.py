"""How to write a scene: one text, shown beside the editor on the page and given to AI tools over MCP.

SECTIONS is a list of {"title", "text", "rows": [[name, what it is]], "code", "for"}; "for" is "layers" or
"scene" for a piece that only fits one kind. tests/test_stage.py runs every example."""
import inspect

from . import moves, parts, scenedata, scenes, stage
from . import kit  # noqa: E402  (after scenedata, which the scenes that come with it need)

MOVE_LINE = '    moves = [move("circle", size=.6, hear="bass")]\n'


def _pattern(k):
    return ", ".join("%s %g to %g" % (n, v[0], v[1]) for n, v in scenedata.PATTERNS[k].items() if v) or "no numbers"


SECTIONS = [
    {"title": "Two kinds of scene", "text": "A Layers scene lists ready-made patterns, and can be given ready-made movement. A Scene works out every light itself, thirty times a second, and can do everything below. "
     "Both start with: from dmxkit import *. A Layers scene can also have a frame() that calls super().frame(t, energy) and changes what comes back."},
    {"title": "Make the heads move, in a Layers scene", "for": "layers", "text": "Add a moves line under layers. Pars keep to the colours. With hear, the movement grows with that part of the sound. Up to four, each may have a group of its own.",
     "code": 'from dmxkit import *\n\n\nclass GlitterMoves(Layers):\n    name = "Glitter moves"\n    group = "moving"\n    desc = "ice blue glitter; the circles grow with the bass"\n    layers = [\n        layer("fade", rate=.05, spread=.4, colors=["#0030ff", "#00b0a0"], level=.5),\n        layer("sound", band=3, colors=["#60b0ff", "#90d0ff"], level=.5),\n    ]\n' + MOVE_LINE + '    beam = {"zoom": .3}\n'},
    {"title": "The movements", "rows": [[k, v] for k, v in moves.KINDS.items()] + [
        ["size", "how far, 0 to 1"], ["rate", "times round a second, 0 to 2; Energy speeds it up"], ["spread", "how far each head lags the one before, 0 to 1"], ["every", "for jump and drop: beats between them"],
        ["hear", '"loudness", "bass", "mids" or "highs"; with jump and drop, it goes on each hit'], ["group", "only the lights in this group"]]},
    {"title": "The same movement in a Scene", "for": "scene", "text": "Make a Mover in setup(), call it once a frame, and give look() what it says for each light.",
     "code": 'from dmxkit import *\n\n\nclass BassFan(Scene):\n    name = "Bass fan"\n    group = "moving"\n    desc = "the heads open out with the bass and flash on each kick"\n\n    def setup(self):\n        self.go = Mover(self, "fan", size=.9, hear="bass")\n        self.flash = 0\n\n    def frame(self, t, energy):\n        aim = self.go(t, energy)\n        self.flash = 1 if self.hit(t, "bass") else self.flash * .88\n        colour = hue(self.clock(t, .03))\n        return [look(scale(colour, .25 + .75 * self.flash), **aim[light.i]) for light in self.lights]\n'},
    {"title": "What heads do in a scene made for pars", "text": "One line gives moving heads a part of their own in any scene that does not aim them: the colours stay the scene's. They move on the same instant as the colours change. The light goes dark while a gobo or colour wheel turns and on every other jump, by itself. "
     "Your own scenes get a part that suits their group; heads = False leaves heads where the user has aimed them. The user can switch it off for a light, scale it, and set limits.",
     "code": 'from dmxkit import *\n\n\nclass RedJump(Layers):\n    name = "Red jump"\n    group = "party"\n    desc = "red and blue on the beat; the heads jump with every eighth change"\n    heads = part("jump", every=8, size=.7, zoom=.4, pattern="change", prism="hits", ring="contrast")\n    layers = [\n        layer("pulse", rate=2, colors=["#ff0000", "#0040ff"]),\n    ]\n',
     "rows": [[k, v] for k, v in parts.KINDS.items()] + [["size spread", "how far, and how far each head lags the one before, 0 to 1"], ["rate", "times round a second, for the smooth ones"], ["every", "for drop: beats between drops; for jump: changes in the scene between jumps"],
        ["pattern", '"none", "one" for the whole scene, or "change" for a new one now and then'], ["prism", '"off", "on", or "hits": in on a kick, then out for a rest'], ["ring", '"same" as the light, or "contrast"'], ["zoom frost", "0 to 1"], ["turn", "0 to 1: the channel that turns the pattern"],
        ["hear", '"bass" and so on: the movement grows with it'], ["level", "brightness next to the other lights, 0 to 1"], ["colour", "seconds a colour wheel stays put at the least"], ["wind", "beats over which it winds up, narrower and faster, before it bursts open"]]},
    {"title": "Aim by hand", "for": "scene", "text": "Each item frame() returns is a colour, or look(colour, ...). What a light does not have is ignored, so one scene works on any rig.", "rows": [
        ["at=(x, y, z)", "point at a spot in the room, in metres: x from the left wall, y up, z from the back wall towards the audience. Right however the light is mounted"],
        ["lean=(x, z)", "lean over, -1 to 1 each: x to the right, z towards the audience. 1 is as far as the light's owner lets it go, so it makes the most of a light on the floor. **light.to(x, z) does this for a light on the floor, and points at that part of the floor for one up high"],
        ["turn= nod=", "degrees away from where the user has aimed it"], ["pan= tilt=", "0 to 1 over the whole travel"], ["**light.spots[...]", 'a saved position: look(RED, **light.spots.get("Drums", {}))']]},
    {"title": "Sound", "for": "scene", "text": "Loudness and the bands need a microphone or line input on the controller, and are there as soon as one is plugged in. The beat and the tempo need Follow the music switched on as well (a MIDI clock or a tapped beat will do). Always have something to show in silence.", "rows": [
        ["self.hear(t, band)", '"loudness", "bass", "mids" or "highs", 0 to 1, smoothed; 0 in silence. A third number is the seconds it takes to fall: self.hear(t, "bass", .8)'], ["self.hit(t, band)", "True on the one frame where a hit lands"],
        ["self.beats(t, rate)", "a rising count of beats, with the music when it is followed, otherwise rate a second. int(b) is the beat, b % 1 how far into it, int(b) % 4 the place in the bar"],
        ["self.now.bpm", "the tempo, or None"], ["self.now.lively", "True, False, or None with no sound"], ["self.sound self.sync", "what those are made from: [loudness, bass, mids, highs], and the music's own beat count; each None when there is none"]]},
    {"title": "What motors can follow", "text": "Colour and brightness can follow every drum hit; a moving head cannot. It needs roughly half a second to a second and a half to cross the room, longer for heavy ones. Let the light do the quick part and the heads the slow one: smooth what drives them (.5 seconds or more), or give them a new place every 2 to 4 beats. The 3D view has no motors to wait for, so it looks quicker than the real thing."},
    {"title": "Beams, wheels and special channels", "for": "scene", "text": "All of these go in look(). In a Layers scene, beam = {...} sets the first two rows for every light.", "rows": [
        ["zoom focus iris frost cto", "0 to 1"], ["gobo gobo2 prism wheel", 'by number, 0 is open, or by name: gobo="Dots"'], ["gobo_rot gobo2_rot prism_rot", "0 to 1; what they mean is up to the light"], ["move_speed", "0 to 1, on a light with a channel for it"],
        ["ring", "the LED ring round the lens of some heads. It follows the light's colour by itself; 0 to 1 is how brightly, and in look() it can have a colour of its own: look(RED, ring=\"#0000ff\")"],
        ["strobe", "the light's own strobe, 0 slow to 1 fast"], ["ch={...}", 'a channel with no job of its own, by name or by its number in the manual: ch={"Function": 200}. It can also hold a reset, so know the light']]},
    {"title": "What a light says about itself", "for": "scene", "text": "for light in self.lights: self.n of them.", "rows": [
        ["i name zone id", "its place from 0, its name, its group"], ["u v w", "where it is, 0 to 1: across, up, forward"], ["lands", "the height for its beams to land at, for at=(x, light.lands, z): the floor for a light up high, the ceiling for one standing on the floor, so that beams stay out of eyes"], ["x y z rot room", "the same in metres, how it is mounted, and the room's w, d and h"], ["head pan tilt spots", "whether it can be aimed, where the user has aimed it, its saved positions"],
        ["type body emits can", "its type, its shape, its colours, and what else it has"], ["beam reach slots channels", "its beam and its turn in degrees, the names on its wheels, its special channels. A par has no gobo, so ask with light.slots.get(\"gobo\", [])"]]},
    {"title": "Fog", "for": "scene", "text": "Fog only comes when Let scenes use the fog machine is on. In either kind of scene, fog = (60, 4) puffs for 4 seconds every 60. In a Scene, self.puff(3, .6) asks for 3 seconds at 60% now, up to 20; the machine then rests at least as long as it ran, and 10 seconds at the least.", "rows": [
        ["self.now.fog", "True when a puff would come"], ["self.now.fogging", "True while a machine runs"]],
     "code": 'from dmxkit import *\n\n\nclass DropFog(Scene):\n    name = "Drop fog"\n    group = "party"\n    desc = "fog and white when the bass comes back after a quiet spell"\n\n    def setup(self):\n        self.quiet = 0\n        self.white = 0\n        self.last = 0\n\n    def frame(self, t, energy):\n        bass = self.hear(t, "bass")\n        if self.hit(t, "bass") and self.quiet > 4:\n            self.puff(3, .8)\n            self.white = 1\n        self.quiet = 0 if bass > .4 else self.quiet + max(t - self.last, 0)\n        self.last = t\n        self.white *= .97\n        return [lerp(scale(DEEP, .2 + .8 * bass), WHITE, self.white) for light in self.lights]\n'},
    {"title": "MIDI", "for": "scene", "text": "Make the class from NoteScene for a scene that notes play: self.glow(energy) gives the notes still glowing, and NoteScene.top([...]) puts several colours together.", "rows": [
        ["self.notes", "notes played lately: (note, velocity, seconds ago, number in the order played), or None"], ["self.now.cc", "knobs that have been turned: self.now.cc.get(21, 0) is 0 to 1"]]},
    {"title": "The time, the user's colours and safety", "for": "scene", "rows": [
        ["self.now.hour", "21.5 is half past nine; also weekday (0 is Monday), sunrise and sunset (or None)"], ["self.now.palette", "colours the user wants everything in; they are applied to your scene anyway"],
        ["self.now.no_strobe no_uv", "the safety settings. They hold whatever a scene does"]]},
    {"title": "Start from another scene", "for": "scene", "text": "self.play(key, t, energy) gives a frame of any built-in scene, to change or to mix.",
     "code": 'from dmxkit import *\n\n\nclass NightAurora(Scene):\n    name = "Night aurora"\n    group = "ambient"\n    desc = "Aurora, turning to embers as the music gets loud"\n\n    def frame(self, t, energy):\n        calm = self.play("aurora", t, energy)\n        hot = self.play("embers", t, energy)\n        return mix(calm, hot, self.hear(t, "loudness", 2))\n'},
    {"title": "Time, sliders and chance", "for": "scene", "rows": [
        ["t, energy", "seconds since it began, and the Energy slider, 0 to 1"], ["self.clock(t, rate)", "runs smoothly however rate changes: once a frame"], ['sliders = {"a": "Width"}', "a slider on Live, also for a MIDI knob; self.knobs[0] is a, self.knobs[1] is b"],
        ["self.rng.random()", "chance"], ["Wobble(self.rng, .3)", "made in setup(): smooth random movement, -1 to 1, when called with t"]]},
    {"title": "Colours", "rows": [
        ['rgb("#ff8800")', "as a colour; plain \"#ff8800\" will do where nothing is worked out with it"], ["six numbers", "red, green, blue, lime, amber, UV, each 0 to 1. A light without one of them gets the nearest it can do"], ["hue(h, s, v)", "the colour wheel, h from 0 to 1"],
        ["scale add lerp palette", "scale(c, .5) dims, add(a, b), lerp(a, b, .5) blends, palette([a, b, c], x) slides along a list"], ["mix(one, two, k)", "blends two whole frames"],
        ["names", " ".join(n for n in kit.__all__ if n.isupper() and not n.startswith("STROBE"))]]},
    {"title": "The patterns for layers", "for": "layers", "text": 'layer("pulse", colors=["#ff0000"], rate=2). Every one takes colors, level, and only ("odd", "even", "first", "second") or group.', "rows": [[k, _pattern(k)] for k in scenedata.PATTERNS]},
    {"title": "Files, limits and what stays outside", "text": "Up to 8 files, 48 KB together: put helpers in helpers.py and write from .helpers import thing; FILES[\"notes.txt\"] is the text of a file. The standard library, math and random are there. "
     "Print shows below the editor. A scene has no network, no disk and little memory, and one that hangs is stopped. shuffle = False keeps it out of the shuffle. "
     "A scene decides what lights and fog do while it plays. What plays when is not its business: that is for shows, the schedule, triggers and buttons."},
]


def markdown():
    """All of it as one page, for AI tools."""
    out = ["# Writing a scene"]
    for s in SECTIONS:
        out.append("## " + s["title"])
        if s.get("text"):
            out.append(s["text"])
        if s.get("rows"):
            out.append("\n".join("- `%s`: %s" % tuple(r) for r in s["rows"]))
        if s.get("code"):
            out.append("```python\n%s```" % s["code"])
    return "\n\n".join(out + ["# Reference", "Names in dmxkit: " + ", ".join(kit.__all__), "## look()", inspect.getdoc(scenes.look), "## A light", inspect.getdoc(stage.Light),
                              "## self.now", inspect.getdoc(scenes.Now), "## Layers scenes", inspect.getdoc(scenedata.Layers), inspect.getdoc(scenedata), "## Movement", inspect.getdoc(moves)])
