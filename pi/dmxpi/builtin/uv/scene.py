"""UV Haze: slow breathing blacklight."""
from dmxkit import *


class UVHaze(Scene):
    name = "UV Haze"
    group = "spooky"
    desc = "slow breathing blacklight"

    def frame(self, t, energy):
        return [(scale(lerp(UVC, VIOLET, .5 + .5 * math.sin(t * .3 + i)), .55 + .45 * math.sin(6.283 * t / 6 + i * .8)), None)
                for i in range(self.n)]
