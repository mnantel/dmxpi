"""Canopy: greens drifting like leaves; the melody lets the sun through."""
from dmxkit import *


class Canopy(Layers):
    name = "Canopy"
    group = "ambient"
    desc = "greens drifting like leaves; the melody lets the sun through"
    heads = part("eight", size=.7, rate=.035, zoom=.9, pattern="one")
    layers = [
        layer("fade", rate=0.04, spread=0.3, colors=["#00a020", [0.1, 0.6, 0, 0.8, 0, 0], "#00806a"], level=0.45),
        layer("sound", band=2, colors=[[0.8, 1, 0, 0.6, 0.7, 0], [1, 0.8, 0.1, 0.2, 0.8, 0]], level=0.8),
    ]
