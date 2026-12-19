# Fixture library

One file per fixture mode, under `fixtures/<maker>/`. The format is described at the top of
`pi/dmxpi/profiles.py`. `tools/build.py` checks every file, signs the collection and writes
it to `site/dmxpi/fixtures-v1.json` (what the app downloads) and into the app as its
built-in copy. A file that fails the check stops the build.

To add a fixture, copy its channel list from the manual, in order, using a role name for
channels the controller should drive and a fixed number for the rest.
