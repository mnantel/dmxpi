#!/bin/sh
# Builds a ready-to-flash SD card image: Raspberry Pi OS Lite (64-bit) with the controller,
# everything it needs, and your update key already installed. Flash it, power the Pi, and
# it shows up in the iOS app over Bluetooth. No SSH, no Wi-Fi, no setup on the Pi.
#
#   tools/build_image.sh [options]        ->  dist/dmxpi-<version>-pi.img
#     --country XX      Wi-Fi regulatory country, two letters (default CA)
#     --hostname NAME   network name of the Pi (default dmxpi, i.e. http://dmxpi.local/)
#     --ssh-key FILE    public key allowed to log in as user "dmx" over SSH, for debugging
#                       (default: your ~/.ssh/id_ed25519.pub or id_rsa.pub, if there is one)
#     --no-ssh          build without SSH access
#     --base FILE       use this Raspberry Pi OS .img or .img.xz instead of downloading
#
# Needs Docker running. The base OS (about 560 MB) is downloaded once into cache/.
#
# Without the signing key (keys/update.key) it uses the signed controller bundle committed
# in the repository, so anyone can build the same image; that Pi then takes updates from
# the app built by whoever holds the key.
set -eu
COUNTRY=CA
NAME=dmxpi
SSH_KEY=auto
BASE=
while [ $# -gt 0 ]; do
  case "$1" in
    --country) COUNTRY=$2; shift 2 ;;
    --hostname) NAME=$2; shift 2 ;;
    --ssh-key) SSH_KEY=$2; shift 2 ;;
    --no-ssh) SSH_KEY=; shift ;;
    --base) BASE=$2; shift 2 ;;
    *) sed -n '2,15p' "$0"; exit 1 ;;
  esac
done
echo "$COUNTRY" | grep -Eq '^[A-Z]{2}$' || { echo "--country takes two capital letters, e.g. CA"; exit 1; }
echo "$NAME" | grep -Eq '^[a-z0-9][a-z0-9-]{0,30}$' || { echo "--hostname: lowercase letters, digits and dashes"; exit 1; }
if [ "$SSH_KEY" = auto ]; then
  SSH_KEY=
  for k in "$HOME/.ssh/id_ed25519.pub" "$HOME/.ssh/id_rsa.pub"; do
    if [ -z "$SSH_KEY" ] && [ -f "$k" ]; then SSH_KEY=$k; fi
  done
fi
[ -z "$SSH_KEY" ] || [ -f "$SSH_KEY" ] || { echo "no such file: $SSH_KEY"; exit 1; }
cd "$(dirname "$0")/.."
docker info >/dev/null 2>&1 || { echo "Docker is not running"; exit 1; }

if [ -f keys/update.key ]; then python3 tools/build.py; else python3 tools/build.py --committed; fi
VER=$(sed -n 's/.*"\(.*\)".*/\1/p' pi/dmxpi/version.py)

if [ -z "$BASE" ]; then
  mkdir -p cache
  LATEST=https://downloads.raspberrypi.com/raspios_lite_arm64_latest
  URL=$(curl -fsSIL -o /dev/null -w '%{url_effective}' "$LATEST")
  BASE=cache/$(basename "$URL")
  if [ ! -f "$BASE" ]; then
    echo "== downloading $(basename "$URL")"
    curl -fL --progress-bar -o "$BASE.part" "$URL"
    WANT=$(curl -fsSL "$URL.sha256" | cut -d' ' -f1)
    GOT=$(shasum -a 256 "$BASE.part" | cut -d' ' -f1)
    [ -n "$WANT" ] && [ "$WANT" = "$GOT" ] || { echo "checksum mismatch for the downloaded image"; rm -f "$BASE.part"; exit 1; }
    mv "$BASE.part" "$BASE"
  fi
fi
BASE_DIR=$(cd "$(dirname "$BASE")" && pwd)
BASE_FILE=$(basename "$BASE")
KEY_MOUNT=
if [ -n "$SSH_KEY" ]; then
  KEY_MOUNT="-v $(cd "$(dirname "$SSH_KEY")" && pwd)/$(basename "$SSH_KEY"):/ssh.pub:ro"
fi

mkdir -p dist
OUT=dmxpi-$VER-pi.img
echo "== building dist/$OUT from $BASE_FILE"
# shellcheck disable=SC2086
docker run --rm --privileged -v /dev:/dev -v "$PWD:/src:ro" -v "$BASE_DIR:/base:ro" -v "$PWD/dist:/out" $KEY_MOUNT \
  -e COUNTRY="$COUNTRY" -e NAME="$NAME" debian:bookworm-slim \
  sh /src/tools/image_stage.sh "/base/$BASE_FILE" "/out/$OUT"
echo
echo "Done: dist/$OUT"
echo "Flash it with Raspberry Pi Imager: Choose OS > Use custom, and answer No to OS customisation."
if [ -n "$SSH_KEY" ]; then
  echo "Debug access once the Pi is on a network (Wi-Fi via the app, or an Ethernet cable):"
  echo "  ssh dmx@$NAME.local      (key: $SSH_KEY)"
else
  echo "Built without SSH access."
fi
