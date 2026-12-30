"""Warm Glow: soft warm white, gently breathing."""
from dmxkit import *


class WarmGlow(Scene):
    name = "Warm Glow"
    group = "ambient"
    desc = "soft warm white, gently breathing"

    def setup(self):
        self.w = [Wobble(self.rng, .12) for _ in range(self.n)]

    def frame(self, t, energy):
        return [(scale(WARM, .82 + .18 * w(t)), None) for w in self.w]
