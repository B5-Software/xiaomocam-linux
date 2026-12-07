#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin

# Single-instance boot guard (safe if triggered by both `on boot` and `on nonencrypted`)
if ! mkdir /dev/.mox_init_lock 2>/dev/null; then
    exit 0
fi

DEFAULT_SSID="CHANGE_ME_WIFI_SSID"
DEFAULT_PSK="CHANGE_ME_WIFI_PASSWORD"
CONF_FILE="/data/media/0/wifi.conf"
LOG_FILE="/data/media/0/debian_boot.log"
CACHE_DEV="/dev/block/platform/mtk-msdc.0/11230000.msdc0/by-name/cache"
DEBIAN="/data/debian"
LED_BASE="/sys/devices/soc/11008000.i2c/i2c-1/1-0058/leds/aw9120"

# 1. SELinux permissive + ADB + MTP over USB & TCP 5555
setenforce 0 2>/dev/null
setprop persist.adb.tcp.port 5555
setprop service.adb.tcp.port 5555
setprop persist.sys.usb.config mtp,adb
setprop sys.usb.config mtp,adb
# Note: scrcpy bridge lives cleanly at /sbin/app_process (PATH precedes /system/bin),
# leaving /system/bin/app_process32 (zygote_exec) 100% untouched for Android zygote / Camera HAL!

# 2. Enable 512 MiB ZRAM compressed swap (~1.35 GiB effective RAM!)
if [ -b /dev/block/zram0 ] && [ -w /sys/block/zram0/disksize ]; then
    swapoff /dev/block/zram0 2>/dev/null
    echo 1 > /sys/block/zram0/reset 2>/dev/null
    echo 536870912 > /sys/block/zram0/disksize 2>/dev/null
    mkswap /dev/block/zram0 >/dev/null 2>&1
    swapon /dev/block/zram0 >/dev/null 2>&1
fi

# 3. Ensure /data/media/0 exists
mkdir -p /data/media/0
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_FILE"
}
echo "=== XiaomoCamera Ultra-Low-RAM Debian 11 Boot Log ===" > "$LOG_FILE"
log "uid=$(id -u) selinux=$(getenforce 2>/dev/null) mode=LOW_RAM_PURE_DEBIAN"

# 4. Create /sdcard/wifi.conf template if absent
if [ ! -f "$CONF_FILE" ]; then
    cat << 'EOF' > "$CONF_FILE"
# XiaomoCamera Ultra-Low-RAM Debian Wi-Fi STA Configuration
# Edit via `adb push wifi.conf /data/media/0/wifi.conf` or `xiaomo-ctl wifi connect <SSID> <PSK>`
SSID=CHANGE_ME_WIFI_SSID
PSK=CHANGE_ME_WIFI_PASSWORD
EOF
    log "Created default $CONF_FILE"
fi

# 5. Bring up MTK CONSYS Wi-Fi (wlan0) directly WITHOUT Android WifiService!
w=0
while [ ! -e /dev/wmtWifi ] && [ $w -lt 20 ]; do
    sleep 1
    w=$((w + 1))
done
if [ -e /dev/wmtWifi ]; then
    echo 1 > /dev/wmtWifi 2>>"$LOG_FILE"
    w2=0
    while [ ! -d /sys/class/net/wlan0 ] && [ $w2 -lt 10 ]; do
        sleep 1
        w2=$((w2 + 1))
    done
    if [ -d /sys/class/net/wlan0 ]; then
        ip link set wlan0 up 2>>"$LOG_FILE"
        log "MTK CONSYS Wi-Fi driver initialized: wlan0 is UP (zero Android framework!)"
    else
        log "WARN: /dev/wmtWifi written, waiting for wlan0 timed out"
    fi
else
    log "WARN: /dev/wmtWifi not ready yet"
fi

