"""Ocean: deep blue and teal swells."""
from dmxkit import *


class Ocean(Scene):
    name = "Ocean"
    group = "ambient"
    desc = "deep blue and teal swells"
    heads = part("eight", size=.8, rate=.04, zoom=.85, pattern="one")

    def setup(self):
        self.w = [Wobble(self.rng, .1) for _ in range(self.n)]
        self.l = [Wobble(self.rng, .25) for _ in range(self.n)]

    def frame(self, t, energy):
        p = self.clock(t, .5 + 1.5 * energy)
        return [(scale(lerp(DEEP, TEAL, .5 + .5 * self.w[i](p)), .65 + .3 * self.l[i](p)), None) for i in range(self.n)]
