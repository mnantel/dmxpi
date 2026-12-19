#!/bin/sh
# Runs inside a privileged Linux container (started by build_image.sh): opens a Raspberry Pi
# OS image, installs the controller into it with pi/install.sh, and writes the result.
#   image_stage.sh <base .img or .img.xz> <output .img>
# Environment: COUNTRY, NAME; optional /ssh.pub.
set -eu
BASE=$1
OUT=$2
IMG=/var/tmp/pi.img     # work inside the container: loop devices on a Mac-shared folder are slow
R=/mnt/pi
GROW_MB=768

echo "== tools"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends xz-utils fdisk e2fsprogs dosfstools mount util-linux >/dev/null 2>&1

echo "== unpacking base image"
case "$BASE" in
  *.xz) xz -dc "$BASE" > "$IMG" ;;
  *) cp "$BASE" "$IMG" ;;
esac

echo "== making room"
truncate -s "+${GROW_MB}M" "$IMG"
echo ", +" | sfdisk -q -N 2 "$IMG"
part() {  # part <number> <start|size>  -> bytes
  n=$(sfdisk -d "$IMG" | sed -n "s|^$IMG$1 :.*[ ,]$2= *\\([0-9]*\\).*|\\1|p")
  [ -n "$n" ] && echo $((n * 512))
}
BOOT_START=$(part 1 start); BOOT_SIZE=$(part 1 size)
ROOT_START=$(part 2 start); ROOT_SIZE=$(part 2 size)
[ -n "$BOOT_START" ] && [ -n "$ROOT_START" ] || { echo "could not read the partition table"; sfdisk -d "$IMG"; exit 1; }

ROOTDEV=
BOOTDEV=
cleanup() {
  set +e
  for m in dev/pts dev sys proc boot/firmware boot; do mountpoint -q "$R/$m" && umount "$R/$m"; done
  mountpoint -q "$R" && umount "$R"
  [ -n "$BOOTDEV" ] && losetup -d "$BOOTDEV"
  [ -n "$ROOTDEV" ] && losetup -d "$ROOTDEV"
}
trap cleanup EXIT

ROOTDEV=$(losetup -f --show -o "$ROOT_START" --sizelimit "$ROOT_SIZE" "$IMG")
e2fsck -fy "$ROOTDEV" >/dev/null 2>&1 || [ $? -le 2 ]
resize2fs "$ROOTDEV" >/dev/null 2>&1
mkdir -p "$R"
mount "$ROOTDEV" "$R"
BOOTDEV=$(losetup -f --show -o "$BOOT_START" --sizelimit "$BOOT_SIZE" "$IMG")
if [ -d "$R/boot/firmware" ]; then FW=boot/firmware; else FW=boot; fi
mount "$BOOTDEV" "$R/$FW"

echo "== installing the controller"
mount -t proc proc "$R/proc"
mount -t sysfs sys "$R/sys"
mount --bind /dev "$R/dev"
mount --bind /dev/pts "$R/dev/pts"
# give the image working DNS for apt/pip, and keep packages from trying to start services
if [ -e "$R/etc/resolv.conf" ] || [ -L "$R/etc/resolv.conf" ]; then mv "$R/etc/resolv.conf" "$R/etc/resolv.conf.dmxpi"; fi
cp /etc/resolv.conf "$R/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$R/usr/sbin/policy-rc.d"
chmod +x "$R/usr/sbin/policy-rc.d"
mkdir -p "$R/tmp/dmxpi-install"
cp /src/dist/dmxpi-*.tgz /src/keys/update.pub /src/pi/install.sh /src/pi/launch.sh /src/pi/dmxpi.service "$R/tmp/dmxpi-install/"
chroot "$R" env DMXPI_IMAGE=1 sh /tmp/dmxpi-install/install.sh

echo "== settings: hostname $NAME, Wi-Fi country $COUNTRY"
echo "$NAME" > "$R/etc/hostname"
if grep -q '^127\.0\.1\.1' "$R/etc/hosts"; then
  sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t$NAME/" "$R/etc/hosts"
else
  printf '127.0.1.1\t%s\n' "$NAME" >> "$R/etc/hosts"
fi
if [ -d "$R/etc/cloud/cloud.cfg.d" ]; then   # newer images: stop first-boot setup renaming the Pi
  printf 'preserve_hostname: true\nmanage_etc_hosts: false\n' > "$R/etc/cloud/cloud.cfg.d/99-dmxpi.cfg"
fi
if [ -f "$R/$FW/cmdline.txt" ] && ! grep -q 'cfg80211.ieee80211_regdom' "$R/$FW/cmdline.txt"; then
  sed -i "1s/\$/ cfg80211.ieee80211_regdom=$COUNTRY/" "$R/$FW/cmdline.txt"
fi

if [ -f /ssh.pub ]; then
  echo "== SSH for user dmx"
  chroot "$R" sh -c 'id dmx >/dev/null 2>&1 || useradd -m -s /bin/bash -G sudo dmx'
  mkdir -p "$R/home/dmx/.ssh"
  cp /ssh.pub "$R/home/dmx/.ssh/authorized_keys"
  chroot "$R" sh -c 'chown -R dmx:dmx /home/dmx/.ssh && chmod 700 /home/dmx/.ssh && chmod 600 /home/dmx/.ssh/authorized_keys'
  printf 'dmx ALL=(ALL) NOPASSWD: ALL\n' > "$R/etc/sudoers.d/010_dmx"
  chmod 440 "$R/etc/sudoers.d/010_dmx"
  printf 'PasswordAuthentication no\nPermitRootLogin no\n' > "$R/etc/ssh/sshd_config.d/10-dmxpi.conf"
  # the image ships without SSH host keys: make each Pi create its own before sshd starts
  mkdir -p "$R/etc/systemd/system/ssh.service.d"
  printf '[Service]\nExecStartPre=\nExecStartPre=/usr/bin/ssh-keygen -A\nExecStartPre=/usr/sbin/sshd -t\n' \
    > "$R/etc/systemd/system/ssh.service.d/10-dmxpi.conf"
  chroot "$R" systemctl enable -q ssh
fi

echo "== finishing"
chroot "$R" apt-get clean
rm -rf "$R/tmp/dmxpi-install" "$R/usr/sbin/policy-rc.d" "$R/etc/resolv.conf" "$R"/var/lib/apt/lists/*
if [ -e "$R/etc/resolv.conf.dmxpi" ] || [ -L "$R/etc/resolv.conf.dmxpi" ]; then mv "$R/etc/resolv.conf.dmxpi" "$R/etc/resolv.conf"; fi
echo "-- installed:"
[ -f /ssh.pub ] && echo "   ssh: user dmx, key $(cut -d' ' -f1,3 /ssh.pub)"
ls -l "$R/opt/dmxpi" | sed 's/^/   /'
ls "$R/etc/systemd/system/multi-user.target.wants/" | grep -E 'dmxpi|bluetooth' | sed 's/^/   enabled: /'
df -h "$R" | awk 'NR==2 {print "   root filesystem: " $3 " used, " $4 " free"}'
sync
cleanup
trap - EXIT
cp "$IMG" "$OUT.part"
mv "$OUT.part" "$OUT"
ls -lh "$OUT" | awk '{print "   " $5 "  " $9}'
