"""Blitz: all pars strobing white + UV at full speed."""
from dmxkit import *


class Blitz(Scene):
    name = "Blitz"
    group = "spooky"
    desc = "all pars strobing white + UV at full speed"
    shuffle = False

    def frame(self, t, energy):
        return [(WHITE_UV, STROBE_FAST)] * self.n
