"""Sky wave: beams rise over the audience one after another, like a wave."""
from dmxkit import *


class SkyWave(Scene):
    name = "Sky wave"
    group = "moving"
    desc = "beams rise from the floor to over your head one after another, like a wave along the rig"
    sliders = {"a": "Length"}

    def frame(self, t, energy):
        p = self.clock(t, .06 + .2 * energy)
        out = []
        for light in self.lights:
            up = .5 + .5 * math.sin(6.283 * (p - light.u * (.3 + self.knobs[0])))
            room = light.room
            out.append(look(scale(palette([TEAL, rgb("#2040ff"), VIOLET], p * .3 + up), .3 + .7 * up),
                            at=(light.x, room["h"], room["d"] * (1 - .8 * up)) if light.lands else (light.x, room["h"] * 1.2 * up, room["d"] * .95)))
        return out
