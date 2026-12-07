<#
.SYNOPSIS
    Fast ADB upgrade helper for already-unlocked & repartitioned XiaomoCamera (MT6737T).
    Flashes boot.img (xiaomo-camd + ramdisk) and/or updates live Debian userspace files.
#>
param(
    [string]$FirmwareDir = ".",
    [string]$Adb = "adb",
    [switch]$UpdateSystemBackup
)

$ErrorActionPreference = "Stop"
$bootImg = Join-Path $FirmwareDir "boot.img"
if (-not (Test-Path $bootImg)) {
    throw "boot.img not found in $FirmwareDir"
}

Write-Host "[1/3] Waiting for ADB device..."
& $Adb wait-for-device

Write-Host "[2/3] Flashing boot.img (16 MiB) to eMMC boot partition..."
& $Adb push $bootImg /data/local/tmp/boot_upgrade.img
& $Adb shell 'dd if=/data/local/tmp/boot_upgrade.img of=/dev/block/platform/mtk-msdc.0/11230000.msdc0/by-name/boot bs=65536 && sync && rm -f /data/local/tmp/boot_upgrade.img'

if ($UpdateSystemBackup) {
    $tarXz = Join-Path $FirmwareDir "debian-armhf.tar.xz"
    if (-not (Test-Path $tarXz)) {
        throw "debian-armhf.tar.xz not found in $FirmwareDir"
    }
    Write-Host "[2b/3] Updating /system/etc/xiaomo/debian.tar.xz self-healing archive..."
    & $Adb push $tarXz /data/local/tmp/debian.tar.xz
    & $Adb shell 'mount -o remount,rw /system && mv /data/local/tmp/debian.tar.xz /system/etc/xiaomo/debian.tar.xz && chmod 644 /system/etc/xiaomo/debian.tar.xz && sync && mount -o remount,ro /system'
}

Write-Host "[3/3] Rebooting camera..."
& $Adb reboot
Write-Host "[OK] Upgrade complete!"
