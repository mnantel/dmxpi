"""Color Fade: all lights drift slowly through the colour wheel."""
from dmxkit import *


class ColorFade(Scene):
    name = "Color Fade"
    group = "ambient"
    desc = "all lights drift slowly through the colour wheel"

    def setup(self):
        self.h0 = self.rng.random()

    def frame(self, t, energy):
        return [(hue(self.h0 + self.clock(t, .008 + .08 * energy)), None)] * self.n
