"""Searchlight: slow white beams roaming the room, each on a path of its own."""
from dmxkit import *


class Searchlight(Scene):
    name = "Searchlight"
    group = "moving"
    desc = "slow white beams roaming the room, each on a path of its own"
    sliders = {"a": "Beam"}

    def setup(self):
        self.x = [Wobble(self.rng, .12) for _ in range(self.n)]
        self.z = [Wobble(self.rng, .1) for _ in range(self.n)]

    def frame(self, t, energy):
        p = self.clock(t, .8 + 1.8 * energy)
        out = []
        for i, light in enumerate(self.lights):
            x, z = 1.6 * self.x[i](p), 1.6 * self.z[i](p)
            k = max(1, math.hypot(x, z))
            out.append(look(WHITE if light.head else scale(DEEP, .25), zoom=self.knobs[0] * .6, **light.to(x / k, z / k)))
        return out
