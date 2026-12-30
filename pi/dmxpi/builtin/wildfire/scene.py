"""Wildfire: the two halves of the rig trade blows on the beat, in a new colour every bar; a harder kick hits brighter."""
from dmxkit import *


class Wildfire(Layers):
    name = "Wildfire"
    group = "party"
    desc = "the two halves of the rig trade blows on the beat, in a new colour every bar; a harder kick hits brighter"
    layers = [
        layer("formula", wheel=1, colors=["#ffffff"],
              bright="pulse(beat, 4) * (.55 + .45 * bass) * ((x < .5) == (frac(floor(beat) / 2) < .5))",
              mix="frac(floor(beat / 4) * .37)"),
    ]
