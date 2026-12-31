"""Fan: the beams open into a fan and close again, on the bar."""
from dmxkit import *


class Fan(Scene):
    name = "Fan"
    group = "moving"
    desc = "the beams open into a fan and close again, with a new colour each time they meet"
    sliders = {"a": "Width"}

    def setup(self):
        self.h = self.rng.random()

    def frame(self, t, energy):
        p = self.beats(t, .8 + 1.4 * energy) / 8          # there and back in two bars
        wide = .5 - .5 * math.cos(6.283 * p)
        col = hue(self.h + math.floor(p) * .19)
        lone = sum(x.head for x in self.lights) == 1        # nothing to fan out from: it swings out by itself
        out = []
        for light in self.lights:
            side = (1 if int(p) % 2 else -1) if lone and light.head else 2 * light.u - 1
            x = side * wide * min(.6 + self.knobs[0] * .8, 1)
            out.append(look(lerp(col, WHITE, .5 * (1 - wide) ** 4), **light.to(x, .15)))
        return out
