"""Strobe: white strobe; Energy sets the rate."""
from dmxkit import *


class PartyStrobe(Scene):
    name = "Strobe"
    group = "party"
    desc = "white strobe; Energy sets the rate"
    shuffle = False

    def frame(self, t, energy):
        return [(WHITE, STROBE_SLOW + round((STROBE_FAST - STROBE_SLOW) * energy))] * self.n
