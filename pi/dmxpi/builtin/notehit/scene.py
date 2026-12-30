"""MIDI hits: every MIDI note flashes all the lights in the colour of its pitch."""
from dmxkit import *


class NoteHits(NoteScene):
    name = "MIDI hits"
    group = "midi"
    desc = "every MIDI note flashes all the lights in the colour of its pitch"

    def frame(self, t, energy):
        return [(self.top([c for _, _, c in self.glow(energy)]), None)] * self.n
