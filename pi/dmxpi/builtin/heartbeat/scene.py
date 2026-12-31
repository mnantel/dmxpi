"""Heartbeat: blood-red lub-dub pulse rippling across the pars."""
from dmxkit import *


class Heartbeat(Scene):
    name = "Heartbeat"
    group = "spooky"
    desc = "blood-red lub-dub pulse rippling across the pars"
    heads = part("nod", size=.8, rate=.05, zoom=.3, level=.8)

    def frame(self, t, energy):
        beats = self.clock(t, (48 + 45 * energy) / 60)
        res = []
        for i in range(self.n):
            p = (beats - i * .05) % 1
            env = max(math.exp(-p * 11), .65 * math.exp(-((p - .22) % 1) * 11))
            res.append((scale(BLOOD, .05 + .95 * env), None))
        return res
