"""Witch's Brew: toxic green & purple bubbling."""
from dmxkit import *


class Brew(Scene):
    name = "Witch's Brew"
    group = "spooky"
    desc = "toxic green & purple bubbling"
    heads = part("spiral", size=.8, rate=.05, zoom=.7, pattern="one", level=.8)

    def setup(self):
        self.w = [Wobble(self.rng, 2.5) for _ in range(self.n)]
        self.pops = [0.0] * self.n

    def frame(self, t, energy):
        res = []
        for i in range(self.n):
            if self.rng.random() < .004 + .006 * energy:
                self.pops[i] = t
            pop = math.exp(-(t - self.pops[i]) * 6) if self.pops[i] else 0
            mix = .5 + .5 * math.sin(6.283 * t / 7 + i * 1.6)
            res.append((add(scale(lerp(TOXIC, PURPLE, mix), .5 + .25 * self.w[i](t)), scale(TOXIC, pop)), None))
        return res
