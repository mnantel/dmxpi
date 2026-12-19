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

**Flash the prebuilt image (no setup on the Pi at all):**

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

Open `ios/DMXPi.xcodeproj`, pick your team under Signing & Capabilities (and change the
bundle identifier `com.dmxpi.app` if Xcode asks), and run it on your iPhone. Bluetooth does
not exist in the simulator, so it only shows "No Bluetooth" there.

Every Xcode build runs `tools/build.py`, so the app always carries the current controller
build. When the connected Pi runs something older, Setup shows **Update available**.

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

- Nothing is password protected: anyone on the same network, or in Bluetooth range with
  the app, can control the lights and change the Pi's Wi-Fi. Update bundles are the
  exception (they must be signed). A Wi-Fi password sent from the app travels over an
  unpaired Bluetooth link.
- One fixture type (Mega Hex L Par, 17 channels), up to 16 fixtures.

## Licence

MIT. See [LICENSE](LICENSE).
