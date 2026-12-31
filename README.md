# dmxpi

A Raspberry Pi turned into a DMX light controller: pars, bars, moving heads and fog machines, up
to 64 lights, on an Enttec Open DMX USB adapter and over Art-Net. It runs by itself once set up.

- **Web UI** (mobile first): `http://<pi-hostname>.local/` on the same network.
- **iOS app**: the same UI over Bluetooth LE, so it works with no Wi-Fi at all. It also
  joins the Pi to a Wi-Fi network and updates the Pi's software when it is out of date.

```
pi/dmxpi/         the controller (Python; runs on the Pi as a systemd service)
  dmx.py            Open DMX output over raw FTDI (same driver as the Halloween rig)
  scenes.py, kit.py the base classes and helpers a scene is written with (kit is `dmxkit` in a scene)
  builtin/<key>/    the scenes that come with it, each a folder of Python of its own
  codehost.py       runs changed and added scenes in a process shut off from everything else
  stage.py          the room: where lights are, which way they face, how to aim at a spot
  parts.py, tune.py what moving heads do in a scene, and zoom and focus tuned to the room
  mcp.py            the MCP server for AI tools   ofl.py   Open Fixture Library files
  engine.py         30 fps render loop -> DMX universe
  controller.py     settings + the JSON command protocol shared by web and Bluetooth
  httpd.py          web UI and HTTP API          ble.py   Bluetooth LE service (BlueZ)
  netcfg.py         Wi-Fi via NetworkManager     updater.py   signed updates + rollback
  web/index.html    the whole UI, one file (also bundled into the iOS app)
pi/install.sh, launch.sh, dmxpi.service   what gets installed on the Pi
ios/              the iOS app: a WKWebView showing index.html + a Bluetooth bridge
tools/build.py    builds the signed controller bundle, copies it into the iOS app
tools/build_image.sh   ready-to-flash SD card image (image_stage.sh runs in Docker)
tools/deploy.sh   install on a running Pi over SSH     tools/push.sh   update over HTTP
tests/            unit tests, and a D-Bus test of the Bluetooth service (Docker)
```

## Setting up a Pi

