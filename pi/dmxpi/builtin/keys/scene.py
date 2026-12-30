"""MIDI keys: each MIDI note lights its own light, coloured by pitch."""
from dmxkit import *


class NoteKeys(NoteScene):
    name = "MIDI keys"
    group = "midi"
    desc = "each MIDI note lights its own light, coloured by pitch"

    def frame(self, t, energy):
        lit = self.glow(energy)
        return [(self.top([c for k, _, c in lit if k % self.n == i]), None) for i in range(self.n)]
