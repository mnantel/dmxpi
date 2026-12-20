# Plan: beyond the MVP

What is done, what is being built, and what is still ahead. Newest work at the top of each list.

## Done in 1.4

- Brightness chain: master, each scene's own level, each light's trim.
- Lights: name, trim, role while a scene plays (join, hold, off), move and remove anywhere.
- Describe a fixture that is in no library, channel by channel.
- Shows: steps with a scene, a duration and optional brightness, energy and fog; loop, shuffle, once.
- Shuffle without repeats, "change every", crossfade time.
- Scene editor: layers, half-rig targeting, try on the lights, copy, delete.
- Sound: tempo and three bands, a `sound` layer, five sound-reactive scenes, beat-locked patterns.
- Wide-screen layout.

## 1.5: the ideas list

All thirteen are built, with unit tests, and running on the test Pi. What has not been tried on
real hardware yet: a physical button or sensor on a pin (the pin reading itself was checked on the
Pi), the microphone with real music (the MIDI clock has been seen working at 77.9 and 128 bpm), the gain slider, and a moving head.
Item 4 is only partly done: see its note.

### Rig

1. **Groups of lights** — name a group on each light; pick a group in the Colour view; give a
   group its own scene while the rest plays another.
2. **Fixture and scene libraries in the browser** — shipped inside the controller bundle and
   served by the Pi, so the web page has what the app has.
3. **Extra channels** — a slider for every channel of a light that is not colour, dimmer or
   strobe (programs, macros, speed), per light.
4. **Moving heads, bars, lasers** — pan and tilt as channel roles with a position per light.
   Multi-cell bars and on/off devices are still ahead (a bar can be added today as several RGB
   lights at consecutive addresses; a laser as a "Single dimmer" light).

### Scenes

5. **Palette swap** — play any scene in a chosen set of colours.
6. **Favourites and hiding** — favourites listed first, hidden scenes out of the way; shuffle can
   stick to favourites.
7. **Snapshots** — save the current colour-per-light look as a scene.

### Sequencer

8. **Schedules** — at a time of day, or at sunrise or sunset with an offset, on chosen weekdays:
   lights on or off, a scene, a show.
9. **Triggers** — a button or motion sensor on the Pi's pins runs an action, including a one-off
   cue (a scene for a few seconds, with fog) after which whatever was playing carries on.
10. **Music-aware shows** — a step can be marked calm or lively; the show prefers steps that fit
    what the room sounds like.
11. **Live buttons** — blackout, hold-to-flash and a strobe-and-fog hit, always on screen.

### Microphone

12. **Gain and auto-level** — the gate follows the room's own noise floor; a gain slider drives
    the sound card's capture volume.
13. **Tap tempo** — tap the beat when the microphone cannot find it.

### Added along the way

14. **MIDI** — every MIDI input on the Pi is listened to. A running MIDI clock gives the beat
    exactly (it wins over the microphone and over taps); a note can fire a trigger.
15. **Choice of sound input** — with more than one plugged in, pick which to listen to.
16. **Never use UV** — a safety setting that keeps every UV emitter dark, whatever asks for it.
17. **MIDI learn and knobs** — "Learn" picks up the next note for a trigger; a knob or fader can
    drive brightness, Energy, scene brightness or fog output.
18. **A palette per show step.**
19. **Movement for moving heads** — circle, sweep, nod or figure of eight around where the
    light is aimed; size per light, speed follows Energy.
20. **On/off devices** — a "power" channel role and a one-channel on/off type, for lasers,
    bubble machines and relay packs: on while the light would show anything, never strobed.
21. **Scene layers that target a group** — a layer can play on one named group only.
22. **MIDI program changes pick scenes** — program 1 is the first favourite, and so on.
23. **Colours remembered per scene** — a scene can always play in a palette of its own.
24. **MIDI start and stop run a show** — choose which show in the MIDI card.
25. **Add several lights at once** — the way to patch a bar or panel with several cells: one
    light per cell, each taking its own colour in scenes.
26. **Movement per show step** — a step can say how every moving head moves while it plays.
27. **MIDI monitor** — Setup shows the input, the clock's tempo, the last message and a byte
    count, live, for checking a connection.
