"""Disco: every light snaps to a new colour on the beat."""
from dmxkit import *


class Disco(Scene):
    name = "Disco"
    group = "party"
    desc = "every light snaps to a new colour on the beat"
    heads = part("jump", every=8, size=.7, zoom=.5, pattern="change", prism="hits", ring="contrast")

    def setup(self):
        self.beat = -1
        self.cols = [BLACK] * self.n

    def frame(self, t, energy):
        b = int(self.beats(t, (85 + 75 * energy) / 60))
        if b != self.beat:
            self.beat = b
            base = self.rng.random()
            self.cols = [hue(base + self.rng.choice([0, .08, .33, .5, .66])) for _ in range(self.n)]
        return [(c, None) for c in self.cols]
