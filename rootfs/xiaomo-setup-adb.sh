#!/system/bin/sh
DEBIAN="/data/debian"
if [ ! -x "$DEBIAN/usr/local/bin/xiaomo-setup" ]; then
    echo "xiaomo-setup not found in $DEBIAN yet. Check /data/media/0/debian_boot.log"
    exit 1
fi
unset LD_PRELOAD LD_LIBRARY_PATH ANDROID_ROOT ANDROID_DATA ANDROID_ASSETS ANDROID_BOOTLOGO
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root
export TERM=${TERM:-xterm-256color}
export LANG=C.UTF-8
export LC_ALL=C.UTF-8
exec /system/bin/chroot "$DEBIAN" /usr/local/bin/xiaomo-setup "$@"
