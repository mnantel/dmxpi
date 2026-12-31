"""Candle Vigil: dim candle flames that gutter and go out."""
from dmxkit import *


class Candles(Scene):
    name = "Candle Vigil"
    group = "spooky"
    desc = "dim candle flames that gutter and go out"
    heads = part("creep", size=.6, zoom=.8, level=.4)

    def setup(self):
        self.w = [Wobble(self.rng, 6) for _ in range(self.n)]
        self.out_until = [0.0] * self.n

    def frame(self, t, energy):
        res = []
        for i in range(self.n):
            if t > self.out_until[i] and self.rng.random() < 0.0015:
                self.out_until[i] = t + self.rng.uniform(1.5, 5)
            gust = .5 + .5 * self.w[i](t)
            lvl = 0 if t < self.out_until[i] else .12 + .22 * gust
            res.append((scale(lerp(EMBER, (1, .3, 0, 0, 1, 0), gust), lvl), None))
        return res
