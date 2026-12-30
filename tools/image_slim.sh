#!/bin/sh
# Runs inside the OS image (chroot, from image_stage.sh), before the controller is installed:
# removes what a light controller never uses, so that the download and the card are small.
# Raspberry Pi OS Lite carries a compiler, a debugger, camera and video tools, kernel headers
# and firmware for Wi-Fi chips that no Pi has built in.
#
# The Pi keeps: its own Wi-Fi, Bluetooth and Ethernet, USB audio, SSH, apt and raspi-config.
# Both 64-bit kernels stay, so one image starts every 64-bit Pi, the Pi 5 included.
# It loses: USB Wi-Fi dongles that need firmware, and bootloader updates (rpi-eeprom).
set -eu
export DEBIAN_FRONTEND=noninteractive

# what must survive, whatever depends on it or does not
KEEP="systemd-timesyncd dbus libpam-systemd polkitd sudo ca-certificates openssh-server
  network-manager wpasupplicant wireless-regdb rfkill iw avahi-daemon libnss-mdns
  bluez bluez-firmware firmware-brcm80211 pi-bluetooth
  alsa-utils alsa-ucm-conf alsa-topology-conf libusb-1.0-0 python3
  linux-image-rpi-v8 linux-image-rpi-2712 raspi-firmware initramfs-tools busybox zstd parted
  raspberrypi-sys-mods raspberrypi-net-mods raspi-config userconf-pi rpi-swap"

# names are shell patterns, matched against what is installed
DROP="build-essential gcc g++ cpp gcc-14 g++-14 cpp-14 gcc-14-aarch64* g++-14-aarch64* cpp-14-aarch64*
  gcc-aarch64* g++-aarch64* cpp-aarch64* libgcc-14-dev libstdc++-14-dev libc6-dev linux-libc-dev
  make dpkg-dev binutils* gdb strace pkg-config
  linux-headers-* linux-kbuild-*
  firmware-atheros firmware-mediatek firmware-libertas firmware-realtek
  rpi-eeprom rpi-update rpi-connect-lite rpi-usb-gadget rpi-keyboard-config
  rpi-keyboard-fw-update rpifwcrypto rpicam-apps-lite
  mkvtoolnix v4l-utils kms++-utils fbset p7zip-full ntfs-3g cifs-utils udisks2 libmtp-runtime
  cloud-init rpi-cloud-init-mods ssh-import-id python-is-python3 python3-gpiozero
  python3-libgpiod python3-rpi-lgpio python3-smbus2 python3-spidev lua5.1 luajit
  man-db manpages manpages-dev apt-listchanges debconf-utils locales libc-l10n
  network-manager-l10n gnupg-l10n sq ncurses-term ed vim-tiny vim-common ncdu htop unzip zip
  dmidecode pciutils usb-modeswitch"

have() { dpkg-query -W -f='${db:Status-Status} ${Package}\n' | sed -n 's/^installed //p'; }
have > /tmp/have
pick() {        # the installed packages that match the patterns given
  set -f
  for pat in $1; do
    while read -r name; do
      # shellcheck disable=SC2254
      case "$name" in $pat) echo "$name" ;; esac
    done < /tmp/have
  done | sort -u
  set +f
}
KEPT=$(pick "$KEEP")
GONE=$(pick "$DROP")

# The start-up ramdisk stays exactly as Raspberry Pi built it. Rebuilt in here it would be
# made for the machine building the image, not for a Pi.
dpkg-divert --local --quiet --rename --divert /usr/sbin/update-initramfs.real --add /usr/sbin/update-initramfs
ln -s /bin/true /usr/sbin/update-initramfs

# shellcheck disable=SC2086
apt-mark manual $KEPT >/dev/null
# shellcheck disable=SC2086
apt-get purge -y -qq --autoremove -o APT::AutoRemove::RecommendsImportant=false \
  -o APT::AutoRemove::SuggestsImportant=false $GONE >/tmp/slim.log 2>&1 || { tail -40 /tmp/slim.log; exit 1; }

rm /usr/sbin/update-initramfs
dpkg-divert --local --quiet --rename --remove /usr/sbin/update-initramfs

have > /tmp/have
for name in $KEPT; do
  grep -qx "$name" /tmp/have || { echo "!! $name was removed with something else"; exit 1; }
done

# manuals and translations: gone, and not brought back by later packages. Licences stay.
cat > /etc/dpkg/dpkg.cfg.d/dmxpi-slim <<'EOF'
path-exclude=/usr/share/man/*
path-exclude=/usr/share/info/*
path-exclude=/usr/share/locale/*
path-exclude=/usr/share/doc/*
path-include=/usr/share/doc/*/copyright
EOF
rm -rf /usr/share/man/* /usr/share/info/* /usr/share/locale/*
find /usr/share/doc -type f ! -name copyright -delete
find /usr/share/doc -type l ! -name copyright ! -xtype d -delete
find /usr/share/doc -mindepth 1 -type d -empty -delete
# without a language set, systemd asks for one on the first boot and waits for a keyboard
rm -f /etc/default/locale
echo 'LANG=C.UTF-8' > /etc/locale.conf
ln -s ../locale.conf /etc/default/locale
rm -rf /var/cache/apt/*.bin /var/cache/debconf/*-old /var/lib/cloud /etc/cloud
rm -f /tmp/have /tmp/slim.log
echo "   $(dpkg-query -W | wc -l) packages left"
