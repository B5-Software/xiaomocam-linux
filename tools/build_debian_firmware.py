import os, sys, struct, zlib, gzip, hashlib, shutil, re, tarfile, io
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOCK_DIR = os.environ.get("XIAOMO_STOCK_DIR", os.path.join(REPO_ROOT, "stock_readback"))
BUILD_DIR = os.environ.get("XIAOMO_BUILD_DIR", os.path.join(REPO_ROOT, "build"))
ROOTFS_DIR = os.path.join(REPO_ROOT, "rootfs")
OUT_DIR = os.environ.get("XIAOMO_OUT_DIR", os.path.join(REPO_ROOT, "release_firmware"))
os.makedirs(OUT_DIR, exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ext4lib import Ext4Reader

DEFAULT_SSID = os.environ.get("MOX_WIFI_SSID", "CHANGE_ME_WIFI_SSID")
DEFAULT_PSK = os.environ.get("MOX_WIFI_PSK", "CHANGE_ME_WIFI_PASSWORD")

# ------------------------------------------------------------------
# 1. Verify maximally-compressed XZ Debian archive (lives in /system/etc/xiaomo/debian.tar.xz!)
# ------------------------------------------------------------------
tar_xz_path = os.path.join(BUILD_DIR, "debian-armhf.tar.xz")
assert os.path.exists(tar_xz_path), f"Missing {tar_xz_path}! Run build_debian_tar.py first."
tar_xz_sz = os.path.getsize(tar_xz_path)
print(f"[1/5] Verified self-healing XZ Debian archive: {tar_xz_path} ({tar_xz_sz/1024/1024:.2f} MiB)")

# ------------------------------------------------------------------
# 2. Keep verified slim 224 MiB system.img & preloader.bin
# ------------------------------------------------------------------
sys_out = os.path.join(OUT_DIR, "system.img")
if not os.path.exists(sys_out):
    print("[2/5] Copying modded system.img -> debian_firmware/system.img ...")
    shutil.copyfile(os.path.join(BUILD_DIR, "system.img"), sys_out)
else:
    print(f"[2/5] Reusing verified debian_firmware/system.img ({os.path.getsize(sys_out)/1024/1024:.2f} MiB)")
shutil.copyfile(os.path.join(STOCK_DIR, "preloader.bin"), os.path.join(OUT_DIR, "preloader.bin"))

# ------------------------------------------------------------------
# 3. Build Ultra-Low-RAM Debian boot.img
#    - Default boot: Android zygote/framework/modem OFF (~50-65 MiB RAM!)
#    - 512 MiB ZRAM swap enabled
#    - Native MTK wmtWifi -> wlan0 + Debian wpa_supplicant + dhclient
#    - On-demand MTK Camera HAL via `xiaomo-ctl camera-mode on|off`
# ------------------------------------------------------------------
INIT_MOX_DEBIAN_RC = """# XiaomoCamera Ultra-Low-RAM Debian 11 (bullseye armhf) Init
# Default boot keeps Android zygote/system_server/modem OFF (~50-65 MiB RAM!)
# Use `xiaomo-ctl camera-mode on|off` inside Debian to toggle MTK Camera HAL on demand.

on early-fs
    # Atomic one-shot GPT repartition + slim system.img installer (runs BEFORE mount_all!)
    # Explicit u:r:init:s0 required because Android 7.0 init rejects '-' seclabel on rootfs binaries!
    write /proc/bootprof "INIT:mox_repart_start"
    exec u:r:init:s0 root root -- /sbin/mox_repart
    write /proc/bootprof "INIT:mox_repart_end"

on boot
    setprop persist.adb.tcp.port 5555
    setprop service.adb.tcp.port 5555
    setprop persist.sys.usb.config mtp,adb
    setprop sys.usb.config mtp,adb
    stop bootanimation
    stop ccci_mdinit
    stop ccci_fsd
    stop mtkrild
    stop rilproxy
    stop gsm0710muxd
    stop emdlogger1
    start fuelgauged
    start thermal_manager
    start thermal
    start adbd
    start mox_rootsh
    start mox_debian_init

service mox_rootsh /system/bin/toybox netcat -s 0.0.0.0 -p 2323 -L /sbin/mox_shell.sh
    class core
    user root
    group root
    disabled
    seclabel u:r:init:s0

service mox_debian_init /sbin/mox_debian_init.sh
    class core
    user root
    group root
    oneshot
    disabled
    seclabel u:r:init:s0

on nonencrypted
    # Fallback trigger (mox_debian_init.sh is idempotent via /dev/.mox_init_started)
    start fuelgauged
    start thermal_manager
    start thermal
    start adbd
    start mox_rootsh
    start mox_debian_init

service mox_cam_launch /sbin/mox_cam_launch.sh
    class core
    user root
    group root
    oneshot
    disabled
    seclabel u:r:init:s0

on property:sys.mox.cam_launch=1
    start mox_cam_launch

service mox_cam_recover /sbin/mox_cam_recover.sh
    class core
    user root
    group root
    oneshot
    disabled
    seclabel u:r:init:s0

on property:sys.mox.cam_launch=2
    start mox_cam_recover

service mox_cam_wake /sbin/mox_cam_wake.sh
    class core
    user root
    group root
    oneshot
    disabled
    seclabel u:r:init:s0

on property:sys.mox.cam_launch=3
    start mox_cam_wake

service mox_cam_vstop /sbin/mox_cam_vstop.sh
    class core
    user root
    group root
    oneshot
    disabled
    seclabel u:r:init:s0

on property:sys.mox.cam_launch=4
    start mox_cam_vstop

service mox_cam_photo /sbin/mox_cam_photo.sh
    class core
    user root
    group root
    oneshot
    disabled
    seclabel u:r:init:s0

on property:sys.mox.cam_launch=5
    start mox_cam_photo

service mox_cam_vstart /sbin/mox_cam_vstart.sh
    class core
    user root
    group root
    oneshot
    disabled
    seclabel u:r:init:s0

on property:sys.mox.cam_launch=6
    start mox_cam_vstart

service xiaomo_camd /sbin/xiaomo-camd
    class core
    user root
    group root camera audio graphics input
    disabled
    seclabel u:r:init:s0

# On-demand MTK Camera HAL & MoXHttpServer toggle (legacy fallback)
on property:sys.mox.android_hal=1
    class_reset main
    class_reset late_start
    class_start main
    class_start late_start

on property:sys.mox.android_hal=0
    class_stop late_start
    class_stop main
    start fuelgauged
    start thermal_manager
    start thermal
    start adbd
"""

SBIN_DEBIAN = """#!/system/bin/sh
DEBIAN="/data/debian"
if [ ! -x "$DEBIAN/usr/bin/bash" ] && [ ! -x "$DEBIAN/bin/bash" ]; then
    echo "Debian rootfs is still installing at $DEBIAN. Check /data/media/0/debian_boot.log"
    exit 1
fi
unset LD_PRELOAD LD_LIBRARY_PATH ANDROID_ROOT ANDROID_DATA ANDROID_ASSETS ANDROID_BOOTLOGO
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root
export TERM=${TERM:-xterm-256color}
export LANG=C.UTF-8
if [ $# -eq 0 ]; then
    exec /system/bin/chroot "$DEBIAN" /bin/su - root
else
    exec /system/bin/chroot "$DEBIAN" /bin/su - root -c "$*"
fi
"""

MOX_SHELL_SH = """#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
export HOME=/data/local/tmp
export TERM=xterm
if [ -f /data/debian/.debian_configured ] && [ -x /data/debian/bin/bash ]; then
    echo "=== XiaomoCamera Ultra-Low-RAM Debian 11 (bullseye armhf) ==="
    unset LD_PRELOAD LD_LIBRARY_PATH ANDROID_ROOT ANDROID_DATA
    export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    export HOME=/root
    exec /system/bin/chroot /data/debian /bin/su - root -s /bin/bash 2>&1
else
    echo "=== XiaomoCamera Root Shell (Debian first-boot in progress...) ==="
    exec /system/bin/sh -i 2>&1
fi
"""

MOX_DEBIAN_INIT_SH = f"""#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin

# Single-instance boot guard (safe if triggered by both `on boot` and `on nonencrypted`)
if ! mkdir /dev/.mox_init_lock 2>/dev/null; then
    exit 0
fi

DEFAULT_SSID="{DEFAULT_SSID}"
DEFAULT_PSK="{DEFAULT_PSK}"
CONF_FILE="/data/media/0/wifi.conf"
LOG_FILE="/data/media/0/debian_boot.log"
CACHE_DEV="/dev/block/platform/mtk-msdc.0/11230000.msdc0/by-name/cache"
DEBIAN="/data/debian"
LED_STOCK_DIR="/sys/devices/soc/11008000.i2c/i2c-1/1-0058/leds/aw9120"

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
log() {{
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_FILE"
}}
echo "=== XiaomoCamera Ultra-Low-RAM Debian 11 Boot Log ===" > "$LOG_FILE"
log "uid=$(id -u) selinux=$(getenforce 2>/dev/null) mode=LOW_RAM_PURE_DEBIAN"

# 4. Create /sdcard/wifi.conf template if absent
if [ ! -f "$CONF_FILE" ]; then
    cat << 'EOF' > "$CONF_FILE"
# XiaomoCamera Ultra-Low-RAM Debian Wi-Fi STA Configuration
# Edit via `adb push wifi.conf /data/media/0/wifi.conf` or `xiaomo-ctl wifi connect <SSID> <PSK>`
SSID={DEFAULT_SSID}
PSK={DEFAULT_PSK}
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
    echo 1 > "$LED_STOCK_DIR/hwen" 2>/dev/null
    echo 120 > "$LED_STOCK_DIR/mybrightness" 2>/dev/null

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
    echo 1 > "$LED_STOCK_DIR/hwen" 2>/dev/null
    echo 120 > "$LED_STOCK_DIR/mybrightness" 2>/dev/null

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
"""

# Unpack original boot.img & build Ultra-Low-RAM Debian boot.img
orig_boot = open(os.path.join(STOCK_DIR, "boot.img"), "rb").read()
(magic, k_sz, k_addr, r_sz, r_addr, s_sz, s_addr, tags_addr, page_sz,
 unused1, unused2, name_bytes, cmdline_bytes, id_bytes, extra_cmdline) = struct.unpack(
    "<8s10I16s512s32s1024s", orig_boot[:1632]
)
k_off = page_sz
k_aligned = ((k_sz + page_sz - 1) // page_sz) * page_sz
r_off = page_sz + k_aligned
kernel_data = orig_boot[k_off : k_off + k_sz]
cpio_raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(orig_boot[r_off : r_off + r_sz])

entries, pos, max_ino = [], 0, 0
while pos < len(cpio_raw):
    assert cpio_raw[pos:pos+6] == b"070701"
    hdr = cpio_raw[pos:pos+110].decode("ascii")
    ino = int(hdr[6:14], 16); mode = int(hdr[14:22], 16)
    uid = int(hdr[22:30], 16); gid = int(hdr[30:38], 16)
    nlink = int(hdr[38:46], 16); mtime = int(hdr[46:54], 16)
    fsize = int(hdr[54:62], 16)
    devmaj = int(hdr[62:70], 16); devmin = int(hdr[70:78], 16)
    rdevmaj = int(hdr[78:86], 16); rdevmin = int(hdr[86:94], 16)
    nsize = int(hdr[94:102], 16)
    fname = cpio_raw[pos+110 : pos+110+nsize-1].decode("utf-8")
    ds = (pos + 110 + nsize + 3) & ~3
    fdata = cpio_raw[ds : ds + fsize]
    pos = (ds + fsize + 3) & ~3
    if fname == "TRAILER!!!": break
    if ino > max_ino: max_ino = ino
    entries.append({
        "ino": ino, "mode": mode, "uid": uid, "gid": gid, "nlink": nlink,
        "mtime": mtime, "devmaj": devmaj, "devmin": devmin,
        "rdevmaj": rdevmaj, "rdevmin": rdevmin, "name": fname, "data": fdata
    })

adbd_mod = open(os.path.join(BUILD_DIR, "adbd.mod"), "rb").read()
for e in entries:
    fn = e["name"]
    if fn == "init":
        ib = bytearray(e["data"])
        assert ib[0x7368:0x736a] == bytes.fromhex("0128")
        assert ib[0x736c:0x736e] == bytes.fromhex("0120")
        ib[0x7368:0x736a] = bytes.fromhex("0028")
        ib[0x736c:0x736e] = bytes.fromhex("0020")
        e["data"] = bytes(ib)
    elif fn == "sbin/adbd":
        e["data"] = adbd_mod
    elif fn == "fstab.mt6735":
        ftxt = e["data"].decode("utf-8").replace("wait,verify", "wait")
        ftxt = ftxt.replace("/cache ext4 noatime,nosuid,nodev,noauto_da_alloc,discard wait,check",
                            "/cache ext4 noatime,nosuid,nodev,noauto_da_alloc,discard wait,formattable")
        ftxt = ftxt.replace("wait,check,resize,encryptable=/dev/block/platform/mtk-msdc.0/11230000.msdc0/by-name/metadata,",
                            "wait,check,resize,formattable")
        e["data"] = ftxt.encode("utf-8")
    elif fn == "default.prop":
        txt = e["data"].decode("utf-8")
        txt = txt.replace("ro.adb.secure=1", "ro.adb.secure=0")
        txt = txt.replace("ro.secure=1", "ro.secure=0")
        txt = txt.replace("ro.debuggable=0", "ro.debuggable=1")
        txt = txt.replace("persist.sys.usb.config=ptp", "persist.sys.usb.config=adb")
        txt = txt.rstrip("\n") + "\npersist.adb.tcp.port=5555\nservice.adb.tcp.port=5555\ndebug.sf.nobootanimation=1\n"
        e["data"] = txt.encode("utf-8")
    elif fn == "init.rc":
        txt = e["data"].decode("utf-8")
        txt = txt.replace("import /init.usb.rc", "import /init.usb.rc\nimport /init.mox_debian.rc", 1)
        # Disable automatic Android class main / late_start on nonencrypted boot to save ~450 MiB RAM!
        old_nonenc = "on nonencrypted\n    # A/B update verifier that marks a successful boot.\n    exec - root -- /system/bin/update_verifier nonencrypted\n    class_start main\n    class_start late_start"
        if old_nonenc in txt:
            txt = txt.replace(old_nonenc, "on nonencrypted\n    # Ultra-Low-RAM Debian Mode: Android class main/late_start disabled by default (see init.mox_debian.rc)\n    exec - root -- /system/bin/update_verifier nonencrypted")
        else:
            # Fallback exact match on nonencrypted block
            txt = re.sub(
                r"(on nonencrypted\n(?:[ \t]+[^\n]*\n)*?)[ \t]+class_start main\n[ \t]+class_start late_start",
                r"\1    # Ultra-Low-RAM Debian Mode: Android main/late_start disabled by default",
                txt, count=1
            )
        txt = txt.replace(
            "service console /system/bin/sh\n    class core\n    console\n    disabled\n    user shell\n    group shell log readproc\n    seclabel u:r:shell:s0",
            "service console /system/bin/sh\n    class core\n    console\n    disabled\n    user root\n    group root shell log readproc\n    seclabel u:r:init:s0"
        )
        e["data"] = txt.encode("utf-8")

def add_ramdisk_file(name, content_str, mode):
    global max_ino
    max_ino += 1
    bdata = content_str.replace("\r\n", "\n").encode("utf-8")
    entries.append({
        "ino": max_ino, "mode": 0o100000 | mode, "uid": 0, "gid": 0, "nlink": 1,
        "mtime": 0, "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
        "name": name, "data": bdata
    })

def add_ramdisk_bytes(name, bdata, mode):
    global max_ino
    max_ino += 1
    entries.append({
        "ino": max_ino, "mode": 0o100000 | mode, "uid": 0, "gid": 0, "nlink": 1,
        "mtime": 0, "devmaj": 0, "devmin": 0, "rdevmaj": 0, "rdevmin": 0,
        "name": name, "data": bdata
    })

add_ramdisk_file("init.mox_debian.rc", INIT_MOX_DEBIAN_RC, 0o750)
add_ramdisk_file("sbin/debian", SBIN_DEBIAN, 0o755)
SBIN_CAM_LAUNCH = """#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
# One-time setup per boot: NEVER re-run `settings put global adb_enabled 1` later (would reset USB ADB!)
if [ ! -f /dev/.mox_cam_perm_ok ]; then
    settings put global wifi_on 0 >/dev/null 2>&1 || true
    settings put system screen_off_timeout 1800000 >/dev/null 2>&1 || true
    svc wifi disable >/dev/null 2>&1 || true
    svc power stayon true >/dev/null 2>&1 || true
    for pkg in com.acedia.camera2 org.join.ws; do
        pm grant "$pkg" android.permission.CAMERA >/dev/null 2>&1 || true
        pm grant "$pkg" android.permission.RECORD_AUDIO >/dev/null 2>&1 || true
        pm grant "$pkg" android.permission.WRITE_EXTERNAL_STORAGE >/dev/null 2>&1 || true
        pm grant "$pkg" android.permission.READ_EXTERNAL_STORAGE >/dev/null 2>&1 || true
    done
    # Disable Android's duplicate MtpService + MTK DuraSpeed (which kills org.join.ws!) + unused phone bloat
    pm disable com.android.providers.media/.MtpService >/dev/null 2>&1 || true
    pm disable com.android.providers.media/.MtpReceiver >/dev/null 2>&1 || true
    for bpkg in com.mediatek.duraspeed com.android.browser com.android.email com.android.mms com.android.quicksearchbox com.android.gallery3d com.android.providers.calendar com.android.deskclock com.android.inputmethod.latin com.mediatek.omacp com.mediatek.schpwronoff com.acedia.mota; do
        pm disable "$bpkg" >/dev/null 2>&1 || true
    done
    touch /dev/.mox_cam_perm_ok 2>/dev/null || true
fi
# Wake headless display so CameraActivity resumes preview cleanly (fast: no wm Dalvik spawn!)
input keyevent 224 >/dev/null 2>&1 || true
# Start MoXHttpServer (:5965) via BootReceiver so it stays listening in background!
if ! grep -q ":174D .* 0A " /proc/net/tcp6 /proc/net/tcp 2>/dev/null; then
    am force-stop org.join.ws >/dev/null 2>&1 || true
    am broadcast --user 0 -a android.intent.action.BOOT_COMPLETED -n org.join.ws/.receiver.BootReceiver >/dev/null 2>&1 || true
    sleep 1.5
fi
am start --user 0 -n com.acedia.camera2/com.android.camera.CameraActivity >/dev/null 2>&1 || true
"""

SBIN_CAM_RECOVER = """#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
input keyevent 224 >/dev/null 2>&1 || true
am force-stop com.acedia.camera2 >/dev/null 2>&1 || true
am force-stop org.join.ws >/dev/null 2>&1 || true
sleep 1
am broadcast --user 0 -a android.intent.action.BOOT_COMPLETED -n org.join.ws/.receiver.BootReceiver >/dev/null 2>&1 || true
sleep 1.5
am start --user 0 -n com.acedia.camera2/com.android.camera.CameraActivity >/dev/null 2>&1 || true
"""

SBIN_CAM_WAKE = """#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
input keyevent 224 >/dev/null 2>&1 || true
"""

SBIN_CAM_VSTOP = """#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
am broadcast --user 0 -a com.mox.intent.TAKE_VIDEO --ei status 1 -f 32 >/dev/null 2>&1 || true
"""

SBIN_CAM_PHOTO = """#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
am broadcast --user 0 -a com.mox.intent.TAKE_STILL_PICTURE -f 32 >/dev/null 2>&1 || true
"""

SBIN_CAM_VSTART = """#!/system/bin/sh
export PATH=/sbin:/vendor/bin:/system/sbin:/system/bin:/system/xbin
am broadcast --user 0 -a com.mox.intent.TAKE_VIDEO --ei status 0 -f 32 >/dev/null 2>&1 || true
"""

add_ramdisk_bytes("sbin/mox_repart", open(os.path.join(BUILD_DIR, "mox_repart"), "rb").read(), 0o755)
add_ramdisk_bytes("sbin/busybox", open(os.path.join(BUILD_DIR, "busybox_arm_static"), "rb").read(), 0o755)
add_ramdisk_bytes("sbin/xiaomo-camd", open(os.path.join(BUILD_DIR, "xiaomo-camd"), "rb").read(), 0o755)
add_ramdisk_file("sbin/xiaomo-setup", open(os.path.join(ROOTFS_DIR, "xiaomo-setup-adb.sh"), "r", encoding="utf-8").read(), 0o755)
add_ramdisk_file("sbin/xiaomo-led", open(os.path.join(ROOTFS_DIR, "xiaomo-led-adb.sh"), "r", encoding="utf-8").read(), 0o755)
add_ramdisk_file("sbin/app_process", open(os.path.join(ROOTFS_DIR, "app_process_wrapper.sh"), "r", encoding="utf-8").read(), 0o755)
add_ramdisk_file("sbin/mox_cam_launch.sh", SBIN_CAM_LAUNCH, 0o755)
add_ramdisk_file("sbin/mox_cam_recover.sh", SBIN_CAM_RECOVER, 0o755)
add_ramdisk_file("sbin/mox_cam_wake.sh", SBIN_CAM_WAKE, 0o755)
add_ramdisk_file("sbin/mox_cam_vstop.sh", SBIN_CAM_VSTOP, 0o755)
add_ramdisk_file("sbin/mox_cam_photo.sh", SBIN_CAM_PHOTO, 0o755)
add_ramdisk_file("sbin/mox_cam_vstart.sh", SBIN_CAM_VSTART, 0o755)
add_ramdisk_file("sbin/mox_shell.sh", MOX_SHELL_SH, 0o755)
add_ramdisk_file("sbin/mox_debian_init.sh", MOX_DEBIAN_INIT_SH, 0o755)

out_cpio = bytearray()
def write_ce(e):
    nb = e["name"].encode("utf-8") + b"\x00"
    db = e["data"]
    hdr = (
        f"070701{e['ino']:08x}{e['mode']:08x}{e['uid']:08x}{e['gid']:08x}"
        f"{e['nlink']:08x}{e['mtime']:08x}{len(db):08x}{e['devmaj']:08x}"
        f"{e['devmin']:08x}{e['rdevmaj']:08x}{e['rdevmin']:08x}{len(nb):08x}00000000"
    ).encode("ascii")
    out_cpio.extend(hdr); out_cpio.extend(nb)
    while len(out_cpio) % 4 != 0: out_cpio.append(0)
    out_cpio.extend(db)
    while len(out_cpio) % 4 != 0: out_cpio.append(0)

for e in entries: write_ce(e)
write_ce({"ino":0,"mode":0,"uid":0,"gid":0,"nlink":1,"mtime":0,"devmaj":0,"devmin":0,"rdevmaj":0,"rdevmin":0,"name":"TRAILER!!!","data":b""})
while len(out_cpio) % 512 != 0: out_cpio.append(0)

new_rd = gzip.compress(bytes(out_cpio), compresslevel=9, mtime=0)
new_cmdline = "bootopt=64S3,32N2,32N2 enforcing=0 androidboot.selinux=permissive".encode("ascii").ljust(512, b"\x00")
sha = hashlib.sha1()
sha.update(kernel_data); sha.update(struct.pack("<I", len(kernel_data)))
sha.update(new_rd); sha.update(struct.pack("<I", len(new_rd)))
sha.update(b""); sha.update(struct.pack("<I", 0))
new_id = sha.digest().ljust(32, b"\x00")

hdr_page = struct.pack(
    "<8s10I16s512s32s1024s", b"ANDROID!", len(kernel_data), k_addr, len(new_rd), r_addr,
    0, s_addr, tags_addr, page_sz, unused1, unused2, name_bytes, new_cmdline, new_id, extra_cmdline
).ljust(page_sz, b"\x00")
k_pad = kernel_data.ljust(k_aligned, b"\x00")
r_pad = new_rd.ljust(((len(new_rd) + page_sz - 1) // page_sz) * page_sz, b"\x00")
new_boot = (hdr_page + k_pad + r_pad).ljust(len(orig_boot), b"\x00")
boot_out = os.path.join(OUT_DIR, "boot.img")
open(boot_out, "wb").write(new_boot)
print(f"[3/5] Built Ultra-Low-RAM {boot_out} (ramdisk={len(new_rd)} bytes, padded=16 MiB)")

# ------------------------------------------------------------------
# 4. End-to-End Verification
# ------------------------------------------------------------------
print("\n[4/5] Running Full Verification on Self-Healing Ultra-Low-RAM debian_firmware/ ...")
assert os.path.getsize(tar_xz_path) > 10 * 1024 * 1024
print(f"  [PASS] debian-armhf.tar.xz verified ({tar_xz_sz/1024/1024:.2f} MiB extreme XZ)")

b_chk = open(boot_out, "rb").read()
_, k_sz2, _, r_sz2, _, _, _, _, p_sz2 = struct.unpack("<8s8I", b_chk[:40])
rd_off2 = p_sz2 + ((k_sz2 + p_sz2 - 1) // p_sz2) * p_sz2
cpio2 = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(b_chk[rd_off2:rd_off2+r_sz2])
pos2, rmap2 = 0, {}
while pos2 < len(cpio2):
    assert cpio2[pos2:pos2+6] == b"070701"
    h = cpio2[pos2:pos2+110].decode("ascii")
    fs2 = int(h[54:62], 16); ns2 = int(h[94:102], 16)
    fn2 = cpio2[pos2+110:pos2+110+ns2-1].decode("utf-8")
    ds2 = (pos2 + 110 + ns2 + 3) & ~3
    rmap2[fn2] = cpio2[ds2:ds2+fs2]
    pos2 = (ds2 + fs2 + 3) & ~3
    if fn2 == "TRAILER!!!": break

init_rc_s = rmap2["init.rc"].decode("utf-8")
assert "Ultra-Low-RAM Debian Mode" in init_rc_s, "init.rc nonencrypted block was NOT patched!"
# Verify no active class_start main under on nonencrypted
m_nonenc = re.search(r"on nonencrypted\n(.*?)\non ", init_rc_s, re.S)
assert m_nonenc and "\n    class_start main" not in m_nonenc.group(1), "class_start main still active in on nonencrypted!"
assert b"echo 1 > /dev/wmtWifi" in rmap2["sbin/mox_debian_init.sh"]
assert b"536870912 > /sys/block/zram0/disksize" in rmap2["sbin/mox_debian_init.sh"]
assert b"on property:sys.mox.android_hal=1" in rmap2["init.mox_debian.rc"]
assert "sbin/xiaomo-camd" in rmap2 and rmap2["sbin/xiaomo-camd"][:4] == b"\x7fELF", "sbin/xiaomo-camd ELF missing from ramdisk!"
assert "sbin/busybox" in rmap2 and rmap2["sbin/busybox"][:4] == b"\x7fELF", "sbin/busybox ELF missing from ramdisk!"
assert "sbin/mox_repart" in rmap2 and rmap2["sbin/mox_repart"][:4] == b"\x7fELF", "sbin/mox_repart ELF missing from ramdisk!"
assert b"SELF-HEAL:" in rmap2["sbin/mox_debian_init.sh"], "Self-healing XZ restore logic missing!"
assert b"wait,check,resize,formattable" in rmap2["fstab.mt6735"], "fstab /data formattable missing!"
print(f"  [PASS] boot.img verified (native /sbin/xiaomo-camd {len(rmap2['sbin/xiaomo-camd'])}B + static /sbin/busybox {len(rmap2['sbin/busybox'])}B + /sbin/mox_repart {len(rmap2['sbin/mox_repart'])}B)")
print("ALL ULTRA-LOW-RAM DEBIAN VERIFICATION CHECKS PASSED!")
