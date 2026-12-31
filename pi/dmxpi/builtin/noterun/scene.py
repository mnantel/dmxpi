"""MIDI run: each MIDI note jumps to the next light along."""
from dmxkit import *


class NoteRun(NoteScene):
    name = "MIDI run"
    group = "midi"
    desc = "each MIDI note jumps to the next light along"
    heads = part("whirl", size=.95, rate=.1, zoom=.25)

    def frame(self, t, energy):
        lit = self.glow(energy)
        return [(self.top([c for _, serial, c in lit if serial % self.n == i]), None) for i in range(self.n)]
