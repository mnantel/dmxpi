"""Riot: red, blue and white cutting at random on the beat, with a glint on the cymbals."""
from dmxkit import *


class Riot(Layers):
    name = "Riot"
    group = "party"
    desc = "red, blue and white cutting at random on the beat, with a glint on the cymbals"
    layers = [
        layer("snap", rate=2, colors=["#ff0000", "#0030ff", "#ffffff", "#000000", "#000000", "#ff0000"]),
        layer("sound", band=3, colors=["#ffffff"], level=0.25),
    ]
