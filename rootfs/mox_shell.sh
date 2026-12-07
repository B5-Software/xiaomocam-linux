#!/system/bin/sh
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
