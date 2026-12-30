"""Ballyhoo: every head swings in big circles, out of step with its neighbours."""
from dmxkit import *


class Ballyhoo(Scene):
    name = "Ballyhoo"
    group = "moving"
    desc = "every head swings in big circles, out of step with its neighbours, changing colour as it goes"
    sliders = {"a": "Size", "b": "Out of step"}

    def frame(self, t, energy):
        p = self.clock(t, .08 + .2 * energy)
        size, apart = 15 + 45 * self.knobs[0], self.knobs[1]
        out = []
        for light in self.lights:
            a = 6.283 * (p + light.i * apart / 2)
            out.append(look(hue(p * .15 + light.u * .5), turn=1.5 * size * math.sin(a), nod=size * math.cos(a)))
        return out
