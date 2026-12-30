"""Beat Wheel: a new colour on every beat, as loud as the room."""
from dmxkit import *


class BeatWheel(Layers):
    name = "Beat Wheel"
    group = "party"
    desc = "a new colour on every beat, as loud as the room"
    layers = [
        layer("formula", rate=2, colors=["#ff0040", "#ff8000", "#00ff60", "#00d0ff", "#8000ff"],
              bright=".3 + .7 * level",
              mix="floor(rand(floor(beat) * 7 + i) * 5) / 4"),
    ]
