"""Huddle: the heads drift about in small groups of colour, then all look the same way at once."""
from dmxkit import *


class Huddle(Scene):
    name = "Huddle"
    group = "moving"
    desc = "the heads wander on their own like curious birds, then all look at the same thing at once"
    shuffle = True

    def setup(self):
        self.next, self.spot, self.until = self.rng.uniform(3, 6), None, 0
        self.a = [Wobble(self.rng, .25) for _ in range(self.n)]
        self.b = [Wobble(self.rng, .2) for _ in range(self.n)]

    def frame(self, t, energy):
        if t > self.next:                                  # something has caught their eye
            way = self.rng.uniform(0, 6.283)
            self.spot, self.until = (.95 * math.cos(way), .95 * math.sin(way)), t + self.rng.uniform(1.5, 3)
            self.next = self.until + self.rng.uniform(3, 9) / (.5 + energy)
        out = []
        for i, light in enumerate(self.lights):
            if t < self.until:
                out.append(look(rgb("#fff0c0"), zoom=.1, **light.to(*self.spot)))
            else:
                out.append(look(scale(palette([TOXIC, PURPLE, ORANGE], light.i * .37 + t * .03), .6),
                                zoom=.7, **light.to(1.1 * self.a[i](t), 1.1 * self.b[i](t))))
        return out
