"""Dead Air: near darkness; a dying bulb sputters now and then."""
from dmxkit import *


class DeadAir(Scene):
    name = "Dead Air"
    group = "spooky"
    desc = "near darkness; a dying bulb sputters now and then"
    heads = part("creep", size=.85, zoom=.2, level=.7)

    def setup(self):
        self.next = self.rng.uniform(2, 6)
        self.flick = []  # (par, start, end, level)

    def frame(self, t, energy):
        if t >= self.next:
            p, s = self.rng.randrange(self.n), t
            for _ in range(self.rng.randint(3, 9)):
                d = self.rng.uniform(.03, .18)
                self.flick.append((p, s, s + d, self.rng.uniform(.25, .9)))
                s += d + self.rng.uniform(.04, .4)
            self.next = s + self.rng.uniform(4, 12)
        self.flick = [f for f in self.flick if f[2] > t]
        lv = [0.0] * self.n
        for p, s, e, l in self.flick:
            if s <= t < e:
                lv[p] = l
        return [(add(scale(WARM, lv[i]), scale(UVC, .03)), None) for i in range(self.n)]
