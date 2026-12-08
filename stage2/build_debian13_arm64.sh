#!/bin/bash
# Build a clean 64-bit ARM64 Debian 13 (Trixie) rootfs for XiaomoCamera Stage 2
# Runs in WSL2 (x86_64 host with qemu-user-static binfmt_misc).
set -euo pipefail

ROOT="${1:-/root/stage2/debian13-arm64}"
OUT_TAR="${2:-/root/stage2/out/debian13-arm64.tar.gz}"
mkdir -p "$(dirname "$OUT_TAR")"

echo "[1/4] Bootstrapping Debian 13 (Trixie) arm64 into $ROOT..."
if [ ! -f "$ROOT/etc/debian_version" ]; then
    rm -rf "$ROOT"
    debootstrap --arch=arm64 --variant=minbase \
        --include=systemd,systemd-sysv,dbus,udev,kmod,iproute2,isc-dhcp-client,openssh-server,ca-certificates,curl,i2c-tools,v4l-utils,alsa-utils,python3,htop,nano,evtest,usbutils,wireless-tools,wpasupplicant,sudo,procps,net-tools,psmisc,less,zstd \
        trixie "$ROOT" http://deb.debian.org/debian
fi

echo "[2/4] Installing Mesa Panfrost (Mali-T720 64-bit GPU), FFmpeg, Python3 NumPy/PIL, BusyBox..."
chroot "$ROOT" apt-get update -qq
chroot "$ROOT" env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    mesa-utils libgl1-mesa-dri libegl-mesa0 libgbm1 libgles2 \
    ffmpeg python3-numpy python3-pil busybox iw wireless-regdb
chroot "$ROOT" update-alternatives --set regulatory.db /lib/firmware/regulatory.db-upstream
chroot "$ROOT" apt-get clean
rm -rf "$ROOT/var/lib/apt/lists/"*

echo "[3/4] Configuring XiaomoCamera Debian 13 ARM64 system..."
echo "xiaomocam-arm64" > "$ROOT/etc/hostname"
cat > "$ROOT/etc/hosts" <<'EOF'
127.0.0.1 localhost
127.0.0.1 xiaomocam-arm64
EOF

chroot "$ROOT" bash -c "echo root:xiaomo | chpasswd"
sed -i 's/^#*PermitRootLogin.*/PermitRootLogin yes/' "$ROOT/etc/ssh/sshd_config"
sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication yes/' "$ROOT/etc/ssh/sshd_config"
mkdir -p "$ROOT/etc/ssh" "$ROOT/var/lib/misc"
chroot "$ROOT" ssh-keygen -A

# USB RNDIS DHCP server config for usb0 (192.168.42.129)
cat > "$ROOT/etc/udhcpd.conf" <<'EOF'
start           192.168.42.100
end             192.168.42.200
interface       usb0
max_leases      16
lease_file      /var/lib/misc/udhcpd.leases
option  subnet  255.255.255.0
option  router  192.168.42.129
option  dns     192.168.42.129
option  lease   86400
EOF

# XiaomoCamera ARM64 boot service (USB RNDIS + DHCP + AW9120 LED ring comet + SSH ready!)
cat > "$ROOT/usr/local/sbin/xiaomo-arm64-usb.sh" <<'USBSCRIPT'
#!/bin/sh
set -e
modprobe libcomposite 2>/dev/null || true
mount -t configfs none /sys/kernel/config 2>/dev/null || true

UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
if [ -n "$UDC" ] && [ ! -d /sys/kernel/config/usb_gadget/g1 ]; then
    G=/sys/kernel/config/usb_gadget/g1
    mkdir -p "$G/strings/0x409" "$G/functions/rndis.usb0" "$G/configs/c.1/strings/0x409"
    echo 0x1d6b > "$G/idVendor"
    echo 0x0104 > "$G/idProduct"
    echo 0x0703 > "$G/bcdDevice"
    echo 0x0200 > "$G/bcdUSB"
    echo 0xEF   > "$G/bDeviceClass"
    echo 0x02   > "$G/bDeviceSubClass"
    echo 0x01   > "$G/bDeviceProtocol"
    echo "XIAOMO-DEB13-ARM64" > "$G/strings/0x409/serialnumber"
    echo "XiaomoCamera"       > "$G/strings/0x409/manufacturer"
    echo "XiaomoCam Debian 13 ARM64" > "$G/strings/0x409/product"
    echo 1         > "$G/os_desc/use"
    echo 0xcd      > "$G/os_desc/b_vendor_code"
    echo "MSFT100" > "$G/os_desc/qw_sign"
    echo "02:58:4d:64:00:01" > "$G/functions/rndis.usb0/host_addr"
    echo "02:58:4d:64:00:02" > "$G/functions/rndis.usb0/dev_addr"
    echo "RNDIS"   > "$G/functions/rndis.usb0/os_desc/interface.rndis/compatible_id"
    echo "5162001" > "$G/functions/rndis.usb0/os_desc/interface.rndis/sub_compatible_id"
    echo "RNDIS"   > "$G/configs/c.1/strings/0x409/configuration"
    echo 250       > "$G/configs/c.1/MaxPower"
    ln -sf "$G/functions/rndis.usb0" "$G/configs/c.1/"
    ln -sf "$G/configs/c.1" "$G/os_desc/"
    echo "$UDC" > "$G/UDC"
    sleep 1
fi

ip link set lo up 2>/dev/null || true
ip link set usb0 up 2>/dev/null || true
ip addr replace 192.168.42.129/24 dev usb0 2>/dev/null || true
touch /var/lib/misc/udhcpd.leases
pkill -f "busybox udhcpd" 2>/dev/null || true
busybox udhcpd /etc/udhcpd.conf

# Gentle 4-LED ring indicator (Debian 13 ARM64 ready!)
for f in /sys/bus/i2c/devices/*/boost_5v; do [ -e "$f" ] && echo 1 > "$f" 2>/dev/null || true; done
for f in /sys/bus/i2c/devices/*/frame; do [ -e "$f" ] && echo "32 0 0 32 0 0 32 0 0 32 0 0" > "$f" 2>/dev/null || true; done
USBSCRIPT
chmod 0755 "$ROOT/usr/local/sbin/xiaomo-arm64-usb.sh"

cat > "$ROOT/etc/systemd/system/xiaomo-usb.service" <<'EOF'
[Unit]
Description=XiaomoCamera ARM64 USB RNDIS & LED Bringup
Before=ssh.service
DefaultDependencies=no
After=local-fs.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/xiaomo-arm64-usb.sh

[Install]
WantedBy=multi-user.target
EOF
ln -sf /etc/systemd/system/xiaomo-usb.service "$ROOT/etc/systemd/system/multi-user.target.wants/xiaomo-usb.service"

echo "[4/4] Archiving $OUT_TAR..."
tar -czf "$OUT_TAR" -C "$ROOT" .
ls -lh "$OUT_TAR"
