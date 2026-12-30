"""Sunset: orange, pink and purple washing across."""
from dmxkit import *


class Sunset(Scene):
    name = "Sunset"
    group = "ambient"
    desc = "orange, pink and purple washing across"
    heads = part("eight", size=.35, rate=.02, zoom=.9, pattern="one")
    PAL = [ORANGE, PINK, (.6, 0, .9, 0, 0, .4), (1, .35, 0, 0, 1, 0)]

    def frame(self, t, energy):
        p = self.clock(t, .04 + .2 * energy)
        return [(palette(self.PAL, p + i * .45), None) for i in range(self.n)]
