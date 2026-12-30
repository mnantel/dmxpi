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
            room, k = light.room, (light.i + step) % 4
            x = (1 - light.u) if k % 2 else light.u            # across to the other side, or straight ahead
            at = (room["w"] * x, light.lands if k < 3 or light.lands else room["h"] * .7, room["d"] * (.35 + .2 * k))
            col = self.PAIRS[bar % len(self.PAIRS)][light.i % 2]
            out.append(look(scale(col, .35 + .65 * math.exp(-(b % 1) * 2)), at=at, gobo=1 + bar % 5 if energy > .6 else 0))
        return out
