# XiaomoCamera Stage 2 — Pure 64-Bit Mainline Linux 7.3 + Debian 13 (arm64) Handoff

> **Last updated:** 2026-12-08  
> **Branch:** `stage-2-mainline-arm64` (Repo: `d:\Images_Backups\xiaomocam_readback\xiaomocam-linux`, remote `https://github.com/B5-Software/xiaomocam-linux`)  
> **CRITICAL SAFETY RULE:** NEVER modify Stage 1 (`boot` partition `mmcblk0p7`, `/data/debian`, git branch `main`, tag `stage-1-final`, Release `v1.0.1`) or original readback backups in `d:\Images_Backups\xiaomocam_readback\`. Stage 2 lives 100% non-destructively in `recovery` (`mmcblk0p8`, 16 MiB) and `/data/debian-arm64`.

---

## 1. Current Verified Hardware Status (Live on XiaomoCamera MT6737T)

| Subsystem | Status | Kernel Driver / Node | Live Hardware Verification Notes |
|---|---|---|---|
| **64-bit Kernel** | ✅ **VERIFIED** | Mainline Linux `7.3.0-rc3` (`aarch64`, K64 `Image.gz + DTB`, ~8.09 MiB) | Non-destructive dual-boot via `recovery` (`mmcblk0p8`), fits 16 MiB with ~6.8 MiB free |
| **64-bit Rootfs** | ✅ **VERIFIED** | **Debian 13.8 (Trixie, arm64)** at `/data/debian-arm64` | `switch_root` -> `systemd` (`running`, 0 degraded units, ~96 MiB RAM used / 778 MiB free); OpenSSH 10.0p2 (`root@192.168.42.129`, pass `xiaomo`), Python 3.13.5, FFmpeg 7.1.5, v4l2-ctl 1.30.1, alsa-utils, i2c-tools |
| **4-Core ARMv8 SMP** | ✅ **VERIFIED** | `patches/apply_mt6735_smp.py` (`psci.c` SPM MTCMOS) | All 4 Cortex-A53 cores (`cpu0-3`) online cleanly |
| **4-Core Dynamic CPUFreq** | ✅ **VERIFIED** | `cpufreq-dt` + `patches/apply_mt6735_phase2_extras.py` | `1040 / 1144 / 1248 / 1352 / 1443 MHz` (`1.20..1.30 V`), `/1` postdiv OPPs; `schedutil` boots 1.04 GHz, `performance` hits **1.443 GHz** on all 4 cores |
| **Mali-T720 MP2 GPU** | ✅ **VERIFIED** | Mainline `panfrost` (`13040000.gpu`) + Mesa 25.0.7 | `/dev/dri/card0`, `/dev/dri/renderD128`; `eglinfo -B` confirms `OpenGL 2.1` & `OpenGL ES 2.0` renderer `Mali-T720 (Panfrost)` |
| **Samsung S5K3L8 13MP Sensor** | ✅ **VERIFIED** | `stage2/drivers/s5k3l8.c` + `s5k3l8_regs.h` (`i2c-0 @ 0x10`) | Auto-detects `id=0x30c8 rev=0xb001`; 4-lane MIPI RAW10, 24 MHz CMMCLK0, continuous clock `0xB0A0=0x7D`, V4L2 controls: `exposure`, `analogue_gain`, `test_pattern` |
| **MT6735 ISP 3.0 V4L2 Capture** | ✅ **VERIFIED** | `stage2/drivers/mt6735-cam.c` (`/dev/video0`, `mtk-iommu`) | **2104×1560 GRBG8 @ 32.05 fps**, **4208×3120 13MP GRBG8 @ 30 fps (2-pixel mode!)**, **2104×1560 10-bit packed `pgAA` @ 30 fps**. Real true-color room photos visually verified! |
| **MT6328 Hardware RTC0 + Boot Mode** | ✅ **VERIFIED** | `mt6397-rtc` + `stage2/drivers/mtk-rtc-boot-mode.c` | `/dev/rtc0` ticking; `echo recovery > /sys/devices/platform/rtc-boot-mode/next_boot && reboot -f` reboots directly Stage 2 -> Stage 2 (no Stage 1 ADB bounce!); real poweroff works |
| **MT6328 Battery + USB + Fuel Gauge** | ✅ **VERIFIED** | `stage2/drivers/mt6328-battery.c` | AP AUXADC (`BATSNS`, `VCDT`) + FGADC current; survives regulator cleanup (`vaux18` `regulator-always-on`); live: `Charging, 3.61V, -204mA, USB 5.13V` |
| **SoC Hardware Thermal (3-Bank)** | ✅ **VERIFIED** | `auxadc_thermal.c` (`mediatek,mt6735-thermal`) + `efuse@10206000` | `/sys/class/thermal/thermal_zone0` (`cpu-thermal`) = `41.0°C` live |
| **AW9120 12-LED Ring** | ✅ **VERIFIED** | `stage2/drivers/leds-aw9120.c` (`1-002c`, chip `0xb223`) | Full sysfs LED control verified |
| **AW3648 Dual-LED Flash / 5V Boost** | ✅ **VERIFIED** | `stage2/drivers/leds-aw3648.c` (`2-0063`, chip `0x0a`) | HWEN=GPIO43, STROBE=GPIO42, sysfs torch/flash verified |
| **eMMC (`mmc0`) & MicroSD (`mmc1`)** | ✅ **VERIFIED** | `mtk-msdc` (`11230000.mmc`, `11240000.mmc`) | eMMC 8-bit DDR52 @ 45.7 MB/s; MicroSD CD GPIO 5 detected (`Got CD GPIO`, tested without card inserted) |
| **USB2 Gadget (RNDIS)** | ✅ **VERIFIED** | `musb_hdrc` + `phy-mtk-tphy` (`PIO_ONLY`) | `192.168.42.129/24` via configfs RNDIS |
| **MT6328 Power Key & pstore/ramoops** | ✅ **VERIFIED** | `mt6397-keys` (`input0`) + `ramoops@43f10000` | Power key events + crash log persistence across reboots |
| **Audio (MT6735 AFE + MT6328 Codec)** | 🟡 **STEREO CAPTURE RETURNS SIGNAL** | `stage2/drivers/sound/mt6328.c` + `stage2/drivers/sound/mt6735/*` | `hw:0,2` captured 144,000 frames at 48 kHz, S16_LE. Both channels have varying samples after the MT6328 DCC and AFE NewIF changes. ALSA playback completed; the on-device speaker tone test was inconclusive acoustically. |
| **Wi-Fi (MT6735 CONNSYS / MT6625L)** | ✅ **2.4 AND 5 GHz SCAN VERIFIED** | PocketDeck WMT/BTIF/wlan_gen2 port | `mt6625_0` reported 38 BSS on the first live scan (21 at 2.4 GHz and 17 at 5 GHz). See Section 5 for setup. |
| **AF VCM (`0x0c`) & EEPROM (`0x50`/`0x58`)** | ⬜ **OPTIONAL** | On `i2c-0` (alive when S5K3L8 powered on) | Can add `dw9714` V4L2 lens subdev or userspace I2C focus helper |
| **I2C3 (`ext_buck@6b`)** | ℹ️ **UNPOPULATED / N/A** | `i2c-3` (`1100f000`) | `i2cget 3 0x6b` fails (MT6737T uses internal MT6328 VPROC directly, no external buck needed) |

---

## 2. Build & Flash Environment (Zero-Friction Workflow)

### 2.1 Host & Directories
- **Windows Repo:** `d:\Images_Backups\xiaomocam_readback\xiaomocam-linux` (branch `stage-2-mainline-arm64`)
- **Built Artifacts (not in git):**
  - `d:\Images_Backups\xiaomocam_readback\stage2_wcn_arm64.img` (16 MiB Wi-Fi and audio build for `mmcblk0p8`, recovery readback MD5 `b32d3d6c7f2068040832db50fd5cb6df`)
  - `d:\Images_Backups\xiaomocam_readback\stage2_boot_arm64.img` (16 MiB pre-Wi-Fi Stage 2 recovery rollback)
  - `d:\Images_Backups\xiaomocam_readback\stage2_debian13_arm64.tar.gz` (283 MiB Debian 13 arm64 rootfs backup)
- **WSL2 Build Host:** `wsl -d Debian -u root` (stored on `D:\wsl\debian-kernel`)
  - Kernel source: `/root/stage2/linux` (`mt6735-mainline/linux`, branch `mt6735-staging`, Linux 7.3-rc3)
  - Build outputs: `/root/stage2/out/` (`initramfs-arm64.cpio.gz`, `stage2_wcn_arm64.img`, `stage2_wcn_next.img` for the next local build)
  - Factory `system.img` read-only mount: `mount -o loop,ro /mnt/d/Images_Backups/xiaomocam_readback/system.img /mnt/sys_ro`
  - Decompiled factory stock DTS: `/root/stage2/stock.dts` (extracted from `boot.img @ 0x66b9a0`)
- **Scratch & Reference Files:** `C:\Users\32109\.gemini\antigravity\brain\45083e22-c8b7-48b0-87e4-1ba507b46cd7\scratch\`
  - `askpass.cmd`: outputs `xiaomo` for non-interactive SSH (`SSH_ASKPASS`, `SSH_ASKPASS_REQUIRE=force`, `DISPLAY=dummy:0`)
  - `refs/`: all downloaded community/GPL references (`s5k3l8_318.c`, `mt8163_isp_reg.h`, `techo5_camera.go`, `z301ml_0001.patch`, `z301ml_handoff.md`, `snd_*.py`, `mt_soc_afe_connection.c`, `mt_soc_codec_63xx.c`, `AudDrv_Ana.h`, `0011-wcn.sh`, `wcn-README.md`)
  - `preview_grbg.png`, `photo_13mp_arm64.png`, `raw10p_mtk.png`: verified 64-bit mainline V4L2 photos!

### 2.2 Fast Incremental Kernel Build (~20–30s)
> **Rule:** Always use `-j4` (never `-j$(nproc)` — can OOM the 8 GiB WSL2 VM). Avoid re-running `defconfig` unless Kconfig changed; use `./scripts/config --enable ... && make olddefconfig`.

```bash
# Run inside WSL2 (wsl -d Debian -u root):
S2=/mnt/d/Images_Backups/xiaomocam_readback/xiaomocam-linux/stage2
L=/root/stage2/linux
cd $L

# Apply the board and WCN changes to the existing Wi-Fi build tree.
python3 "$S2/setup_kernel_tree.py" "$L" --pocketdeck /root/stage2/pocketdeck

# Compile Image.gz + DTB:
make -j4 ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- Image.gz mediatek/mt6737t-xiaomo-camera.dtb

# Pack 16 MiB K64 recovery image:
python3 $S2/mkboot64.py \
  --kernel $L/arch/arm64/boot/Image.gz \
  --dtb $L/arch/arm64/boot/dts/mediatek/mt6737t-xiaomo-camera.dtb \
  --ramdisk /root/stage2/out/initramfs-arm64.cpio.gz \
  --out /root/stage2/out/stage2_wcn_next.img
cp /root/stage2/out/stage2_wcn_next.img /mnt/d/Images_Backups/xiaomocam_readback/stage2_wcn_next.img
```

### 2.3 Direct Stage 2 -> Stage 2 Flash & Reboot (~25s, ZERO ADB Bounce!)
> **Rule:** NEVER stream directly over `nc` into `/dev/mmcblk0p8`. Always `scp` to `/tmp/b.img`, `dd conv=fsync`, and verify MD5 of both `/tmp/b.img` and `/dev/mmcblk0p8`.

```powershell
$env:SSH_ASKPASS = "C:\Users\32109\.gemini\antigravity\brain\45083e22-c8b7-48b0-87e4-1ba507b46cd7\scratch\askpass.cmd"
$env:SSH_ASKPASS_REQUIRE = "force"; $env:DISPLAY = "dummy:0"
$cameraIP = Get-NetIPAddress -AddressFamily IPv4 |
    Where-Object { $_.IPAddress -like '192.168.42.*' } |
    Select-Object -First 1 -ExpandProperty IPAddress
if (!$cameraIP) { throw "Camera USB RNDIS has no address" }
$knownHosts = "$env:TEMP/xiaomo-stage2-known-hosts"
$image = 'd:\Images_Backups\xiaomocam_readback\stage2_wcn_next.img'
scp -o "BindAddress=$cameraIP" -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$knownHosts" $image root@192.168.42.129:/tmp/b.img
if ($LASTEXITCODE) { throw "Recovery image transfer failed" }
(@'
set -eu
[ "$(findmnt -n -o SOURCE /)" = '/dev/mmcblk0p22[/debian-arm64]' ]
[ "$(lsblk -ndo PARTLABEL /dev/mmcblk0p8)" = recovery ]
[ "$(stat -c %s /tmp/b.img)" = 16777216 ]
[ "$(blockdev --getsize64 /dev/mmcblk0p8)" = 16777216 ]
src=$(md5sum /tmp/b.img | cut -d ' ' -f1)
dd if=/tmp/b.img of=/dev/mmcblk0p8 bs=1M conv=fsync status=none
dst=$(md5sum /dev/mmcblk0p8 | cut -d ' ' -f1)
printf 'Source MD5 %s, recovery MD5 %s\n' "$src" "$dst"
[ "$src" = "$dst" ]
echo recovery > /sys/devices/platform/rtc-boot-mode/next_boot
nohup sh -c 'sleep 1; reboot -f' </dev/null >/dev/null 2>&1 &
# End of script
'@ -replace "`r", "") | ssh -b $cameraIP -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$knownHosts" root@192.168.42.129 sh -s
```

### 2.4 Flashing from Stage 1 (ADB) if Camera Booted into Stage 1
```powershell
adb push d:\Images_Backups\xiaomocam_readback\stage2_wcn_next.img /data/local/tmp/b.img
adb shell "dd if=/data/local/tmp/b.img of=/dev/block/mmcblk0p8 bs=1M conv=fsync && sync"
adb shell "md5sum /data/local/tmp/b.img /dev/block/mmcblk0p8"
# Reboot after comparing the two hashes.
adb reboot recovery
```

---

## 3. Hard-Won Silicon Facts & Breakthroughs (Do NOT Lose These!)

### 3.1 S5K3L8 + MT6735 ISP 3.0 Camera Pipeline (`s5k3l8.c`, `mt6735-cam.c`)
- **S5K3L8 Power & Clocks (`i2c-0 @ 0x10`):**
  - Regulators MUST have explicit `regulator_set_voltage()`: `vcamio=1.8V`, `vcama=2.8V`, `vcamd=1.2V`, `vcamaf=2.8V`.
  - GPIOs: `ldo=GPIO68`, `pwdn=GPIO7` (active-HIGH), `reset=GPIO44` (active-HIGH), `CMMCLK0=GPIO45` (`func1`).
  - `CLK_TOP_CAMTG_SEL` parent MUST be `CLK_TOP_UNIVPLL_D26` (48 MHz) via `clk_set_parent()`.
  - SENINF MCLK1 (24 MHz): `0x15008000 = 0x300`, `0x15008204 = 0x00010001`, `0x15008200 = 0xB0000001`, `0x15008100 |= 0x1`.
  - Init table: clean Linux 3.18 4-lane RAW10 tables (`s5k3l8_regs.h`) + `0xB0A0 = 0x7D` (continuous MIPI clock). Do NOT clobber `0x3C1E` (reset value `0x3124`).
- **MIPI_RX_ANA_CSI0:** Base is **`0x10215800`** (offset `+0x800` inside `0x10215000..0x10217fff`, NOT `0x10215000`!).
- **ISP 3.0 Pass-1 (MT6735 D1, base `0x15004000`, NOT `0x15000000` which overlaps `imgsys`):**
  - **`CAM_CTL_CLK_EN (+0x0170) = 0x0000000F`**: CRITICAL — without this TG1/IMGO stay dark!
  - **`CAM_IMGO_BASE_ADDR (+0x3300 = 0x15007300)`**: NOT `0x15004300`!
  - `CAM_CTL_EN_P1 (+0x0004) = BIT(0)|BIT(12)` (`TG1_EN|PAK_EN`), `CAM_CTL_EN_P1_DMA (+0x0008) = BIT(0)` (`IMGO_EN`), `CAM_CTL_SEL_P1 (+0x0034) = BIT(6)` (`IMG_SEL=1`), `CAM_CTL_SW_CTL (+0x008C)`.
  - **2-Pixel Mode (REQUIRED for 4208×3120 13MP @ 30fps!):** Single-pixel mode overflows `SENINF1_MUX` FIFO (`0x15008128` bit 0) at 4208×3120 30fps. Setting all 3 bits for `width > 2500`:
    1. `SENINF1_MUX_CTRL (0x15008120) |= BIT(8)` (`SENINF_MUX_PIX_MODE`)
    2. `CAM_TG_SEN_MODE (0x15004410) |= BIT(1)` (`DBL_DATA_BUS`)
    3. `CAM_CTL_FMT_SEL_P1 (0x15004028) |= BIT(24)` (`TWO_PIX`)
    yields **rock-solid 4208×3120 13MP @ 30fps**!
  - **Bayer Order:** Visually verified **`GRBG`** (`V4L2_PIX_FMT_SGRBG8` / `V4L2_PIX_FMT_SGRBG10P` fourcc `pgAA`).
  - **10-bit Packed Format (`pgAA`):** MTK ISP `PAK` packs 4 pixels into 5 bytes as a **40-bit little-endian bitstream** (`p0=(v40>>0)&0x3ff, p1=(v40>>10)&0x3ff, p2=(v40>>20)&0x3ff, p3=(v40>>30)&0x3ff`).
  - **IOMMU:** `iommus = <&m4u MTK_M4U_ID(2, 0)>` automatically wires M4U + SMI_LARB2 + SMI_COMMON.
  - **SCPSYS ISP Power Domain:** Hold `pm_runtime_get_sync` from `probe()` — power-cycling `MT6735_POWER_DOMAIN_ISP` stalls subsequent resumes with `-ETIMEDOUT`.

### 3.2 Audio (MT6735 AFE `0x11220000` + MT6328 Codec)
- **AFE Interconnects (MT6735 != MT6797!):**
  - Playback `DL1 -> O03/O04`: `O03 = AFE_CONN1 (0x24) bit (16 + Ixx)`, `O04 = AFE_CONN2 (0x28) bit Ixx` (from Z301ML).
  - Capture `ADDA_UL -> O09/O10` (`VUL` / `UL3`): **`O09 <- I03 (ADDA_UL_CH1)` = `AFE_CONN3 (0x2C) bit 0`**, **`O10 <- I04 (ADDA_UL_CH2)` = `AFE_CONN3 (0x2C) bit 3`** (verified from GPL `mt_soc_afe_connection.c`).
- **AFE Bootloader DMA Guard:** `mt6735_afe_runtime_resume` zeroes `AFE_DAC_CON0`, `AFE_IRQ_MCU_CON`, and clears `AFE_IRQ_MCU_CLR` first so stale bootloader DMA never scribbles RAM.
- **Linux 7.x `COMP_DUMMY()` Fix:** In `mt6735-mt6328.c`, guard `dai_link->platforms`/`codecs` with `if (dai_link->num_platforms ...)` / `if (dai_link->num_codecs ...)`.
- **MT6328 Codec:** `AFE_PMIC_NEWIF_CFG2 (0x203c) |= 0x8000` ("reverse PMIC clock"), `AUDDEC_ANA_CON0 (0x0cdc) |= 0xe000`, plus full UL ADC/MICBIAS0/PGA capture sequence in `stage2/drivers/sound/mt6328.c`.
- **XiaomoCamera Board Pins:** `GPIO143` (`AUD_CLK_MOSI`), `GPIO144` (`AUD_DAT_MISO`), `GPIO145` (`AUD_DAT_MOSI`), external speaker amp `GPIO117` (`spk-amp-gpios = <&pio 117 GPIO_ACTIVE_HIGH>`).
- **Live microphone diagnosis and fix**
  - The baseline capture produced 144,000 all-zero frames. During capture, `AFE_ADDA_UL_DL_CON0` at **`0x0124`** read `0x1` and `AFE_CONN3` read `0x9`. Both addresses agree with the MT6735 BSP.
  - Setting `AFE_SGEN_CON0 (0x01f0)` to `0x5cac2ac2` during capture produced a 48 kHz test signal on both VUL channels through O09/O10. The register was restored to `0xf0000000` after testing.
  - The permanent fix configures the MT6735 NewIF capture rate in `AFE_ADDA_NEWIF_CFG1[11:10]` and the separate channel rates in `AFE_ADDA_UL_SRC_CON0[20:17]`. The MT6328 board microphones use the vendor DCC precharge sequence and the 50 kHz DCC clock.
  - With these changes `arecord` captured 144,000 frames. After discarding the first second, each channel had 96,000 non-zero samples, with AC RMS of 29.18 and 198.28 PCM counts. The integrated speaker tests through the headphone/external-amp and Class D paths completed at the ALSA level. Both integrated speaker tests and a Windows speaker test were inconclusive at 997 Hz and 1601 Hz. Confirm the physical speaker path and microphone response with a known audible source.
  ```bash
  aplay -l && arecord -l
  # Enable mic capture path & record 3s WAV:
  amixer cset name='UL3_CH1 ADDA_UL_CH1' 1
  amixer cset name='UL3_CH2 ADDA_UL_CH2' 1
  amixer cset name='Main Mic Switch' 1
  amixer cset name='Mic PGA Gain' 4
  arecord -D hw:0,2 -f S16_LE -r 48000 -c 2 -d 3 /tmp/mic_test.wav
  # Enable speaker playback path & play test tone:
  amixer cset name='ADDA_DL_CH1 DL1_CH1' 1
  amixer cset name='ADDA_DL_CH2 DL1_CH2' 1
  amixer cset name='HP Path Switch' 1
  amixer cset name='Ext Spk Switch' 1
  amixer cset name='Headphone Volume' 14,14
  speaker-test -D hw:0,0 -c 2 -r 48000 -t sine -f 880 -l 1
  ```

### 3.3 MT6328 Battery, CPUFreq, Thermal, RTC
- **`&mt6328_vaux18_reg { regulator-always-on; };`** — REQUIRED so late regulator cleanup (~31s) doesn't kill PMIC AUXADC (`0x7fff` saturation) and Fuel Gauge!
- **`&mt6328_vsram_reg { regulator-always-on; };`** — REQUIRED for CPUFreq stability (VSRAM stays 1.35 V while VPROC scales 1.20–1.30 V).
- **MT6328 VPROC Bug:** Mainline `mt6328-regulator.c` had a typo (`MT6328_VPA_CON11` instead of `MT6328_VPROC_CON11`), fixed by `patches/apply_mt6735_phase2_extras.py`.
- **Thermal Kconfig:** Symbol is `CONFIG_MTK_SOC_THERMAL=y` + `CONFIG_NVMEM_MTK_EFUSE=y`.

---

## 4. Known Pitfalls & Gotchas
1. **Battery UVLO during heavy USB tests:** Over PC USB2 (500 mA), running 4-core Python NumPy + 13MP camera simultaneously draws >500 mA. If battery dips below ~3.55V, device reboots into **MTK KPOC off-mode charging (`USB\VID_0E8D&PID_20FF`)**. Fix: long-press Power (~3s) while plugged in to wake.
2. **Windows Clash / Meta Tunnel (`Meta` TUN adapter):** When camera USB RNDIS disconnects, `ssh 192.168.42.129` may falsely say `Connection established` then `kex_exchange_identification: Connection closed` because `Meta` TUN hijacks the route! Always verify RNDIS adapter (`192.168.42.x`) exists first.
3. **Local early-ramoops experiment:** The WSL kernel tree has an extra `earlycon=ramoops` experiment. The Wi-Fi release image uses the tracked kernel's `earlycon.c`. The board's standard pstore/ramoops driver comes from the board DT.
4. **PowerShell + `wsl` Quoting:** When piping bash scripts into `wsl -d Debian -u root -- bash -s`, always strip CR with `(@' ... '@ -replace "\r","") | wsl ...` so bash never sees `\r`!
5. **Vendor WCN build warnings:** The current source builds with GCC warnings from the imported BSP. The codec regulator return values are checked and the release kernel build has no earlycon section mismatch warnings.

---

## 5. Wi-Fi (MT6735 CONNSYS / MT6625L)

### 5.1 Kernel and device tree

Build the kernel with the pinned PocketDeck driver and `mt6735_wcn.config` as described in [the Stage 2 README](README.md#building-with-mt6625l-wi-fi). The built-in WMT, BTIF and WLAN stack registers `/dev/wmtdetect` for userspace initialization.

The [XiaomoCamera board DTS](dts/mt6737t-xiaomo-camera.dts) uses the stock BTIF DMA channels at `0x11000880` and `0x11000900`. It uses the mainline CONN power domain, the CONNMCU bus clock and the MT6328 regulators. The driver checks that the complete 2 MiB-aligned EMI window at `0x7be00000` is inside the LK-provided no-map range, `0x78000000..0x7ccfffff`, before programming the remap. Live TOPCKGEN readback at `0x10000320` was `0x000017be`.

The Debian root uses BusyBox `switch_root`. WMT and WLAN firmware reads use the Linux 7.3 userspace init filesystem context so kernel threads resolve files from the Debian root after that switch.

### 5.2 Stage 2 firmware and userspace

The camera's Stage 2 root contains the factory `WIFI_RAM_CODE_6735` (420,304 B), `ROMv2_lm_patch_1_0_hdr.bin` (132,436 B), `ROMv2_lm_patch_1_1_hdr.bin` (63,312 B), `WMT_SOC.cfg` (80 B), `WIFI` (514 B) and `WIFI_CUSTOM` (6 B) under `/lib/firmware/`. Use files from the camera being provisioned. `WIFI` parsed with both 5 GHz flags enabled. Its MAC field is blank on this unit, so the vendor driver's address fallback applies.

Cross-build the launcher and loader from the same PocketDeck revision and install the two arm64 executables under `/usr/local/sbin/` on Stage 2. The Debian rootfs builder installs `iw` and `wireless-regdb`.

```sh
make -C "$P/device/wcn-tools" -j4 CC=aarch64-linux-gnu-gcc
```

The live Stage 2 filesystem already has these compatibility symlinks. For a fresh Stage 2 root, create them after restoring the factory files.

```sh
mkdir -p /etc/firmware/nvram
for file in ROMv2_lm_patch_1_0_hdr.bin ROMv2_lm_patch_1_1_hdr.bin WMT_SOC.cfg WIFI_RAM_CODE_6735; do
    ln -s "/lib/firmware/$file" "/etc/firmware/$file"
done
ln -s /lib/firmware/WIFI_RAM_CODE_6735 /etc/firmware/WIFI_RAM_CODE
ln -s /lib/firmware/WIFI /etc/firmware/nvram/WIFI
ln -s /lib/firmware/WIFI_CUSTOM /etc/firmware/nvram/WIFI_CUSTOM
```

### 5.3 Live Wi-Fi test

Run as root on Stage 2 after boot.

```sh
iw reg reload
test -c /dev/stpwmt || wmt_loader
nohup stp_uart_launcher -p /etc/firmware </dev/null >/tmp/stp_uart_launcher.log 2>&1 &
sleep 2
timeout 25s sh -c 'printf 1 > /dev/wmtWifi'
ip link set mt6625_0 up
iw dev mt6625_0 scan
ip link set mt6625_0 down
timeout 15s sh -c 'printf 0 > /dev/wmtWifi'
```

The first live scan returned 38 BSS, with 21 at 2.4 GHz and 17 at 5 GHz. The release kernel repeated two power-on, scan and power-off cycles and reported 26 and 31 BSS. USB RNDIS stayed available throughout. The initial boot-time regulatory database lookup precedes `switch_root`. After login, `iw reg reload` loads the upstream-signed Debian package entry selected by the rootfs builder. WPA association and DHCP remain to be verified on a known network.

---

## 6. Reproducibility

`stage2/setup_kernel_tree.py` applies the SMP, RTC/battery, CPUFreq/thermal and audio patches in that order. Its `--pocketdeck` option imports and patches the pinned WCN driver. Repeated setup against a fresh kernel source tree reproduced the WCN configuration and built the board DTB and WCN objects. The complete ARM64 kernel and 16 MiB recovery image built successfully with `-j4`. The release boot also passed an eight-frame V4L2 capture at 2104×1560, ALSA capture, GPU render-node and RTC checks.

The Stage 2 branch contains source code and build instructions. Store the Stage 2 images alongside the existing backups and keep the original recovery rollback image available.
