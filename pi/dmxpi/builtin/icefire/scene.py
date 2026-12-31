"""Ice and Fire: bass burns orange on one side; cymbals and voices freeze the other."""
from dmxkit import *


class IceAndFire(Layers):
    name = "Ice and Fire"
    group = "party"
    desc = "bass burns orange on one side; cymbals and voices freeze the other"
    heads = part("whip", size=1, rate=.12, zoom=.35, prism="hits", ring="contrast")
    layers = [
        layer("sound", band=1, colors=[[1, 0.15, 0, 0, 0.5, 0]], only="first", floor=0.08),
        layer("sound", band=3, colors=["#30b0ff", "#b0f0ff"], only="second", floor=0.08),
    ]
