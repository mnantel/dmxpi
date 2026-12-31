"""Ringmaster: every light on one spot, which walks around the room."""
from dmxkit import *


class Ringmaster(Scene):
    name = "Ringmaster"
    group = "moving"
    desc = "every light on one spot, which walks around the room in warm white"
    sliders = {"a": "Ring"}

    def frame(self, t, energy):
        a = 6.283 * self.clock(t, .05 + .2 * energy)
        out = []
        for light in self.lights:
            r = (.35 + .65 * self.knobs[0] ** .5) * (.8 + .2 * math.sin(a * .7))       # the ring breathes as it walks
            out.append(look(WARM if light.head else scale(EMBER, .3), zoom=.2, **light.to(r * math.sin(a), r * math.cos(a))))
        return out