**Flash the prebuilt image (no setup on the Pi at all).** Download
`dmxpi-<version>-pi.img.xz` from the
[latest release](https://github.com/mnantel/dmxpi/releases/latest), or build it yourself:

```
tools/build_image.sh            # -> dist/dmxpi-<version>-pi.img   (needs Docker)
```

It takes the official Raspberry Pi OS Lite (64-bit), installs the controller, its
packages, the service and your update key into it. What a light controller never uses
(compiler, camera and video tools, firmware for USB Wi-Fi dongles, manuals) is taken out by
`tools/image_slim.sh`, which leaves a download of about 280 MB. Flash the result with Raspberry Pi
Imager (Choose OS > Use custom; answer **No** to OS customisation), put the card in the
Pi, plug in the DMX adapter and power. The first boot takes a couple of minutes (the Pi
grows the filesystem and restarts once); then it appears in the iOS app over Bluetooth
as `DMXPi-xxxx` and the lights come up warm white at 80%. Use the app to put it on Wi-Fi.

One image is meant for every 64-bit Pi with Bluetooth and Wi-Fi: 3A+, 3B, 3B+, 4B, 400, 5, 500 and
Zero 2 W. Only the 3B has been tried. The first Zero, the Zero W, the Pi 1 and the Pico cannot run it.

Options: `--country XX` (Wi-Fi regulatory country, default CA), `--hostname NAME`
(default `dmxpi`, so the web UI is `http://dmxpi.local/`), `--ssh-key FILE`, `--no-ssh`.

Release images are built by GitHub (`.github/workflows/release.yml`) when a tag such as
`v1.3.2` is pushed, with `--no-ssh`. GitHub does not have the signing key: it uses the
signed bundle committed under `ios/DMXPi/Resources`, after `tools/build.py --committed`
has checked that it matches the source and the public key. So run `tools/build.py` and
commit before tagging.

**Or install onto an already running Raspberry Pi OS** (Bookworm or later) over SSH:
`tools/deploy.sh user@hostname.local`

Either way the Pi then needs no attention: it starts on power-up, restores the last look,
retries the adapter if it is unplugged, and is managed from the web UI or the app.

## Debugging a Pi

- **Log**: Setup > View log, in the app (over Bluetooth) or the web UI.
- **SSH**: the image allows key-only login for user `dmx` (sudo without password) with
  the public key it was built with, by default your `~/.ssh/id_ed25519.pub`. Once the Pi
  is on a network, Setup shows the exact command, e.g. `ssh dmx@dmxpi.local`.
  Then `journalctl -u dmxpi -f`, `bluetoothctl show`, `nmcli device`.
- **If Bluetooth itself is the problem**: plug in an Ethernet cable. The Pi takes an
  address by DHCP and both SSH and the web UI work with no Wi-Fi setup.

## iOS app

The app is on the App Store: <https://apps.apple.com/app/dmxpi/id6849662429>. To build it
yourself instead:

Open `ios/DMXPi.xcodeproj`, pick your team under Signing & Capabilities (and change the
bundle identifier `com.wtfisthismat.dmxpi` if Xcode asks), and run it on your iPhone. Bluetooth does
not exist in the simulator, so it only shows "No Bluetooth" there.

Every Xcode build runs `tools/build.py`, so the app always carries the current controller
build. When the connected Pi runs something older, Setup shows **Update available**.

The app has two ways to a controller and uses whichever works, without asking. Bluetooth needs
no network. Once connected that way, the controller tells the app its addresses, and the app
moves to the network when it can reach it there (it is faster, and carries a big rig's state
easily); if the network drops, it carries on over Bluetooth. Controllers on the same network
are also listed directly (they announce themselves by Bonjour as `_dmxpi._tcp`), and an
address can be typed. Setup shows which way is in use. `ios/DMXPi/NetLink.swift` is the network
side; `Bridge.swift` chooses between the two.

### Formulas, and sharing scenes

A layer can be the `formula` pattern: two small sums, worked out for every light on every frame,
one for brightness and one for where in the palette the colour comes from.

    {"pattern": "formula", "colors": ["#ff0000", "#0000ff"], "bright": "pulse(beat - x, 4)", "mix": "x"}

They may use time, the beat, the light's place in the rig, and what the microphone hears, with a
short list of functions (`pi/dmxpi/formula.py` has the list). A formula is checked piece by piece
and never run as Python, so a scene from someone else can do arithmetic and nothing more. That is
what makes scenes safe to pass around: the ⋯ on any scene made of layers has "Share this
scene", which gives its text, and "Import a scene" under My scenes takes one.

A scene can name one or two sliders of its own (`"knobs": {"a": "Width"}`), read by its formulas
as `a` and `b`. They show on the Live screen while it plays, and a MIDI knob can drive them.

The Live screen also takes up to 12 buttons of your own (`pads`), each doing what a trigger can:
a scene, a show, a scene for a few seconds, a puff of fog. And since no ear can say whether a
song is felt at 60 or 120, ½× and 2× follow the music at half or double the tempo found.

## PIN lock

Setup > Security sets a PIN. After that every phone and browser has to enter it once (it is
remembered per controller) before any command is accepted, over Bluetooth and over the
network alike. The PIN itself is never sent or stored: clients send
`HMAC-SHA256(PBKDF2(PIN, salt), nonce)` in answer to a challenge from `hello`, and five
wrong answers start a growing delay.

Forgotten PIN: put the SD card in a computer, create an empty file named `dmxpi-reset-pin`
on its boot partition (the one that shows up on any computer), and start the Pi again.
`tools/push.sh` needs `DMXPI_TOKEN` when a PIN is set; `tools/deploy.sh` does not.

## Fixture types

Each light has a type, chosen in Setup > Lights and fog. A type is a small piece of data
saying what each DMX channel does (see `pi/dmxpi/profiles.py` for the format and the
built-in types: the Mega Hex L Par, generic RGB, RGBW, RGBA, RGBWA+UV, dimmer + RGB, and a
single dimmer). Scenes and colours are worked out once and translated for each type: a
light without amber gets amber mixed from red and green, a light without a dimmer channel
is dimmed through its colours, and a light without a strobe channel blinks.

Setup > Lights and fog > Add lights walks through adding one: search the library, use an Open
Fixture Library file, copy the channel table from the manual, or find out what each channel does by
moving it on the real light. It finds a free address, shows the switches to set, tries the whole
fixture out before it is saved, and puts it in the room. Channel roles cover colour mixing (RGB, CMY,
a colour wheel), pan and tilt with fine channels, zoom, focus, iris, frost, gobos and prisms; a wheel
lists its slots, so scenes pick the nearest colour by themselves.

More types come from the fixture library in `library/` (one small JSON file per fixture
mode). `tools/build.py` checks and signs it; `tools/publish_site.sh` puts it on the website.
The app ships with a copy, downloads a newer one when it can, checks the signature, and
shows the lot in a searchable list. Picking a fixture the controller has not seen sends
that one definition to it (`type.put`, up to 64 per controller). So adding a fixture means
adding a file and publishing: no app or controller release. The format carries a version:
`fixtures-v2.json` has everything, `fixtures-v1.json` only what apps before moving heads can read.

Fog machines are added on the same screen (up to 8). With one set up, a Fog card appears
with a "Fog now" button, an output level, and a timer (a puff of 2 to 20 seconds every 1 to
15 minutes, running only while the lights are on).

## The room, in 3D

The Stage tab shows the room (its width, depth and height are yours to set) with every light where
it really hangs, facing the way it really faces. The picture follows what the controller sends: colour,
strobe, pan and tilt at the speed of a motor, zoom, gobos, haze. Tap a light to run it, place it or
change its setup. Its Place tab (or Move, under the picture) shows three arrows to pull it across, up or
forward, and lines several up with each other or with the room. With a moving head picked, tap the floor or a wall and it points there. To match a
real head, send it home, compare, and reverse an axis or change its spin until the two agree.

Metres, from the back left corner of the floor: x across, y up, z towards the audience.

## Moving heads in scenes

Scenes written for pars give moving heads a part of their own: whirls, whips over the top, spirals,
drops on the beat, or all of them in turn, with gobos, prism and an LED ring where the light has them. A light
standing on the floor leans over as far as its Lean limit lets it (60 degrees where none is set). The beam goes dark
while a wheel turns and on some of the jumps. For each light you choose whether it follows, how far it moves and how far it may lean, and
Scenes can list only those that move heads.

"Calibrate to this room" opens a window that goes through three things. The head leans one way and then another, and
you say which side of the room that is, so the platform knows how it is turned. You pick the sides it must never
point to: scenes are mirrored away from them, and it does not pass over them on its way elsewhere either. Then it
points straight out and to each side that is left, and you set zoom and focus until the pattern looks right. Scenes
work around those, and focus follows zoom and pattern by itself. Avoiding a side is not a safety device: a wide beam
spills past straight up, and a head finding its home after power-on goes where it likes.

## Scenes in Python

Every scene is a small folder of Python, and every one can be changed: ⋯ on a scene, then "Edit its
Python". Built-in scenes keep their original, to go back to.

    from dmxkit import *

    class Band(Scene):
        name = "Band"
        group = "mine"
        sliders = {"a": "Width"}

        def frame(self, t, energy):
            p = self.clock(t, .1 + energy)
            return [scale(rgb("#2040ff"), max(0, 1 - abs(l.u - p % 1) / (.1 + self.knobs[0]))) for l in self.lights]

`frame` gives one item per light, thirty times a second: a colour, or
`look(colour, at=(x, y, z), zoom=.3, gobo="Dots")` for a head. A scene made of layers moves the heads
with one more line, `moves = [move("circle", size=.6, hear="bass")]`. Scenes can also read the sound
(`self.hear`, `self.hit`, `self.beats`), MIDI, the tempo, the time of day, saved positions and what
each light has, ask for fog (`self.puff`), and build on another scene (`self.play`).
`pi/dmxpi/guide.py` explains all of it: it is what Help shows beside the editor, and what AI tools
read as `dmxpi://guide/scenes`. `pi/dmxpi/builtin/` has 57 scenes to read.
A scene that was changed or added runs in a process of its own, as nobody, with no network and limits
on time and memory. If it breaks or hangs, the lights carry on and the page says which line it was.

## Live pages

"Lay out your own" on the Live tab makes a page of controls: scenes, shows, colours and brightness for
any group, type or single light, an aim pad, saved positions, beam faders, the room itself. Pages are
kept on the controller, so every phone and computer shows them.

## Backup

Setup > Backup exports everything on a controller as one JSON file (`GET /api/export` gives the same)
and imports all or some of it on this or another controller, with an undo. The PIN, Wi-Fi and the key
for AI tools are never in it.

## AI tools (MCP)

Setup > AI tools switches on an MCP server at `http://<controller>/mcp` (streamable HTTP) and shows a
key once. With it an assistant can read the rig and the guides, add and define fixtures, place and aim
lights, write, check and play scenes in Python, and build shows, schedules and Live pages. It cannot
touch the PIN, updates or its own access. It is off until it is switched on.

    claude mcp add --transport http dmxpi http://<controller>/mcp --header "Authorization: Bearer <key>"

The key and everything else on it travel over plain http: use it on a network you trust.

## Scenes as data

Besides Python, a scene can be a description:
one to four layers, each a pattern (solid, fade, rainbow, chase, pulse, snap, wobble,
breathe, sparkle, strike) with colours and a few numbers. The format is documented at the
top of `pi/dmxpi/scenedata.py`, and the scenes in `library/scenes/` are examples.

They travel the same way as fixtures: `tools/build.py` checks and signs them into
`scenes-v1.json`, the app downloads that, and "Browse the scene library" on the Scenes tab
adds one to a controller (`scene.put`, up to 40). A new scene made from the existing
patterns needs no release; a new kind of pattern does, and would go in a `scenes-v2.json`.

A scene can ask for fog (`"fog": {"every": 60, "for": 4}`). That is ignored unless
"Let scenes use the fog machine" is switched on in the Fog card.

## Following the music

Plug in any USB microphone, or a USB sound card fed from a mixer's line output, and a
"Follow the music" switch appears on the Scenes tab. Beats push the running scene forward
and pulse the brightness; in silence the lights carry on as normal. Nothing needs
configuring, and the microphone can be plugged in or pulled out at any time. Try it without
hardware: `DMXPI_FAKE_MIC=1 python3 -m dmxpi --dev`.

## More than one controller

One controller can lead others over its Ethernet port, so a rig is not limited to one DMX
cable. In Setup > Units on the leader, "Add a unit" finds what is on the network:

- **An Art-Net node** (tried with a PKnight CR011R): set the node to turn Art-Net into DMX,
  and note its Net, Subnet and Universe. The leader sends it one universe.
- **Another DMXPi** with its own adapter: adding it tells it to follow, and it then plays
  what the leader sends on its own adapter. On its own page it can be set to stay dark or
  to play its own scenes when no one is leading.

Each unit is a universe of 512 channels, up to seven besides the leader's own adapter, and
each light is put on a unit by name next to its address. A leader needs no adapter of its own.

Plug the units and the leader into one switch. If that network has a router, addresses are
handed out and nothing more is needed; on a switch by itself, give each unit a fixed address
in the same range (2.x.x.x with mask 255.0.0.0 is the convention) and set the leader's port
to match in the same sheet. Keep that range different from your Wi-Fi's.

The microphone and the MIDI cable can stay on a follower: it tells its leader what it hears
(level, beat, tempo and bar) and passes on notes, knobs, program changes and start/stop.

The safety settings apply on every controller a frame passes through. `dmx.health` reports
how evenly frames are made, arrive and leave, for finding a stutter.

## Beyond the basics (1.4)

- **Brightness is a chain**: the master (everything), each scene's own level (remembered per
  scene, `set {"scene_level": 0.5}`), and each light's trim.
