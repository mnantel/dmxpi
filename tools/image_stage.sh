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
SPARE_MB=128            # left free in the image; the first boot grows it to fill the card

echo "== tools"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq >/dev/null
apt-get install -y -qq --no-install-recommends xz-utils fdisk e2fsprogs dosfstools mount util-linux zerofree >/dev/null 2>&1

echo "== unpacking base image"
case "$BASE" in
  *.xz) xz -dc "$BASE" > "$IMG" ;;
  *) cp "$BASE" "$IMG" ;;
esac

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
mkdir -p "$R"
mount "$ROOTDEV" "$R"
BOOTDEV=$(losetup -f --show -o "$BOOT_START" --sizelimit "$BOOT_SIZE" "$IMG")
if [ -d "$R/boot/firmware" ]; then FW=boot/firmware; else FW=boot; fi
mount "$BOOTDEV" "$R/$FW"

mount -t proc proc "$R/proc"
mount -t sysfs sys "$R/sys"
mount --bind /dev "$R/dev"
mount --bind /dev/pts "$R/dev/pts"
# give the image working DNS for apt/pip, and keep packages from trying to start services
if [ -e "$R/etc/resolv.conf" ] || [ -L "$R/etc/resolv.conf" ]; then mv "$R/etc/resolv.conf" "$R/etc/resolv.conf.dmxpi"; fi
cp /etc/resolv.conf "$R/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$R/usr/sbin/policy-rc.d"
chmod +x "$R/usr/sbin/policy-rc.d"
echo "== removing what a light controller does not need"
RAMDISK=$(cat "$R/$FW/initramfs8" "$R/$FW/initramfs_2712" | sha256sum)
cp /src/tools/image_slim.sh "$R/tmp/image_slim.sh"
chroot "$R" sh /tmp/image_slim.sh
rm "$R/tmp/image_slim.sh"
echo "== installing the controller"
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

# nobody is there to answer questions on the first boot
ln -sf /dev/null "$R/etc/systemd/system/systemd-firstboot.service"
if [ ! -f /ssh.pub ]; then
  # On its first boot systemd switches on every service it has no instructions about, SSH too.
  # An empty file named "ssh" on the boot partition still turns it on, as on any Pi.
  mkdir -p "$R/etc/systemd/system-preset"
  printf 'disable ssh.service\ndisable ssh.socket\n' > "$R/etc/systemd/system-preset/10-dmxpi.preset"
  chroot "$R" systemctl disable -q ssh.service ssh.socket 2>/dev/null || true
else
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
for f in kernel8.img initramfs8 kernel_2712.img initramfs_2712 start.elf start4.elf cmdline.txt config.txt \
  bcm2710-rpi-3-b.dtb bcm2710-rpi-zero-2-w.dtb bcm2711-rpi-4-b.dtb bcm2712-rpi-5-b.dtb; do
  [ -s "$R/$FW/$f" ] || { echo "!! $f is missing from the boot partition"; exit 1; }
done
[ "$RAMDISK" = "$(cat "$R/$FW/initramfs8" "$R/$FW/initramfs_2712" | sha256sum)" ] || { echo "!! the start-up ramdisk was rebuilt"; exit 1; }
for k in v8 2712; do
  ls -d "$R"/usr/lib/modules/*-"$k"/kernel >/dev/null || { echo "!! no kernel modules for $k"; exit 1; }
done
[ -s "$R/etc/locale.conf" ] || { echo "!! no language set: the first boot would stop and ask"; exit 1; }
if [ ! -f /ssh.pub ] && [ -e "$R/etc/systemd/system/multi-user.target.wants/ssh.service" ]; then
  echo "!! SSH is on in an image without a key"; exit 1
fi
echo "-- installed:"
[ -f /ssh.pub ] && echo "   ssh: user dmx, key $(cut -d' ' -f1,3 /ssh.pub)"
ls -l "$R/opt/dmxpi" | sed 's/^/   /'
ls "$R/etc/systemd/system/multi-user.target.wants/" | grep -E 'dmxpi|bluetooth' | sed 's/^/   enabled: /'
df -h "$R" | awk 'NR==2 {print "   root filesystem: " $3 " used, " $4 " free"}'
# blank the unused space, so that it compresses to nothing
dd if=/dev/zero of="$R/$FW/blank" bs=1M 2>/dev/null || true
rm "$R/$FW/blank"
sync
for m in dev/pts dev sys proc "$FW"; do umount "$R/$m"; done
umount "$R"

echo "== shrinking"
check() { e2fsck -fy "$ROOTDEV" >/dev/null 2>&1 || [ $? -le 2 ]; }
check
resize2fs -M "$ROOTDEV" >/dev/null 2>&1
val() { dumpe2fs -h "$ROOTDEV" 2>/dev/null | sed -n "s/^$1: *//p"; }
BLOCK=$(val "Block size")
BLOCKS=$(( $(val "Block count") + SPARE_MB * 1048576 / BLOCK ))
resize2fs "$ROOTDEV" "$BLOCKS" >/dev/null 2>&1
check
zerofree "$ROOTDEV"
[ "$(val "Block count")" = "$BLOCKS" ] || { echo "!! the filesystem did not shrink as asked"; exit 1; }
SECTORS=$((BLOCKS * BLOCK / 512))
sync
cleanup
trap - EXIT
echo ",$SECTORS" | sfdisk -q --no-reread -N 2 "$IMG"
truncate -s "$((ROOT_START + SECTORS * 512))" "$IMG"
cp "$IMG" "$OUT.part"
mv "$OUT.part" "$OUT"
ls -lh "$OUT" | awk '{print "   " $5 "  " $9}'
