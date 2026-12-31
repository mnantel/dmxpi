"""Embers: smouldering orange flicker."""
from dmxkit import *


class Embers(Scene):
    name = "Embers"
    group = "spooky"
    desc = "smouldering orange flicker"
    heads = part("creep", size=.8, zoom=.7, level=.5)

    def setup(self):
        self.w = [(Wobble(self.rng, .7), Wobble(self.rng, 3.5)) for _ in range(self.n)]

    def frame(self, t, energy):
        out = []
        for slow, fast in self.w:
            lvl = .45 + .3 * slow(t) + .18 * fast(t)
            out.append((scale(lerp(EMBER, ORANGE, .5 + .5 * slow(t * .7)), lvl), None))
        return out