# 6. First-boot Debian extraction from cache partition (if MOXDEB01 present)
MAGIC=$(dd if="$CACHE_DEV" bs=8 count=1 2>/dev/null | tr -d '\\0\\r\\n')
if [ "$MAGIC" = "MOXDEB01" ]; then
    BLOCKS=$(dd if="$CACHE_DEV" bs=4096 count=1 2>/dev/null | tr -d '\\0' | grep '^BLOCKS=' | cut -d'=' -f2)
    log "Detected MOXDEB01 Debian payload in cache (BLOCKS=$BLOCKS). Extracting to $DEBIAN ..."
    echo 1 > "$LED_BASE/hwen" 2>/dev/null
    echo 120 > "$LED_BASE/mybrightness" 2>/dev/null

    mkdir -p "$DEBIAN.new"
    rm -rf "$DEBIAN.new"/*
    dd if="$CACHE_DEV" bs=4096 skip=1 count="$BLOCKS" 2>/dev/null | gzip -d -c | tar -xf - -C "$DEBIAN.new" >>"$LOG_FILE" 2>&1
    if [ -x "$DEBIAN.new/usr/bin/bash" ] || [ -x "$DEBIAN.new/bin/bash" ]; then
        for m in dev/pts dev proc sys sdcard system; do
            umount -l "$DEBIAN/$m" 2>/dev/null || true
        done
        rm -rf "$DEBIAN"
        mv "$DEBIAN.new" "$DEBIAN"
        log "Debian rootfs extracted! Reformatting cache back to native ext4..."
        umount /cache 2>/dev/null
        dd if=/dev/zero of="$CACHE_DEV" bs=4096 count=4 2>/dev/null
        make_ext4fs "$CACHE_DEV" >>"$LOG_FILE" 2>&1 || mke2fs -t ext4 -F "$CACHE_DEV" >>"$LOG_FILE" 2>&1
        mount -t ext4 -o noatime,nosuid,nodev,noauto_da_alloc,discard "$CACHE_DEV" /cache 2>/dev/null
        log "Cache partition restored to clean ext4."
    else
        rm -rf "$DEBIAN.new"
        log "ERROR: Extraction failed! Keeping existing $DEBIAN intact."
    fi
fi

# 6b. Self-Healing Debian Integrity Check & Auto-Repair from protected /system/etc/xiaomo/debian.tar.xz!
# Survives physical RESET button / Recovery Wipe Data / corrupted Debian files!
# NOTE: Runs BEFORE /dev is bind-mounted into $DEBIAN, so smoke test uses /usr/bin/bash
# (never Python without /dev/urandom, which would fail Py_Initialize and false-trigger!).
DEBIAN_OK=0
if [ -x "$DEBIAN/usr/bin/bash" ] && [ -x "$DEBIAN/usr/bin/python3" ] \\
   && [ -s "$DEBIAN/usr/local/lib/xiaomo_cfg.py" ] \\
   && [ -s "$DEBIAN/usr/local/sbin/xiaomo-web.py" ] \\
   && [ -s "$DEBIAN/usr/local/sbin/debian-start.sh" ]; then
    if (unset LD_PRELOAD LD_LIBRARY_PATH; /system/bin/chroot "$DEBIAN" /usr/bin/bash -c "exit 0" >/dev/null 2>&1); then
        DEBIAN_OK=1
    fi
fi

if [ "$DEBIAN_OK" != "1" ] && [ -f /system/etc/xiaomo/debian.tar.xz ]; then
    log "SELF-HEAL: Debian missing or corrupted! Auto-restoring from /system/etc/xiaomo/debian.tar.xz ..."
    echo 1 > /sys/devices/soc/11009000.i2c/i2c-2/2-0063/hwen 2>/dev/null
    echo "05 00" > /sys/devices/soc/11009000.i2c/i2c-2/2-0063/reg 2>/dev/null
    echo "01 13" > /sys/devices/soc/11009000.i2c/i2c-2/2-0063/reg 2>/dev/null
    echo 1 > "$LED_BASE/hwen" 2>/dev/null
    echo 120 > "$LED_BASE/mybrightness" 2>/dev/null

    for m in dev/pts dev proc sys sdcard system mnt/extsd; do
        umount -l "$DEBIAN/$m" 2>/dev/null || true
    done
    rm -rf "$DEBIAN.new"
    mkdir -p "$DEBIAN.new"
    /sbin/busybox xzcat /system/etc/xiaomo/debian.tar.xz | /sbin/busybox tar -xf - -C "$DEBIAN.new" >>"$LOG_FILE" 2>&1
    if [ -x "$DEBIAN.new/usr/bin/bash" ] && [ -x "$DEBIAN.new/usr/bin/python3" ]; then
        rm -rf "$DEBIAN"
        mv "$DEBIAN.new" "$DEBIAN"
        sync
        log "SELF-HEAL: Debian 11 restored cleanly from /system/etc/xiaomo/debian.tar.xz!"
    else
        rm -rf "$DEBIAN.new"
        log "SELF-HEAL ERROR: XZ extraction failed!"
    fi
fi

# 6c. Fallback extraction from /data/media/0/debian-armhf.tar.gz if present
if [ ! -x "$DEBIAN/usr/bin/bash" ] && [ ! -x "$DEBIAN/bin/bash" ] && [ -f /data/media/0/debian-armhf.tar.gz ]; then
    log "Detected /data/media/0/debian-armhf.tar.gz. Extracting Debian 11 to $DEBIAN ..."
    mkdir -p "$DEBIAN.new"
    rm -rf "$DEBIAN.new"/*
    gzip -d -c /data/media/0/debian-armhf.tar.gz | tar -xf - -C "$DEBIAN.new" >>"$LOG_FILE" 2>&1
    if [ -x "$DEBIAN.new/usr/bin/bash" ] || [ -x "$DEBIAN.new/bin/bash" ]; then
        rm -rf "$DEBIAN"
        mv "$DEBIAN.new" "$DEBIAN"
        rm -f /data/media/0/debian-armhf.tar.gz
        log "Debian 11 extracted cleanly from /data/media/0/debian-armhf.tar.gz!"
    else
        rm -rf "$DEBIAN.new"
        log "ERROR: Extraction from /data/media/0/debian-armhf.tar.gz failed!"
    fi
fi

# 7. Mount virtual filesystems & launch native Debian 11 (sshd + native wpa_supplicant/dhclient)
if [ -x "$DEBIAN/usr/bin/bash" ] || [ -x "$DEBIAN/bin/bash" ]; then
    mkdir -p "$DEBIAN/proc" "$DEBIAN/sys" "$DEBIAN/dev" "$DEBIAN/dev/pts" "$DEBIAN/sdcard" "$DEBIAN/system" "$DEBIAN/run/sshd" "$DEBIAN/tmp"
    chmod 1777 "$DEBIAN/tmp" 2>/dev/null

    mountpoint -q "$DEBIAN/proc"    || mount -t proc proc "$DEBIAN/proc"
    mountpoint -q "$DEBIAN/sys"     || mount -t sysfs sysfs "$DEBIAN/sys"
    mountpoint -q "$DEBIAN/dev"     || mount -o bind /dev "$DEBIAN/dev"
    mountpoint -q "$DEBIAN/dev/pts" || mount -t devpts devpts "$DEBIAN/dev/pts"
    mountpoint -q "$DEBIAN/sdcard"  || mount -o bind /data/media/0 "$DEBIAN/sdcard"
    mountpoint -q "$DEBIAN/system"  || mount -o bind /system "$DEBIAN/system"

    log "Launching Debian 11 /usr/local/sbin/debian-start.sh ..."
    (
        unset LD_PRELOAD LD_LIBRARY_PATH ANDROID_ROOT ANDROID_DATA ANDROID_ASSETS
        /system/bin/chroot "$DEBIAN" /usr/local/sbin/debian-start.sh
    ) >>"$LOG_FILE" 2>&1
    log "Debian 11 Ultra-Low-RAM startup COMPLETE!"
else
    log "Debian rootfs not installed at $DEBIAN."
fi

# 8. Ensure adbd & port 2323 shell running and dump listening sockets
start adbd 2>/dev/null
start mox_rootsh 2>/dev/null
log "Listening TCP ports:"
netstat -tln 2>/dev/null >> "$LOG_FILE"
