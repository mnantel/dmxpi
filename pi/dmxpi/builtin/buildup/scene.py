"""Build-up: eight bars that wind up: on the beat, then twice, then four times as fast, from blue to white, and drop."""
from dmxkit import *


class BuildUp(Layers):
    name = "Build-up"
    group = "party"
    desc = "eight bars that wind up: on the beat, then twice, then four times as fast, from blue to white, and drop"
    heads = part("eight", size=.7, rate=.12, wind=32, prism="hits")
    layers = [
        layer("formula", colors=["#0020ff", "#00c0ff", "#ffffff"],
              bright="pulse(beat * pick(frac(beat / 32) > .75, 4, pick(frac(beat / 32) > .5, 2, 1)), 4) * (.5 + .5 * frac(beat / 32))",
              mix="frac(beat / 32)"),
    ]
