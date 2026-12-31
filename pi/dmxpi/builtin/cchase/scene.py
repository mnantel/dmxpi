"""Chase: a bright runner over a contrasting wash."""
from dmxkit import *


class ColorChase(Scene):
    name = "Chase"
    group = "party"
    desc = "a bright runner over a contrasting wash"
    heads = part("whirl", size=.95, rate=.12, zoom=.25, ring="contrast")

    def frame(self, t, energy):
        pos = self.clock(t, 1.2 + 4 * energy)
        h = t * .02
        res = []
        for i in range(self.n):
            d = (i - pos) % self.n
            d = min(d, self.n - d)
            res.append((lerp(scale(hue(h + .5), .2), hue(h), max(0.0, 1 - d * .9)), None))
        return res
