"""Switchback: a new pattern and colour every bar: a sweep, then alternating lights, then all together."""
from dmxkit import *


class Switchback(Layers):
    name = "Switchback"
    group = "party"
    desc = "a new pattern and colour every bar: a sweep, then alternating lights, then all together"
    heads = part("mix", size=1, rate=.12, zoom=.35, pattern="change", prism="hits")
    layers = [
        layer("formula", wheel=1, colors=["#ffffff"],
              bright="pick(rand(floor(beat / 4)) < .34, pulse(beat * 2 - x * 2, 5), pick(rand(floor(beat / 4)) < .67, (frac((i + floor(beat)) / 2) < .5) * pulse(beat, 3), pulse(beat, 4)))",
              mix="rand(floor(beat / 4) + 50) + x * .15"),
    ]
