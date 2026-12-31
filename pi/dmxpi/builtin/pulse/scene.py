"""Pulse: all lights thump together, changing colour each beat."""
from dmxkit import *


class Pulse(Scene):
    name = "Pulse"
    group = "party"
    desc = "all lights thump together, changing colour each beat"
    heads = part("drop", size=1, every=4, zoom=.35, pattern="change", ring="contrast")

    def setup(self):
        self.h = self.rng.random()

    def frame(self, t, energy):
        p = self.beats(t, (70 + 70 * energy) / 60)
        h = self.h + int(p) * .13
        return [(scale(hue(h), .12 + .88 * math.exp(-(p % 1) * 3.5)), None)] * self.n
