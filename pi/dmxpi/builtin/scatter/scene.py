"""Scatter: a different handful of lights in different colours on every beat."""
from dmxkit import *


class Scatter(Layers):
    name = "Scatter"
    group = "party"
    desc = "a different handful of lights in different colours on every beat"
    heads = part("jump", every=8, size=1, zoom=.25, pattern="change", ring="contrast")
    layers = [
        layer("formula", wheel=1, colors=["#ffffff"],
              bright="step(.45, rand(floor(beat) * 7 + i)) * pulse(beat, 2.5)",
              mix="rand(floor(beat) * 13 + i * 3)"),
    ]
