"""Blitz: all pars strobing white + UV at full speed."""
from dmxkit import *


class Blitz(Scene):
    name = "Blitz"
    group = "spooky"
    desc = "all pars strobing white + UV at full speed"
    heads = part("whirl", size=1, rate=.16, zoom=.2, colour=60)
    shuffle = False

    def frame(self, t, energy):
        return [(WHITE_UV, STROBE_FAST)] * self.n