- **Lights** have a name, a brightness trim, and a role while a scene plays: `join`, `hold` (keeps
  the colour it was given) or `off`. `fixtures.set` takes `lights` and an `order` (where each light
  came from, `-1` for a new one), so lights can be moved or removed anywhere and keep their colour
  and settings. Scenes run across the lights in list order.
- **Shows** play scenes one after another: `show.put`, `show.play`, `show.go` (`next`, `prev` or a
  step number), `show.stop`, `show.remove`, `show.list`. Each step has a scene, a duration and
  optionally its own brightness, energy and a puff of fog; a show loops, shuffles (every step gets a
  turn before any repeats) or plays once. With music followed and a tempo found, steps (and shuffle) change on a beat a whole number of four-bar blocks after the last change; a MIDI clock says where the bars are, a microphone only where the beats are. Shuffle got
  the same no-repeat deal and a "change every" setting (`dwell`); `fade` sets the crossfade.
- **Sound**: the microphone listener also tracks tempo and three rough bands (bass, mids, highs).
  The `sound` pattern follows any of them, as a wash or as a level meter, and can be layered with
  the other patterns; five such scenes are built in under "Sound reactive". While music is followed,
  `pulse` and `snap` layers (and Disco and Pulse) take their beat from it. `preview` also returns
  the meter (`mic`, `beat`, `bpm`, `db`).
