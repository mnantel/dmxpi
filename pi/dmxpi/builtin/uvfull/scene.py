"""UV Full: steady blacklight at full, no movement."""
from dmxkit import *


class UVFull(Scene):
    name = "UV Full"
    group = "spooky"
    desc = "steady blacklight at full, no movement"
    shuffle = False

    def frame(self, t, energy):
        return [((0, 0, 0, 0, 0, 1), None)] * self.n
