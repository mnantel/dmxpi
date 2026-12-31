"""Beat Runner: a lime runner steps along a deep blue rig, one light a beat."""
from dmxkit import *


class BeatRunner(Layers):
    name = "Beat Runner"
    group = "party"
    desc = "a lime runner steps along a deep blue rig, one light a beat"
    heads = part("whirl", size=1, rate=.13, zoom=.2, ring="contrast")
    layers = [
        layer("chase", rate=2, beat=1, width=1.3, colors=[[0.2, 1, 0, 1, 0, 0], "#0008a0"]),
        layer("sound", band=1, colors=["#2040ff"], level=0.35),
    ]
