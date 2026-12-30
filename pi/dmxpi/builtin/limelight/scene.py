"""Limelight: plain warm white that swells with the music: for a band, not a party."""
from dmxkit import *


class Limelight(Layers):
    name = "Limelight"
    group = "ambient"
    desc = "plain warm white that swells with the music: for a band, not a party"
    layers = [
        layer("sound", band=0, floor=0.35, colors=[[1, 0.62, 0.28, 0, 0.7, 0]]),
    ]
