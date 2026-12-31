"""Offbeat: gold on the beat, violet in between, on alternate lights."""
from dmxkit import *


class Offbeat(Layers):
    name = "Offbeat"
    group = "party"
    desc = "gold on the beat, violet in between, on alternate lights"
    heads = part("whip", size=.95, rate=.13, zoom=.3, pattern="one")
    layers = [
        layer("pulse", rate=2, spread=0.5, floor=0.04, decay=4.5, colors=[[1, 0.6, 0, 0, 1, 0]], only="odd"),
        layer("pulse", rate=2, spread=0.5, floor=0.04, decay=4.5, colors=["#7000ff"], only="even"),
    ]