28. **Bar-aware shows** — with a MIDI clock and music followed, a show changes step on the first
    beat of a bar (bars count from MIDI start).
29. **Scenes played by MIDI notes** — MIDI keys (each note lights its own light), MIDI hits
    (every note flashes everything) and MIDI run (each note moves to the next light); colour
    follows pitch, brightness follows velocity, Energy sets how fast they fade.
30. **A "played by MIDI notes" layer in the scene editor** — put notes over any other layers:
    a light per note, all lights, or the next light along; coloured by pitch or in your colours.
31. **No fast flashing** — a safety setting: strobes off everywhere, and every change of
    brightness eased so no light flashes more than about three times a second.
32. **Layout pass for the web page** — scene controls under the rig on wide screens and folded
    on phones, cards in columns without holes, rows lined up.
33. **A second universe over Art-Net** — an Art-Net node on the Pi's Ethernet port gives 512
    more channels; each light and fog machine sits on the adapter or the node. Setup finds
    nodes, shows whether the node still answers, follows it by name if its address changes,
    and can give the Ethernet port a fixed address. Working with a PKnight CR011R: two lights
    on the adapter and two on the node play one chase together.
34. **Art-Net input** — while other lighting software (QLC+, xLights) sends to the Pi, its
    channels go straight to the lights and scenes wait; the safety settings still hold.
35. **DMX monitor** — Setup shows every channel value as it goes out.

36. Units: one controller leads up to seven others over Ethernet, each a universe: Art-Net nodes and
    other DMXPi controllers playing on their own adapters. Units are found, named and added from the
    leader's page, a DMXPi is told to follow when added, and each light is put on a unit by name.
    Running on two Pis and a PKnight CR011R.

37. Followers: stay dark or play their own scenes with no leader; a following notice on their page.
38. Borrowed ears: a leader with no microphone or MIDI clock of its own uses a follower's, sent over
    the network (level, bands, beat, tempo, bar). Working between the two Pis with a MIDI clock.

39. A follower's MIDI notes, knobs, program changes and start/stop pass to its leader.
40. Lower latency on a follower (frames go to the adapter as they arrive) and a tapped Flash lasts
    at least 0.15 s. The adapter's own send timing is left alone: sending sooner cut frames short.
41. `dmx.health`: how evenly frames are made, arrive and leave, for finding a stutter.
42. iOS project at 1.5.0 build 2: demo mode covers units and the monitors, new App Store text and
    screenshots, slimmer phone header.

43. `tools/bench.py`: how many lights a computer can run. A Pi 3B works out 64 lights in a quarter
    of a frame and about 100 comfortably.
44. The app reaches a controller over the network as well as Bluetooth, uses the network when it
    can and falls back by itself. Controllers announce themselves by Bonjour. Tried in the
    simulator against a real Pi over the network; the Bluetooth side of the switch-over needs a phone.

45. A Live screen: big Blackout / Flash / Hit / Next / Tap / Fog, brightness and energy, favourites and
    shows as large buttons, and nothing else. The phone stays awake while it is up.

46. Formula layers (`formula.py`: checked sums, never run as Python), and Share / Import for scenes as text.

47. Your own Live buttons (`pads`), sliders of a scene's own (`knobs`, read by formulas as a and b), and
    following the beat at half or double (`beat_mult`).

## Later

- A plugins folder on the Pi for scenes written in Python, put there by the owner only (never from the app or an import).
- Raise the 16-light limit (64 looks right), with a header that copes with many lights, and a load figure in Setup.
- The Enttec adapter runs at about 20 frames a second; a shorter, still safe wait after each frame could raise that. Needs testing by eye on real lights.
- Units: passing a follower's MIDI notes, knobs and start/stop to the leader; lining up timing between the adapter and network units.

- Multi-cell fixtures from one definition (today: add one light per cell).
- Aim (pan and tilt positions) per scene or show step for moving heads; movement per step is done.
- A new iOS build for the App Store that carries this controller and page (the project builds).
- First public Pi image release, and install steps on the website.
- Wi-Fi regulatory country not sticking on the test Pi.
- sACN input and output alongside Art-Net.
- Playing shared FSEQ sequences (xLights, Falcon Player).
