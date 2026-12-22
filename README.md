# dmxpi

A Raspberry Pi 3B turned into a set-and-forget DMX light controller for the four
Eliminator Mega Hex L Pars (17-channel mode) on an Enttec Open DMX USB adapter.

- **Web UI** (mobile first): `http://<pi-hostname>.local/` on the same network.
- **iOS app**: the same UI over Bluetooth LE, so it works with no Wi-Fi at all. It also
  joins the Pi to a Wi-Fi network and updates the Pi's software when it is out of date.

```
pi/dmxpi/         the controller (Python; runs on the Pi as a systemd service)
  dmx.py            Open DMX output over raw FTDI (same driver as the Halloween rig)
  scenes.py         looks: ambient, party, and the Halloween scenes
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
packages, the service and your update key into it. Flash the result with Raspberry Pi
Imager (Choose OS > Use custom; answer **No** to OS customisation), put the card in the
Pi, plug in the DMX adapter and power. The first boot takes a couple of minutes (the Pi
grows the filesystem and restarts once); then it appears in the iOS app over Bluetooth
as `DMXPi-xxxx` and the lights come up warm white at 80%. Use the app to put it on Wi-Fi.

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

More types come from the fixture library in `library/` (one small JSON file per fixture
mode). `tools/build.py` checks and signs it; `tools/publish_site.sh` puts it on the website.
The app ships with a copy, downloads a newer one when it can, checks the signature, and
shows the lot in a searchable list. Picking a fixture the controller has not seen sends
that one definition to it (`type.put`, up to 64 per controller). So adding a fixture means
adding a file and publishing: no app or controller release. The format carries a version
(`fixtures-v1.json`); a future format gets its own file so older apps keep working.
The Pi's own web page only lists the types the controller already holds.

Fog machines are added on the same screen (up to 4). With one set up, a Fog card appears
with a "Fog now" button, an output level, and a timer (a puff of 2 to 20 seconds every 1 to
15 minutes, running only while the lights are on).

## Scenes as data

The 27 built-in scenes are code (`pi/dmxpi/scenes.py`). Further scenes are descriptions:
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
- Up to 16 lights and 4 fog machines in all, however many units they are spread over.

## Licence

MIT. See [LICENSE](LICENSE).
