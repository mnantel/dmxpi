#!/bin/sh
# Installs the dmxpi controller on Raspberry Pi OS (Bookworm or later). Run as root, from a
# directory holding: dmxpi-<version>.tgz, update.pub, launch.sh, dmxpi.service
# (tools/deploy.sh does all of this for you).
#
# With DMXPI_IMAGE=1 it is being run inside an OS image that is not booted (see
# tools/build_image.sh): everything is put in place and enabled, nothing is started.
set -eu
IMAGE=${DMXPI_IMAGE:-}
SRC=$(cd "$(dirname "$0")" && pwd)
B=/opt/dmxpi

[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
TGZ=$(ls "$SRC"/dmxpi-*.tgz | head -n 1)
[ -f "$SRC/update.pub" ] || { echo "update.pub missing"; exit 1; }

echo "== packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3-venv python3-dbus python3-gi libusb-1.0-0 bluez rfkill iw alsa-utils

if [ -z "$IMAGE" ] && ! systemctl is-active -q NetworkManager; then
  echo "!! NetworkManager is not running: Wi-Fi setup from the app will not work."
  echo "   (Raspberry Pi OS Bookworm or later uses it by default.)"
fi

echo "== python environment"
mkdir -p "$B/releases" "$B/data"
[ -x "$B/venv/bin/python" ] || python3 -m venv --system-site-packages "$B/venv"
"$B/venv/bin/pip" install -q 'pyftdi>=0.55,<1'

echo "== controller"
VER=$(tar -xzOf "$TGZ" VERSION)
SHA=$(sha256sum "$TGZ" | cut -c1-8)
REL="$VER-$SHA"
rm -rf "$B/releases/$REL"
mkdir -p "$B/releases/$REL"
tar -xzf "$TGZ" -C "$B/releases/$REL" --no-same-owner
install -m 644 "$SRC/update.pub" "$B/update.pub"
install -m 755 "$SRC/launch.sh" "$B/launch.sh"
install -m 644 "$SRC/dmxpi.service" /etc/systemd/system/dmxpi.service
rm -f "$B/data/pending" "$B/previous"
ln -sfn "releases/$REL" "$B/current"

echo "== service"
systemctl enable -q bluetooth
systemctl enable -q dmxpi
if [ -n "$IMAGE" ]; then
  echo "dmxpi $VER installed into the image."
  exit 0
fi
systemctl daemon-reload
systemctl start bluetooth || true
systemctl restart dmxpi
sleep 4
systemctl --no-pager -l status dmxpi | head -n 14 || true
echo
echo "dmxpi $VER installed. Web UI: http://$(hostname).local/  (or http://$(hostname -I | cut -d' ' -f1)/)"
