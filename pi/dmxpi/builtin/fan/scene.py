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
            room, side = light.room, 1 if lone and light.head else 2 * light.u - 1
            x = room["w"] * (.5 + side * wide * (.4 + self.knobs[0] * 1.6))
            out.append(look(lerp(col, WHITE, .5 * (1 - wide) ** 4), at=(x, light.lands, room["d"] * .65)))
        return out