- **Scene editor**: the page builds scenes from layers (`scene.put` / `scene.get`), listed under
  "My scenes". A layer can say `"only": "odd" | "even" | "first" | "second"`.
- **Describe a fixture**: a light or fog machine that is in no library can be defined in the page,
  channel by channel.
- **Wide screens**: from 900 px the same page puts navigation down the left, the rig beside it and
  the cards in columns.

`hello` lists what a controller can do in `features`; the page hides what an older one lacks.

## More in 1.5

`PLAN.md` has the full list and what is still ahead. In protocol terms:

- **Groups**: each light may carry a `zone` name. `set {"zone_scene": {"zone", "scene"}}` gives a
  group its own scene (`""` hands it back to the main one).
- **Palette**: `set {"palette": [colours]}` plays every scene in those colours; `[]` turns it off.
- **Favourites and hiding**: `set {"favs": [keys], "hidden": [keys], "shuffle_favs": bool}`.
- **Snapshots**: the `each` pattern gives light n colour n; the page saves the current look as one.
- **Live**: `live {"blackout": bool}`, `live {"flash": seconds}`, `live {"tap": bool}` (tap tempo),
  and `cue {"scene", "secs", "fog"}`: a scene over everything for a moment, then back.
- **Lights**: `pan` and `tilt` channel roles with a position per light, and `extra` values for
  channels that have no role; `light.set {"index", "pan", "tilt", "extra"}` applies at once.
