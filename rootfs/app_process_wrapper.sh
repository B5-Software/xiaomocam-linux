#!/system/bin/sh
# /sbin/app_process (PATH precedes /system/bin for adb shell `app_process`, leaving /system/bin/app_process32 untouched for zygote!)
IS_SCRCPY=0
for arg in "$@"; do
    case "$arg" in
        *com.genymobile.scrcpy.Server*) IS_SCRCPY=1 ;;
    esac
done

if [ "$IS_SCRCPY" = "1" ] && [ -x /data/debian/usr/local/sbin/xiaomo-scrcpy-server.py ]; then
    if [ ! -f /data/debian/run/xiaomo-scrcpy.disabled ]; then
        unset LD_PRELOAD LD_LIBRARY_PATH ANDROID_ROOT ANDROID_DATA ANDROID_ASSETS ANDROID_BOOTLOGO CLASSPATH
        export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
        export HOME=/root
        export DISPLAY=:1
        export LANG=C.UTF-8
        exec /system/bin/chroot /data/debian /usr/local/sbin/xiaomo-scrcpy-server.py "$@"
    fi
fi

exec /system/bin/app_process "$@"
