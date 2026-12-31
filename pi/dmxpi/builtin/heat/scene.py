"""Heat Map: one colour for the room: blue when quiet, through green and gold to red when loud."""
from dmxkit import *


class HeatMap(Layers):
    name = "Heat Map"
    group = "party"
    desc = "one colour for the room: blue when quiet, through green and gold to red when loud"
    heads = part("mix", size=.9, rate=.1, zoom=.5, pattern="change", prism="hits")
    layers = [
        layer("sound", band=0, shift=1, floor=0.3, colors=["#0020ff", "#00c0ff", "#00ff40", "#ffd000", "#ff5000", "#ff0000"]),
    ]
