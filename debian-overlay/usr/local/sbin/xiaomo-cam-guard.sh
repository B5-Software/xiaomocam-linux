#!/bin/bash
# /usr/local/sbin/xiaomo-cam-guard.sh
# Prevents Android system_server (UsbDeviceManager / WifiService) from stealing USB ADB or wlan0
# whenever on-demand MTK Camera HAL (sys.mox.android_hal=1) is active!
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
PID_FILE="/run/xiaomo-cam-guard.pid"
echo $$ > "$PID_FILE"
trap 'rm -f "$PID_FILE"' EXIT

WANT_USB="${1:-adb}"
case "$WANT_USB" in
    rndis) USB_CFG="rndis,adb" ;;
    mtp)   USB_CFG="mtp,adb" ;;
    *)     USB_CFG="adb" ;;
esac

# Give Android services time to boot while relentlessly protecting ADB & Debian wlan0
i=0
while [ -f /run/xiaomo-cam-hal.on ]; do
    # 1. Keep USB ADB alive at all costs!
    FUNCS=$(cat /sys/class/android_usb/android0/functions 2>/dev/null)
    case "$FUNCS" in
        *ffs*|*adb*) ;;
        *)
            /system/bin/setprop persist.sys.usb.config "$USB_CFG" 2>/dev/null
            /system/bin/setprop sys.usb.config "$USB_CFG" 2>/dev/null
            /system/bin/setprop ctl.start adbd 2>/dev/null
            ;;
    esac

    # 2. Boot-time CameraActivity launch + zero-CPU passive monitor (NEVER spam am start!)
    if [ $i -eq 8 ] || [ $i -eq 16 ] || [ $i -eq 26 ] || ([ $i -ge 30 ] && [ $((i % 6)) -eq 0 ]); then
        if ! pgrep -f "com.acedia.camera2" >/dev/null 2>&1; then
            /system/bin/setprop sys.mox.cam_launch 1 2>/dev/null || true
            sleep 1
            /system/bin/setprop sys.mox.cam_launch 0 2>/dev/null || true
            sleep 8
        fi
    fi

    # 3. Stop Android's wpa_supplicant if Android tries to spawn it
    /system/bin/setprop ctl.stop wpa_supplicant 2>/dev/null || true

    # 4. If Android WifiService reset /dev/wmtWifi or wlan0 lost IP, restore Debian Wi-Fi + AP!
    if [ $i -eq 12 ] || [ $i -eq 25 ]; then
        if [ ! -d /sys/class/net/wlan0 ] && [ -e /dev/wmtWifi ]; then
            echo 1 > /dev/wmtWifi 2>/dev/null || true
            sleep 2
        fi
        if ! ip -4 addr show wlan0 2>/dev/null | grep -q "inet "; then
            /usr/local/bin/xiaomo-setup wifi on >/dev/null 2>&1 &
            /usr/local/bin/xiaomo-setup ap restart >/dev/null 2>&1 &
        fi
    fi

    i=$((i + 1))
    if [ $i -lt 30 ]; then sleep 1.5; else sleep 5; fi
done
