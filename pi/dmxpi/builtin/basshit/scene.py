"""Bass Hit: a deep violet glow that flashes magenta with the kick drum."""
from dmxkit import *


class BassHit(Layers):
    name = "Bass Hit"
    group = "party"
    desc = "a deep violet glow that flashes magenta with the kick drum"
    heads = part("sweep", size=.8, rate=.12, hear="bass", zoom=.4, prism="hits", ring="contrast")
    layers = [
        layer("solid", colors=[[0.25, 0, 0.6, 0, 0, 0.6]], level=0.35),
        layer("sound", band=1, colors=[[1, 0.1, 0.85, 0, 0, 0.5]]),
    ]
