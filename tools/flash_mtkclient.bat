@echo off
setlocal
cd /d "%~dp0"

set "TOOLS_DIR=%~dp0..\tools"
if exist "%~dp0tools\mtkclient\mtk.py" set "TOOLS_DIR=%~dp0tools"
set "PATH=%TOOLS_DIR%\bin;%TOOLS_DIR%\mtkclient;%TOOLS_DIR%\platform-tools;%PATH%"
set "MTK_PY=%TOOLS_DIR%\mtkclient\mtk.py"

echo ========================================================================
echo   XiaomoCamera (MT6737T) Self-Healing Debian 11 Final Firmware Flasher
echo ========================================================================
echo.

if not exist "boot.img" (
    echo [ERROR] Missing boot.img in %~dp0
    pause
    exit /b 1
)
if not exist "system.img" (
    echo [ERROR] Missing system.img in %~dp0
    pause
    exit /b 1
)
if not exist "pgpt.bin" (
    echo [ERROR] Missing pgpt.bin in %~dp0
    pause
    exit /b 1
)
if not exist "gpt_backup.bin" (
    echo [ERROR] Missing gpt_backup.bin in %~dp0
    pause
    exit /b 1
)

sc query UsbDk >nul 2>&1
if errorlevel 1 (
    echo [INFO] UsbDk driver not detected. Please install UsbDk first!
    if exist "%TOOLS_DIR%\UsbDk_1.0.22_x64.msi" start "" msiexec /i "%TOOLS_DIR%\UsbDk_1.0.22_x64.msi"
    pause
    exit /b 1
)
echo [OK] UsbDk driver service detected.
echo.
echo This ONE-CLICK BROM session will:
echo   1. Backup unique factory partitions (seccfg/proinfo/nvram/nvdata/protect1/protect2)
echo   2. Unlock Bootloader (da seccfg unlock)
echo   3. Flash boot.img (16 MiB) + self-healing system.img (384 MiB w/ debian.tar.xz)
echo   4. Repartition GPT (Primary + Backup): system=384 MiB, cache=16 MiB, userdata=6.74 GiB
echo   5. Clear metadata/cache/userdata headers for clean ext4 auto-format & first-boot extract
echo   6. Reboot automatically
echo.
echo [!] WARNING: User data on internal storage will be formatted (factory calibration is preserved).
echo [!] TIP: Press Enter FIRST so mtkclient waits, THEN connect POWERED-OFF camera via USB!
pause

if not exist backup_unique mkdir backup_unique

python "%MTK_PY%" --preloader "%~dp0preloader.bin" multi "r seccfg,proinfo,nvram,nvdata,protect1,protect2 backup_unique\seccfg.bin,backup_unique\proinfo.bin,backup_unique\nvram.bin,backup_unique\nvdata.bin,backup_unique\protect1.bin,backup_unique\protect2.bin;da seccfg unlock;w boot,system boot.img,system.img;wo 0 17408 pgpt.bin;wo 7818165760 16896 gpt_backup.bin;ess 284672 2048;ess 1073152 2048;ess 1105920 2048;reset"
if errorlevel 1 (
    echo.
    echo [ERROR] Flashing failed! Check the log above.
    pause
    exit /b 1
)

echo.
echo ========================================================================
echo   FLASH COMPLETE!
echo   First boot takes ~60-90 seconds to format userdata (6.74 GiB),
echo   auto-extract Debian 11 from /system/etc/xiaomo/debian.tar.xz, and start services.
echo.
echo   - Offline AP Hotspot : Xiaomo-AP  ->  http://192.168.50.1:8080/
echo   - USB Camera Stream  : http://192.168.42.129:8081/video (or adb forward tcp:8081 tcp:8081)
echo   - USB Debian Shell   : adb shell debian
echo   - SSH / VNC Password : root / xiaomo  (VNC :5901)
echo ========================================================================
pause
