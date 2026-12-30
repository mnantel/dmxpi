"""Lightning Storm: cold dark sky ripped by lightning strikes."""
from dmxkit import *


class Lightning(Scene):
    name = "Lightning Storm"
    group = "spooky"
    desc = "cold dark sky ripped by lightning strikes"
    heads = part("strike", size=.9, zoom=.4)

    def setup(self):
        self.w = [Wobble(self.rng, .3) for _ in range(self.n)]
        self.next = self.rng.uniform(1, 4)
        self.fl = []  # (par, start, end, level)

    def frame(self, t, energy):
        if t >= self.next:
            pars = self.rng.sample(range(self.n), self.rng.randint(1, self.n))
            s = t
            for _ in range(self.rng.randint(2, 5)):
                d = self.rng.uniform(.03, .09)
                for p in pars:
                    self.fl.append((p, s, s + d, 1.0))
                s += d + self.rng.uniform(.04, .16)
            self.next = s + self.rng.uniform(2, 10) / (.5 + energy)
        self.fl = [f for f in self.fl if f[2] > t]
        lv = [0.0] * self.n
        for p, s, e, l in self.fl:
            if s <= t < e:
                lv[p] = l
        return [(add(scale(COLD, .1 + .06 * self.w[i](t)), scale(STORM, lv[i])), None) for i in range(self.n)]
