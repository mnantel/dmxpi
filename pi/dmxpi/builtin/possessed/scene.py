"""Possessed: violent random colour cuts & blackouts."""
from dmxkit import *


class Possessed(Scene):
    name = "Possessed"
    group = "spooky"
    desc = "violent random colour cuts & blackouts"
    heads = part("strike", size=1, zoom=.2, pattern="change", prism="hits")
    PAL = [RED, TOXIC, PURPLE, scale(WHITE, .8), BLACK, BLACK, BLACK, ORANGE, UVC]

    def setup(self):
        self.cur = [BLACK] * self.n
        self.until = [0.0] * self.n

    def frame(self, t, energy):
        sync = self.rng.random() < .01
        c = self.rng.choice(self.PAL)
        for i in range(self.n):
            if t >= self.until[i] or sync:
                self.cur[i] = c if sync else self.rng.choice(self.PAL)
                self.until[i] = t + self.rng.uniform(.05, .35) * (1.3 - .6 * energy)
        return [(c, None) for c in self.cur]
