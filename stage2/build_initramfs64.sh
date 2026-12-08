#!/bin/bash
# Build a pure 64-bit AArch64 BusyBox bringup initramfs for XiaomoCamera Stage 2
# Runs inside WSL2 Debian (x86_64 host, downloads official Debian arm64 busybox-static).
set -euo pipefail

OUT_DIR="${1:-/root/stage2/out}"
WORK="/root/stage2/initramfs64"
mkdir -p "$OUT_DIR" "$WORK"

echo "[1/3] Fetching Debian arm64 static busybox..."
if [ ! -x "$WORK/busybox-arm64" ]; then
    dpkg --add-architecture arm64
    apt-get update -qq
    rm -rf /tmp/bb64 && mkdir -p /tmp/bb64
    (cd /tmp/bb64 && apt-get download -qq busybox-static:arm64)
    dpkg-deb -x /tmp/bb64/busybox-static_*_arm64.deb /tmp/bb64/extract
    if [ -x /tmp/bb64/extract/usr/bin/busybox ]; then
        BB_BIN=/tmp/bb64/extract/usr/bin/busybox
    else
        BB_BIN=/tmp/bb64/extract/bin/busybox
    fi
    cp "$BB_BIN" "$WORK/busybox-arm64"
    chmod +x "$WORK/busybox-arm64"
fi
readelf -h "$WORK/busybox-arm64" | grep -E "Class|Machine|Type"

echo "[2/3] Assembling 64-bit rootfs tree..."
ROOT="$WORK/root"
rm -rf "$ROOT"
mkdir -p "$ROOT"/{bin,sbin,etc,proc,sys,dev,tmp,run,var/www,var/lib/misc,mnt/data,mnt/sd,newroot,usr/bin,usr/sbin}

cp "$WORK/busybox-arm64" "$ROOT/bin/busybox"
chmod 0755 "$ROOT/bin/busybox"

# Create essential applet symlinks (host-independent, works without running arm64 binary)
for app in sh ash ls cat echo mount umount mkdir mknod rm cp mv ln chmod chown \
           sleep ps top kill killall grep sed awk cut tr head tail sort wc \
           dmesg uname hostname ip ifconfig route udhcpd telnetd httpd nc ping \
           sync reboot poweroff mdev blkid fdisk lsmod insmod modprobe \
           i2cdetect i2cget i2cset i2cdump find xargs hexdump strings free df du \
           date uptime clear env id whoami true false test '[' seq usleep stty \
           tar gzip gunzip xz dd stat readlink realpath dirname basename switch_root chroot; do
    ln -sf /bin/busybox "$ROOT/bin/$app"
done

cat > "$ROOT/etc/passwd" <<'EOF'
root::0:0:root:/root:/bin/sh
EOF
cat > "$ROOT/etc/group" <<'EOF'
root:x:0:
EOF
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

cat > "$ROOT/init" <<'INITEOF'
#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin

mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || true
mkdir -p /dev/pts /dev/shm /sys/kernel/config /sys/fs/pstore
mount -t devpts devpts /dev/pts 2>/dev/null || true
mount -t tmpfs tmpfs /tmp 2>/dev/null || true
mount -t configfs none /sys/kernel/config 2>/dev/null || true
mount -t pstore pstore /sys/fs/pstore 2>/dev/null || true

hostname xiaomocam-arm64
echo 8 > /proc/sys/kernel/printk 2>/dev/null || true

log() {
    echo "[STAGE2-INIT] $*" > /dev/kmsg 2>/dev/null || true
    echo "[STAGE2-INIT] $*"
}

log "=== XiaomoCamera Stage 2 ARM64 Mainline Boot ==="
log "Kernel: $(uname -a)"
log "CPUs online: $(cat /sys/devices/system/cpu/online 2>/dev/null)"
log "UDC list: $(ls /sys/class/udc 2>/dev/null | tr '\n' ' ')"
log "I2C devs: $(ls /sys/bus/i2c/devices 2>/dev/null | tr '\n' ' ')"
log "LEDs: $(ls /sys/class/leds 2>/dev/null | tr '\n' ' ')"

