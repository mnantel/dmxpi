"""Blood Drip: red slowly fills each par... then drops away."""
from dmxkit import *


class BloodDrip(Scene):
    name = "Blood Drip"
    group = "spooky"
    desc = "red slowly fills each par... then drops away"
    heads = part("drop", size=1, every=8, zoom=.25, level=.8)

    def setup(self):
        self.ph = [(self.rng.uniform(-3, 0), self.rng.uniform(2, 5)) for _ in range(self.n)]

    def frame(self, t, energy):
        res = []
        for i in range(self.n):
            s, fill = self.ph[i]
            dt = t - s
            if dt < 0:
                lvl = 0
            elif dt < fill:
                lvl = (dt / fill) ** 2.2
            elif dt < fill + .25:
                lvl = 1
            else:
                lvl = 0
                self.ph[i] = (t + self.rng.uniform(.3, 2.5), self.rng.uniform(2, 5) * (1.2 - .5 * energy))
            res.append((scale(BLOOD, lvl), None))
        return res
