"""Aurora: green, teal and violet curtains."""
from dmxkit import *


class Aurora(Scene):
    name = "Aurora"
    group = "ambient"
    desc = "green, teal and violet curtains"
    heads = part("sweep", size=.9, rate=.035, zoom=1, pattern="one")
    PAL = [(0, 1, .25, .5, 0, 0), TEAL, (.25, 0, .8, 0, 0, .8), (0, .5, 1, 0, 0, .3)]

    def setup(self):
        self.w = [Wobble(self.rng, .18) for _ in range(self.n)]

    def frame(self, t, energy):
        p = self.clock(t, .4 + 1.6 * energy)
        return [(scale(palette(self.PAL, p * .12 + i * .6 + self.w[i](p)), .7 + .3 * self.w[i](p * 1.7)), None)
                for i in range(self.n)]
