"""Pumpkin Chase: orange runner over a purple glow."""
from dmxkit import *


class PumpkinChase(Scene):
    name = "Pumpkin Chase"
    group = "spooky"
    desc = "orange runner over a purple glow"
    heads = part("whirl", size=.95, rate=.09, zoom=.3, level=.8)

    def setup(self):
        self.dir, self.pos, self.last = 1, 0.0, None

    def frame(self, t, energy):
        dt = 0 if self.last is None else t - self.last
        self.last = t
        step = .7 - .45 * energy
        before = int(self.pos)
        self.pos += self.dir * dt / step
        if int(self.pos) != before and self.rng.random() < .08:
            self.dir *= -1
        res = []
        for i in range(self.n):
            d = (i - self.pos) % self.n
            d = min(d, self.n - d)
            res.append((lerp(scale(PURPLE, .25), ORANGE, max(0.0, 1 - d * .9)), None))
        return res
