"""Ghost Drift: pale apparitions fade in and out of darkness."""
from dmxkit import *


class Ghosts(Scene):
    name = "Ghost Drift"
    group = "spooky"
    desc = "pale apparitions fade in and out of darkness"
    heads = part("creep", size=.95, zoom=.6, level=.6)

    def setup(self):
        self.ev = [None] * self.n  # (start, rise, hold, fall)
        self.next = [self.rng.uniform(0, 6) for _ in range(self.n)]
        self.w = [Wobble(self.rng, 1.5) for _ in range(self.n)]

    def frame(self, t, energy):
        res = []
        for i in range(self.n):
            lvl = 0.0
            e = self.ev[i]
            if e is None and t >= self.next[i] and sum(x is not None for x in self.ev) < 2:
                e = self.ev[i] = (t, self.rng.uniform(1.5, 4), self.rng.uniform(.5, 3), self.rng.uniform(1, 3))
            if e:
                s, r, h, f = e
                dt = t - s
                lvl = dt / r if dt < r else 1 if dt < r + h else 1 - (dt - r - h) / f
                if dt > r + h + f:
                    self.ev[i], lvl = None, 0
                    self.next[i] = t + self.rng.uniform(2, 10)
            res.append((add(scale(GHOST, max(0, lvl) * (.75 + .25 * self.w[i](t))), scale(UVC, .04)), None))
        return res
