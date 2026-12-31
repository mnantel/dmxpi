"""Ballyhoo: every head swings in big circles, out of step with its neighbours."""
from dmxkit import *


class Ballyhoo(Scene):
    name = "Ballyhoo"
    group = "moving"
    desc = "every head swings in big circles, out of step with its neighbours, changing colour as it goes"
    sliders = {"a": "Size", "b": "Out of step"}

    def frame(self, t, energy):
        p = self.clock(t, .1 + .2 * energy)
        size, apart = .5 + .5 * self.knobs[0] ** .5, self.knobs[1]
        out = []
        for light in self.lights:
            a = 6.283 * (p + light.i * apart / 2)
            way, far = 2.7 * math.sin(a), size * (.75 + .25 * math.cos(1.7 * a))      # round one way and back, dipping as it goes
            out.append(look(hue(p * .15 + light.u * .5), **light.to(far * math.sin(way), far * math.cos(way))))
        return out
