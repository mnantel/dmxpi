"""Shimmer: cool wash; cymbals and voices make it glitter in ice blue."""
from dmxkit import *


class Shimmer(Layers):
    name = "Shimmer"
    group = "ambient"
    desc = "cool wash; cymbals and voices make it glitter in ice blue"
    heads = part("spiral", size=.8, rate=.035, zoom=.6, pattern="one", prism="on")
    layers = [
        layer("fade", rate=0.05, spread=0.4, colors=["#0030ff", "#00b0a0", "#5000c0"], level=0.5),
        layer("sound", band=3, colors=["#60b0ff", "#90d0ff"], level=0.5),
    ]
