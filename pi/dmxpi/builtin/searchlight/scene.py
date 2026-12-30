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
        p = self.clock(t, .4 + 1.4 * energy)
        out = []
        for i, light in enumerate(self.lights):
            room = light.room
            at = (room["w"] * (.5 + .55 * self.x[i](p)), light.lands, room["d"] * (.55 + .5 * self.z[i](p)))
            out.append(look(WHITE if light.head else scale(DEEP, .25), at=at, zoom=self.knobs[0] * .6))
        return out