# --- Visual Sign-Of-Life: AW3648 5V boost + AW9120 12-LED Ring Comet ---
(
    for f in /sys/bus/i2c/devices/*/boost_5v; do
        [ -e "$f" ] && echo 1 > "$f" 2>/dev/null
    done
    if [ -e /sys/class/leds/aw3648:torch/brightness ]; then
        echo 4 > /sys/class/leds/aw3648:torch/brightness 2>/dev/null
        usleep 180000 2>/dev/null || sleep 1
        echo 0 > /sys/class/leds/aw3648:torch/brightness 2>/dev/null
    fi
    RING_FRAME=""
    for f in /sys/bus/i2c/devices/*/frame; do
        [ -e "$f" ] && RING_FRAME="$f"
    done
    if [ -n "$RING_FRAME" ]; then
        # Sweep a smooth 64-bit mainline boot comet twice, then hold gentle indicator
        for loop in 1 2; do
            for pos in 0 1 2 3 4 5 6 7 8 9 10 11; do
                line=""
                for i in 0 1 2 3 4 5 6 7 8 9 10 11; do
                    if [ "$i" -eq "$pos" ]; then v=160
                    elif [ "$(( (pos + 11) % 12 ))" -eq "$i" ]; then v=40
                    else v=0; fi
                    line="$line $v"
                done
                echo "$line" > "$RING_FRAME" 2>/dev/null
                usleep 60000 2>/dev/null || true
            done
        done
        echo "24 0 0 24 0 0 24 0 0 24 0 0" > "$RING_FRAME" 2>/dev/null
    elif [ -e /sys/class/leds/aw9120:ring/brightness ]; then
        echo 40 > /sys/class/leds/aw9120:ring/brightness 2>/dev/null
    fi
) &

# --- USB ConfigFS Gadget: RNDIS Ethernet (Windows auto-driver via MS OS_DESC!) ---
setup_usb_gadget() {
    UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    if [ -z "$UDC" ]; then
        log "WARN: No UDC found yet, waiting 2s..."
        sleep 2
        UDC=$(ls /sys/class/udc 2>/dev/null | head -n 1)
    fi
    if [ -z "$UDC" ]; then
        log "ERROR: Still no UDC in /sys/class/udc!"
        return 1
    fi
    log "Binding USB ConfigFS RNDIS gadget to UDC=$UDC"
    G=/sys/kernel/config/usb_gadget/g1
    mkdir -p "$G"
    echo 0x1d6b > "$G/idVendor"
    echo 0x0104 > "$G/idProduct"
    echo 0x0703 > "$G/bcdDevice"
    echo 0x0200 > "$G/bcdUSB"
    echo 0xEF   > "$G/bDeviceClass"
    echo 0x02   > "$G/bDeviceSubClass"
    echo 0x01   > "$G/bDeviceProtocol"

    mkdir -p "$G/strings/0x409"
    echo "XIAOMO-ARM64-73" > "$G/strings/0x409/serialnumber"
    echo "XiaomoCamera"    > "$G/strings/0x409/manufacturer"
    echo "XiaomoCam Linux 7.3 ARM64" > "$G/strings/0x409/product"

    # Windows RNDIS automatic plug-and-play MS OS Descriptor
    echo 1         > "$G/os_desc/use"
    echo 0xcd      > "$G/os_desc/b_vendor_code"
    echo "MSFT100" > "$G/os_desc/qw_sign"

    mkdir -p "$G/functions/rndis.usb0"
    echo "02:58:4d:64:00:01" > "$G/functions/rndis.usb0/host_addr"
    echo "02:58:4d:64:00:02" > "$G/functions/rndis.usb0/dev_addr"
    echo "RNDIS"   > "$G/functions/rndis.usb0/os_desc/interface.rndis/compatible_id"
    echo "5162001" > "$G/functions/rndis.usb0/os_desc/interface.rndis/sub_compatible_id"

    mkdir -p "$G/configs/c.1/strings/0x409"
    echo "RNDIS" > "$G/configs/c.1/strings/0x409/configuration"
    echo 250     > "$G/configs/c.1/MaxPower"

    ln -s "$G/functions/rndis.usb0" "$G/configs/c.1/"
    ln -s "$G/configs/c.1" "$G/os_desc/"
    echo "$UDC" > "$G/UDC"
    sleep 1

    ifconfig lo 127.0.0.1 up 2>/dev/null || ip link set lo up
    ifconfig usb0 192.168.42.129 netmask 255.255.255.0 up 2>/dev/null || \
        (ip addr add 192.168.42.129/24 dev usb0 && ip link set usb0 up)

    touch /var/lib/misc/udhcpd.leases
    udhcpd /etc/udhcpd.conf
    telnetd -l /bin/sh -p 23
    log "USB RNDIS UP: usb0=192.168.42.129 (DHCP + telnetd :23 + httpd :80)"
}

