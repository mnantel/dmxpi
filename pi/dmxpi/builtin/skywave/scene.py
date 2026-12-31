"""Sky wave: beams rise over the audience one after another, like a wave."""
from dmxkit import *


class SkyWave(Scene):
    name = "Sky wave"
    group = "moving"
    desc = "beams rise from the floor to over your head one after another, like a wave along the rig"
    sliders = {"a": "Length"}

    def frame(self, t, energy):
        p = self.clock(t, .08 + .2 * energy)
        out = []
        for light in self.lights:
            turn = 2.2 * math.sin(p * 1.9)                      # each wave comes from another side
            low = .5 + .5 * math.sin(6.283 * (p - light.u * (.3 + self.knobs[0])))
            up = 1 - low
            out.append(look(scale(palette([TEAL, rgb("#2040ff"), VIOLET], p * .3 + up), .3 + .7 * up),
                            **light.to(low * math.sin(turn), low * math.cos(turn))))
        return out
