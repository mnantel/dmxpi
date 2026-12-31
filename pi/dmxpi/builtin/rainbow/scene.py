"""Rainbow: a rainbow rolling across the lights."""
from dmxkit import *


class Rainbow(Scene):
    name = "Rainbow"
    group = "party"
    desc = "a rainbow rolling across the lights"
    heads = part("spiral", size=1, rate=.09, zoom=.4, pattern="one", prism="on")

    def frame(self, t, energy):
        p = self.clock(t, .04 + .5 * energy)
        return [(hue(p + i / max(self.n, 1)), None) for i in range(self.n)]
