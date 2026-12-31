"""Neon Pulse: pink, cyan, lime and yellow thumping along the lights on the beat."""
from dmxkit import *


class NeonPulse(Layers):
    name = "Neon Pulse"
    group = "party"
    desc = "pink, cyan, lime and yellow thumping along the lights on the beat"
    heads = part("jump", every=8, size=.95, zoom=.35, pattern="change", ring="contrast")
    layers = [
        layer("pulse", rate=2, spread=0.25, floor=0.06, decay=3, colors=["#ff00a0", "#00e0ff", [0.3, 1, 0, 1, 0, 0], "#ffe000"]),
    ]
