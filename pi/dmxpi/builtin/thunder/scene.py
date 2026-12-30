"""Thunderclap: long silence, then a blinding all-par strobe hit."""
from dmxkit import *


class Thunderclap(Scene):
    name = "Thunderclap"
    group = "spooky"
    desc = "long silence, then a blinding all-par strobe hit"
    heads = part("strike", size=.9, zoom=.6)

    def setup(self):
        self.hit = self.rng.uniform(3, 8)

    def frame(self, t, energy):
        dt = t - self.hit
        if dt < 0:
            return [(scale(COLD, .04), None)] * self.n
        if dt < 1.2:
            return [(WHITE, STROBE_FAST)] * self.n
        if dt < 3:
            return [(scale(STORM, (1 - (dt - 1.2) / 1.8) ** 2), None)] * self.n
        self.hit = t + self.rng.uniform(6, 16) / (.6 + energy)
        return [(scale(COLD, .04), None)] * self.n
