#!/bin/sh
# Runs tests/ble_dbus_test.py in a Debian container (the Bluetooth service needs Linux D-Bus).
set -eu
cd "$(dirname "$0")/.."
docker run --rm -v "$PWD:/src:ro" debian:bookworm-slim sh -c '
  apt-get update -qq >/dev/null &&
  apt-get install -y -qq --no-install-recommends python3 python3-dbus python3-gi dbus >/dev/null 2>&1 &&
  cp -r /src /work && cd /work && python3 tests/ble_dbus_test.py'