- **Schedule**: `schedule.put {"entry"}` / `schedule.remove`; entries fire at a time or at
  sunrise/sunset (needs `set {"tz", "place": [lat, lon]}`), on chosen weekdays. The Pi has no
  clock chip, so nothing fires until the network has set the time.
- **Triggers**: `trigger.put {"trigger"}` / `trigger.remove` / `trigger.test`; a pin on the 40-pin
  header (a button to ground, or a sensor that goes high) or a MIDI note runs the same actions.
- **Shows**: a step may say `"mood": "calm" | "lively"`; the show prefers steps that fit the room.
- **Sound**: the gate follows the room's noise floor; `set {"mic_gain": 0..100}` drives the sound
  card's capture volume; `set {"mic_pick": name}` chooses between inputs.
- **MIDI**: any MIDI input is read; its clock sets the beat (`preview` then says `"src": "midi"`).
- **Movement**: a light may say `move` (`still`, `circle`, `sweep`, `nod`, `eight`) and `swing`
  (how far, 0..1); both can be sent with `light.set`.
- **On/off devices**: the `power` channel role is 255 while the light shows anything and 0
  otherwise; `generic/switch-1ch` is a one-channel device of that kind.
- **Layers on a group**: a scene layer may say `"group": name`.
- **MIDI**: knobs via `set {"midi_cc": {controller: what}}`, `midi.last` for learning, and a
  program change picks the favourite (or scene) of that number.
- **Safety**: `set {"no_uv": bool}` keeps UV emitters dark; `set {"no_strobe": bool}` turns
  strobing off and eases every change of brightness so nothing flashes faster than about 3 Hz.
