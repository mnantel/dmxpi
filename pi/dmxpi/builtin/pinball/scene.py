"""Pinball: one light fires on each beat, another on the half beat, never where you expect."""
from dmxkit import *


class Pinball(Layers):
    name = "Pinball"
    group = "party"
    desc = "one light fires on each beat, another on the half beat, never where you expect"
    heads = part("jump", every=12, size=.9, zoom=.25, pattern="change", ring="contrast")
    layers = [
        layer("formula", colors=["#ff0080", "#ffd000"],
              bright="pulse(beat, 3) * (i == floor(rand(floor(beat)) * n))",
              mix="rand(floor(beat) + 9)"),
        layer("formula", colors=["#00e0ff", "#4000ff"],
              bright="pulse(beat * 2, 5) * (i == floor(rand(floor(beat * 2) + 77) * n)) * .8",
              mix="rand(floor(beat * 2) + 5)"),
        layer("solid", colors=["#10002a"], level=0.5),
    ]
