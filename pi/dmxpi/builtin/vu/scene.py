"""Level Meter: the lights fill up with the volume."""
from dmxkit import *


class LevelMeter(Layers):
    name = "Level Meter"
    group = "party"
    desc = "the lights fill up with the volume"
    heads = part("nod", size=1, rate=.12, hear="loudness", zoom=.3, prism="hits")
    layers = [
        layer("sound", band=0, spread=1, colors=["#00ff20", "#00ff20", "#ffb000", "#ff0000"]),
    ]
