"""Graveyard Fog: dim sickly green & cold blue drifting."""
from dmxkit import *


class Fog(Scene):
    name = "Graveyard Fog"
    group = "spooky"
    desc = "dim sickly green & cold blue drifting"

    def setup(self):
        self.w = [Wobble(self.rng, .08) for _ in range(self.n)]
        self.l = [Wobble(self.rng, .2) for _ in range(self.n)]

    def frame(self, t, energy):
        return [(scale(lerp(SICK, COLD, .5 + .5 * self.w[i](t)), .18 + .14 * self.l[i](t)), None) for i in range(self.n)]