- **Units**: `set {"units": [{"id", "ip", "universe", "name", "label", "kind": "node" | "pi"}]}`
  lists up to seven units this controller leads. Unit *k* (from 1) owns addresses
  512k+1..512k+512, sent as Art-Net universe `universe` to `ip`; lights keep their unit when the
  list changes, and a unit with lights on it cannot be removed. `artnet.scan` lists what answers;
  `units.follow {"ip", "universe"}` tells another DMXPi to follow. State carries a `status` per unit.
- **Following (Art-Net input)**: `set {"artnet_in": {"on", "universe", "alone": "carry" | "dark"}}`; while ArtDmx arrives for that
  universe (and the next, for the node) it replaces the engine's output. State says who in `taken`.
- **DMX monitor**: `dmx.peek` returns every fixture's channel values as sent.
- **Colours per scene**: `set {"scene_palette": {"scene", "palette"}}` (`[]` forgets them).
- **MIDI transport**: `set {"midi_show": id}`; MIDI start plays that show and stop ends it.
- **Libraries**: the signed fixture and scene libraries ride in the controller bundle and are
  served at `/library.json` and `/scenes.json`, so a browser has what the app has.

## Demo mode and the icon

With no controller connected, the app offers "Try it without a controller". That runs a
pretend controller inside the page: it answers the same commands, and plays back a few
seconds of every scene recorded from the real scene code by `tools/build.py`
(`ios/DMXPi/Resources/demo.json`). It exists so the app can be tried, and reviewed for the
App Store, with no Pi in reach. The app icon is drawn by `tools/make_icon.py`.

`tools/screenshots.sh` captures the App Store screenshots (`ios/screenshots/`) from the
simulator. It starts the app with the launch argument `-demo <view>,<scene>,<sheet>,<fog>`,
which opens it straight into the demo on that screen.

## Updates

The app (or `tools/push.sh host`) sends a `.tgz` of `pi/dmxpi/` signed with
`keys/update.key`. The Pi checks the signature against the public key it was installed
with, unpacks to `/opt/dmxpi/releases/`, switches `current`, and restarts. If the new
release fails to come up healthy three times, `launch.sh` goes back to the previous one.

- Bump `pi/dmxpi/version.py` for each release; the app offers an update only when its
  bundled version is higher than the Pi's.
- **Back up `keys/`.** It is created on the first build and is not in git. A Pi only
  accepts updates signed with the key it was installed with; lose it and each Pi needs
  `tools/deploy.sh` again.
- Updates replace the Python code only. A change that needs new system packages needs
  `tools/deploy.sh`.

## Developing

```
cd pi && python3 -m dmxpi --dev      # http://localhost:8080, fake Wi-Fi, no Bluetooth
python3 -m unittest discover -s tests
tests/run_ble_test.sh                # Bluetooth service against a stand-in BlueZ (Docker)
```

With `pyftdi` installed (`pip install pyftdi`) the dev server drives the real adapter from
the Mac. Logs on the Pi: `journalctl -u dmxpi -f`.

## Protocol

One JSON command in, one JSON reply out (`{"ok": true, ...}` or `{"ok": false, "err": ...}`):
`hello`, `get`, `set`, `preview`, `identify`, `fixtures.set`, `name.set`, `wifi.scan`,
`wifi.connect`, `wifi.saved`, `wifi.forget`, `update.begin/commit/abort`,
`sys.logs`, `sys.restart/reboot/shutdown`. Over HTTP: `POST /api/cmd`, and `GET /api/state?rev=N`
long-polls for changes. Over Bluetooth: service `7a1c0001-…`, write to `…0002`, notifications
from `…0003`, carrying frames `[kind][3-byte length][body]` (kind 1 JSON, 2 update data).

## Known limits

- Without a PIN, anyone on the same network, or in Bluetooth range with the app, can
  control the lights and change the Pi's Wi-Fi. Set one in Setup > Security.
- The PIN keeps casual users out. It is not encryption: the Bluetooth link is unpaired and
  the web UI is plain http, so someone recording the radio or the network can still see a
  Wi-Fi password as it is sent, and can try to guess a short PIN from a recorded unlock.
  Use a long PIN where that matters.
- Up to 64 lights and 8 fog machines in all, however many units they are spread over.

## Licence

MIT. See [LICENSE](LICENSE).
