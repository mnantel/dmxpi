# Fixture and scene library

Fixtures are under `fixtures/`, scenes under `scenes/` (format: `pi/dmxpi/scenedata.py`).

One file per fixture mode, under `fixtures/<maker>/`. The format is described at the top of
`pi/dmxpi/profiles.py`. `tools/build.py` checks every file, signs the collection and writes
it to `site/dmxpi/fixtures-v2.json` (what the app downloads; `fixtures-v1.json` is the part that
apps before moving heads can read) and into the app as its
built-in copy. A file that fails the check stops the build.

To add a fixture, copy its channel list from the manual, in order, using a role name for
channels the controller should drive and a fixed number for the rest.

## Where the entries come from

Files marked `"source": "open-fixture-library"` were converted from
[Open Fixture Library](https://open-fixture-library.org) by `tools/import_ofl.py`
(commit 05a6364, 18 December 2026). That project is MIT licensed; its licence is in
`OPEN-FIXTURE-LIBRARY-LICENSE`. Fix mistakes in those entries upstream where possible, or
replace the file with a hand-written one (drop the `source` line and the importer will
leave it alone).

The converter only takes fixture modes it can translate without guessing: fixed lights and
fog machines whose every channel is a colour, a dimmer, a strobe or a fog output, or can be
parked at a value the fixture's data marks as doing nothing. The entries have not been
tested on the real fixtures.
