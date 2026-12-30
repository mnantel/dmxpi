"""What a scene may use. A scene starts with `from dmxkit import *` and gets everything here.

    from dmxkit import *

    class Sweep(Scene):
        name, group, desc = "Sweep", "party", "a band of blue crossing the room"
        sliders = {"a": "Width"}

        def setup(self):                      # once, when it starts
            self.w = Wobble(self.rng, .3)     # smooth random movement, -1..1

        def frame(self, t, energy):           # thirty times a second
            p = self.clock(t, .1 + energy)    # a clock that may change speed smoothly
            out = []
            for light in self.lights:         # light.u is how far across the room it is, 0..1
                near = 1 - abs(light.u - p % 1) / (.1 + self.knobs[0])
                out.append(look(scale(rgb("#2040ff"), near), turn=30 * self.w(t)))
            return out

A scene has: self.n lights; self.lights (see stage.Light); self.rng, for chance;
self.beats(t, rate), a beat counter that follows the music when it is followed;
self.hear(t, "bass") and self.hit(t, "bass") for sound; self.notes, MIDI notes played lately;
self.knobs, its two sliders; self.puff() for fog; self.play() for another scene's frame; self.now
for tempo, time of day and so on. `energy` is the Energy slider, 0..1.

A Layers scene is made of ready-made patterns instead: see scenedata.py. guide.py explains it all.
"""
import colorsys
import math
import random

from .moves import Mover, move
from .parts import part
from .scenedata import Layers, layer
from .scenes import (BLACK, BLOOD, COLD, DEEP, EMBER, GHOST, ORANGE, PINK, PURPLE, RED, SICK, STORM, STROBE_FAST, STROBE_SLOW,
                     TEAL, TOXIC, UVC, VIOLET, WARM, WHITE, WHITE_UV, NoteScene, Scene, Wobble, add, hue, lerp, look, mix,
                     palette, rgb, scale)

__all__ = ["BLACK", "BLOOD", "COLD", "DEEP", "EMBER", "GHOST", "ORANGE", "PINK", "PURPLE", "RED", "SICK", "STORM",
           "STROBE_FAST", "STROBE_SLOW", "TEAL", "TOXIC", "UVC", "VIOLET", "WARM", "WHITE", "WHITE_UV", "NoteScene", "Scene",
           "Wobble", "Layers", "Mover", "mix", "move", "part", "add", "hue", "layer", "lerp", "look", "palette", "rgb", "scale", "colorsys", "math", "random"]
