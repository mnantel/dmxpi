"""Strobe: white strobe; Energy sets the rate."""
from dmxkit import *


class PartyStrobe(Scene):
    name = "Strobe"
    group = "party"
    desc = "white strobe; Energy sets the rate"
    heads = part("whirl", size=1, rate=.14, zoom=.3, colour=60)
    shuffle = False

    def frame(self, t, energy):
        return [(WHITE, STROBE_SLOW + round((STROBE_FAST - STROBE_SLOW) * energy))] * self.n
