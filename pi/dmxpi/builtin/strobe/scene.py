"""Strobe Panic: random strobe bursts in red & white, with dark pauses."""
from dmxkit import *


class StrobePanic(Scene):
    name = "Strobe Panic"
    group = "spooky"
    desc = "random strobe bursts in red & white, with dark pauses"
    heads = part("strike", size=1, zoom=.3)

    def setup(self):
        self.on, self.next, self.swap = True, self.rng.uniform(2, 4), 0

    def frame(self, t, energy):
        if t >= self.next:
            self.on = not self.on
            self.next = t + (self.rng.uniform(1.5, 4) if self.on else self.rng.uniform(.5, 2.5))
            self.swap = self.rng.randint(0, 1)
        if not self.on:
            return [(scale(RED, .04), None)] * self.n
        sh = 192 + int(10 + 21 * energy)  # fixture random strobe, slow..fast
        return [((RED if (i + self.swap) % 2 else WHITE), sh) for i in range(self.n)]
