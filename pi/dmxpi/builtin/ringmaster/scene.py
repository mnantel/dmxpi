"""Ringmaster: every light on one spot, which walks around the room."""
from dmxkit import *


class Ringmaster(Scene):
    name = "Ringmaster"
    group = "moving"
    desc = "every light on one spot, which walks around the room in warm white"
    sliders = {"a": "Ring"}

    def frame(self, t, energy):
        a = 6.283 * self.clock(t, .03 + .2 * energy)
        out = []
        for light in self.lights:
            room, r = light.room, .1 + .4 * self.knobs[0]
            at = (room["w"] * (.5 + r * math.sin(a)), light.lands, room["d"] * (.55 + .8 * r * math.cos(a)))
            out.append(look(WARM if light.head else scale(EMBER, .3), at=at, zoom=.2))
        return out
