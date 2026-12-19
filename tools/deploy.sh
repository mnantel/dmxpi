#!/bin/sh
# First-time install (or reinstall) of the controller on a Pi over SSH.
#   tools/deploy.sh pi@raspberrypi.local
# After this the Pi never needs SSH again: updates go through the iOS app (or tools/push.sh).
set -eu
HOST=${1:?usage: tools/deploy.sh user@host}
cd "$(dirname "$0")/.."
python3 tools/build.py
TGZ=$(ls dist/dmxpi-*.tgz)
ssh "$HOST" 'rm -rf /tmp/dmxpi-install && mkdir -p /tmp/dmxpi-install'
scp -q "$TGZ" keys/update.pub pi/install.sh pi/launch.sh pi/dmxpi.service "$HOST:/tmp/dmxpi-install/"
ssh -t "$HOST" 'sudo sh /tmp/dmxpi-install/install.sh && rm -rf /tmp/dmxpi-install'
