"""Sunburst: smouldering orange; the kick drum throws gold."""
from dmxkit import *


class Sunburst(Layers):
    name = "Sunburst"
    group = "party"
    desc = "smouldering orange; the kick drum throws gold"
    heads = part("eight", size=.7, rate=.08, hear="bass", zoom=.5, pattern="one", prism="hits")
    layers = [
        layer("wobble", rate=0.3, colors=[[1, 0.12, 0, 0, 0.3, 0], [0.8, 0, 0, 0, 0.1, 0]], low=0.2, high=0.45),
        layer("sound", band=1, colors=[[1, 0.55, 0.05, 0.25, 1, 0]]),
    ]