setup_usb_gadget

# --- Dump live diagnostic snapshot to HTTPd (:80) AND eMMC userdata ---
dump_diag() {
    OUT="$1"
    {
        echo "=== XIAOMOCAM STAGE 2 ARM64 MAINLINE DIAGNOSTIC ==="
        echo "UNAME: $(uname -a)"
        echo "CMDLINE: $(cat /proc/cmdline)"
        echo "UPTIME: $(cat /proc/uptime)"
        echo ""
        echo "--- CPUs ---"
        cat /proc/cpuinfo
        echo ""
        echo "--- MEMORY ---"
        free -m
        echo ""
        echo "--- PARTITIONS ---"
        cat /proc/partitions
        echo ""
        echo "--- I2C BUSES & DEVICES ---"
        ls -la /sys/bus/i2c/devices/ 2>&1
        for bus in 0 1 2 3; do
            if [ -e "/dev/i2c-$bus" ]; then
                echo "[i2cdetect -y -r $bus]"
                i2cdetect -y -r "$bus" 2>&1 || true
            fi
        done
        echo ""
        echo "--- LEDS / INPUT / REGULATORS / UDC / NET ---"
        ls -la /sys/class/leds/ /sys/class/input/ /sys/class/udc/ /sys/class/net/ 2>&1
        ip addr 2>&1 || ifconfig -a 2>&1
        echo ""
        echo "--- DMESG ---"
        dmesg
    } > "$OUT" 2>&1
}

# --- Boot straight into 64-bit ARM64 Debian 13 (Trixie) if deployed at /data/debian-arm64 ---
sleep 1
for i in 1 2 3 4 5; do
    [ -b /dev/mmcblk0p22 ] && break
    usleep 200000 2>/dev/null || sleep 1
done

if [ -b /dev/mmcblk0p22 ] && mount -t ext4 -o rw /dev/mmcblk0p22 /mnt/data 2>/dev/null; then
    if [ -x /mnt/data/debian-arm64/sbin/init ] && [ ! -e /mnt/data/stage2_rescue ]; then
        log "Found 64-bit Debian 13 ARM64 rootfs at /data/debian-arm64 -> switching root to systemd!"
        mount --bind /mnt/data/debian-arm64 /newroot
        mkdir -p /newroot/mnt/userdata
        mount --bind /mnt/data /newroot/mnt/userdata
        mount --move /dev /newroot/dev 2>/dev/null || true
        mount --move /proc /newroot/proc 2>/dev/null || true
        mount --move /sys /newroot/sys 2>/dev/null || true
        exec /bin/switch_root /newroot /sbin/init
    fi
    dump_diag /mnt/data/stage2_boot.log
    sync
    umount /mnt/data
fi

dump_diag /var/www/index.txt
httpd -p 80 -h /var/www

log "Bringup init complete — dropping to interactive console shell."
while true; do
    /bin/sh
    sleep 1
done
INITEOF
chmod 0755 "$ROOT/init"

echo "[3/3] Packing initramfs-arm64.cpio.gz..."
(cd "$ROOT" && find . | cpio -H newc -o --quiet | gzip -9 > "$OUT_DIR/initramfs-arm64.cpio.gz")
ls -lh "$OUT_DIR/initramfs-arm64.cpio.gz"
