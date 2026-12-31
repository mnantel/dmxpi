"""Crossfire: the beams cross on the beat, snapping from one spot to the next."""
from dmxkit import *


class Crossfire(Scene):
    name = "Crossfire"
    group = "moving"
    desc = "the beams cross on the bar, snapping from one spot to the next in two colours"
    PAIRS = [(RED, WHITE), (rgb("#0050ff"), rgb("#ff7000")), (rgb("#ff00a0"), rgb("#00e0ff")), (rgb("#60ff00"), PURPLE)]

    def frame(self, t, energy):
        b = self.beats(t, 1.4 + energy)
        step, bar = int(b / 4), int(b / 16)
        out = []
        for light in self.lights:
            k = (light.i + step) % 4
            side = 1 if light.u >= .5 else -1
            x, z = side * (-1 if k % 2 else 1) * (1, .8, .55, .9)[k], (.2, -.6, .8, .4)[k]      # across to the other side, or out on its own
            far = max(1, math.hypot(x, z))
            col = self.PAIRS[bar % len(self.PAIRS)][light.i % 2]
            out.append(look(scale(col, .35 + .65 * math.exp(-(b % 1) * 2)), gobo=1 + bar % 5 if energy > .6 else 0, **light.to(x / far, z / far)))
        return out
