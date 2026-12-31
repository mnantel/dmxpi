"""Colour Organ: bass in red, mids in green, highs in blue."""
from dmxkit import *


class ColourOrgan(Layers):
    name = "Colour Organ"
    group = "party"
    desc = "bass in red, mids in green, highs in blue"
    heads = part("drop", size=1, every=8, zoom=.3, pattern="change", prism="hits")
    layers = [
        layer("sound", band=1, colors=["#ff0000", "#ff0030"]),
        layer("sound", band=2, colors=["#00ff30"], only="even"),
        layer("sound", band=3, colors=["#0050ff"], only="odd"),
    ]
