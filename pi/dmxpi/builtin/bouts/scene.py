"""Strobe Bouts: bursts of fast white + UV strobe on random pars."""
from dmxkit import *


class StrobeBouts(Scene):
    name = "Strobe Bouts"
    group = "spooky"
    desc = "bursts of fast white + UV strobe on random pars"
    heads = part("strike", size=1, zoom=.3, colour=60)

    def setup(self):
        self.until = [0.0] * self.n   # per par: bout end time
        self.next = 0.3

    def frame(self, t, energy):
        if t >= self.next:
            k = self.rng.choices([1, 2, 3, self.n], weights=[4, 3, 2, 1])[0]
            dur = self.rng.uniform(.4, 2.5)
            for p in self.rng.sample(range(self.n), min(k, self.n)):
                self.until[p] = max(self.until[p], t + dur)
            # next bout: sometimes overlapping, sometimes after a dark pause
            self.next = t + (self.rng.uniform(.2, dur) if self.rng.random() < .35
                             else dur + self.rng.uniform(.3, 2.5) * (1.3 - .6 * energy))
        return [((WHITE_UV, STROBE_FAST) if t < self.until[i] else (scale(UVC, .05), None)) for i in range(self.n)]
