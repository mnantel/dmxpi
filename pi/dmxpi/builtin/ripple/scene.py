"""Ripple: teal to violet, rolling along the lights (made of formulas: share it to see how)."""
from dmxkit import *


class Ripple(Layers):
    name = "Ripple"
    group = "ambient"
    desc = "teal to violet, rolling along the lights (made of formulas: share it to see how)"
    heads = part("sweep", size=.9, rate=.045, zoom=.6, pattern="one")
    sliders = {"a": "Ripples", "b": "Colours"}
    layers = [
        layer("formula", colors=["#00c0a0", "#2040ff", "#9000ff"],
              bright=".25 + .75 * wave(t / 5 - x * (.2 + 1.2 * a))",
              mix="wave(t / 11 + x * b)"),
    ]
