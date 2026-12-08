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
| **Audio (MT6735 AFE + MT6328 Codec)** | 🟡 **CARD LIVE, PLAYBACK OK, MIC SAMPLES=0** | `stage2/drivers/sound/mt6328.c` + `stage2/drivers/sound/mt6735/*` | Verified live on Boot #17: `card 0 [xiaomocam-mt6328]` (`hw:0,0 Playback_1`, `hw:0,1 Playback_2`, `hw:0,2 Capture_1`), `speaker-test` plays cleanly, `arecord` DMA advances cleanly (96k frames, `AFE_CONN3=0x9`); mic samples are currently zero — see Section 3.2 next debug step! |
| **Wi-Fi (MT6735 CONNSYS / MT6625L)** | ⬜ **NEXT PRIORITY** | Out-of-tree WMT/BTIF/wlan_gen2 (`g8row/pocketdeck` `device/wcn/`) | Blueprint & firmware locations fully mapped below (Section 5) |
| **AF VCM (`0x0c`) & EEPROM (`0x50`/`0x58`)** | ⬜ **OPTIONAL** | On `i2c-0` (alive when S5K3L8 powered on) | Can add `dw9714` V4L2 lens subdev or userspace I2C focus helper |
| **I2C3 (`ext_buck@6b`)** | ℹ️ **UNPOPULATED / N/A** | `i2c-3` (`1100f000`) | `i2cget 3 0x6b` fails (MT6737T uses internal MT6328 VPROC directly, no external buck needed) |

---

## 2. Build & Flash Environment (Zero-Friction Workflow)

### 2.1 Host & Directories
- **Windows Repo:** `d:\Images_Backups\xiaomocam_readback\xiaomocam-linux` (branch `stage-2-mainline-arm64`)
- **Built Artifacts (not in git):**
  - `d:\Images_Backups\xiaomocam_readback\stage2_boot_arm64.img` (16 MiB K64 boot image for `mmcblk0p8`)
  - `d:\Images_Backups\xiaomocam_readback\stage2_debian13_arm64.tar.gz` (283 MiB Debian 13 arm64 rootfs backup)
- **WSL2 Build Host:** `wsl -d Debian -u root` (stored on `D:\wsl\debian-kernel`)
  - Kernel source: `/root/stage2/linux` (`mt6735-mainline/linux`, branch `mt6735-staging`, Linux 7.3-rc3)
  - Build outputs: `/root/stage2/out/` (`initramfs-arm64.cpio.gz`, `stage2_boot_arm64.img`)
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

# Copy any modified drivers / DTS:
cp $S2/drivers/mt6735-cam.c drivers/media/platform/mediatek/mt6735-cam.c
cp $S2/drivers/s5k3l8.c drivers/media/i2c/s5k3l8.c
cp $S2/dts/mt6737t-xiaomo-camera.dts arch/arm64/boot/dts/mediatek/mt6737t-xiaomo-camera.dts

# Compile Image.gz + DTB:
make -j4 ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- Image.gz mediatek/mt6737t-xiaomo-camera.dtb

# Pack 16 MiB K64 recovery image:
python3 $S2/mkboot64.py \
  --kernel $L/arch/arm64/boot/Image.gz \
  --dtb $L/arch/arm64/boot/dts/mediatek/mt6737t-xiaomo-camera.dtb \
  --ramdisk /root/stage2/out/initramfs-arm64.cpio.gz \
  --out /root/stage2/out/stage2_boot_arm64.img
cp /root/stage2/out/stage2_boot_arm64.img /mnt/d/Images_Backups/xiaomocam_readback/stage2_boot_arm64.img
```

### 2.3 Direct Stage 2 -> Stage 2 Flash & Reboot (~25s, ZERO ADB Bounce!)
> **Rule:** NEVER stream directly over `nc` into `/dev/mmcblk0p8`. Always `scp` to `/tmp/b.img`, `dd conv=fsync`, and verify MD5 of both `/tmp/b.img` and `/dev/mmcblk0p8`.

```powershell
$env:SSH_ASKPASS = "C:\Users\32109\.gemini\antigravity\brain\45083e22-c8b7-48b0-87e4-1ba507b46cd7\scratch\askpass.cmd"
$env:SSH_ASKPASS_REQUIRE = "force"; $env:DISPLAY = "dummy:0"
scp -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL d:\Images_Backups\xiaomocam_readback\stage2_boot_arm64.img root@192.168.42.129:/tmp/b.img
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL root@192.168.42.129 '
  set -e
  SRC=$(md5sum /tmp/b.img | awk "{print \$1}"); SZ=$(stat -c %s /tmp/b.img)
  dd if=/tmp/b.img of=/dev/mmcblk0p8 bs=1M conv=fsync status=none
  DST=$(head -c "$SZ" /dev/mmcblk0p8 | md5sum | awk "{print \$1}")
  echo "VERIFY: src=$SRC dst=$DST"; [ "$SRC" = "$DST" ]
  echo recovery > /sys/devices/platform/rtc-boot-mode/next_boot
  nohup sh -c "sleep 1; reboot -f" >/dev/null 2>&1 &
'
```

### 2.4 Flashing from Stage 1 (ADB) if Camera Booted into Stage 1
```powershell
adb push d:\Images_Backups\xiaomocam_readback\stage2_boot_arm64.img /data/local/tmp/b.img
adb shell "dd if=/data/local/tmp/b.img of=/dev/block/mmcblk0p8 bs=1M conv=fsync && sync"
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
- **Boot #17 Live Audio Status & Exact Next Debug Step for Mic Capture:**
  - Verified live on Boot #17: `aplay -l` (`Playback_1`, `Playback_2`), `arecord -l` (`Capture_1` = `hw:0,2`), `speaker-test -D hw:0,0` plays cleanly (`48000Hz S16_LE 2ch`, 0 errors), `arecord -D hw:0,2` captures 96,000 DMA frames (`376 KB`) with 0 errors.
  - Live AFE registers during `arecord`: `AUDIO_TOP_CON0(0x00)=0x86FD4038`, `AFE_DAC_CON0(0x10)=0x08000009`, `AFE_CONN3(0x2c)=0x00000009`, `AFE_VUL_CUR(0x8c)=0x74041080` (DMA advancing!), `ADDA_UL_SRC_CON0(0x114)=0x00160001`, **`ADDA_UL_DL_CON0(0x128)=0x00000000`** (!), `ADDA_NEWIF_CFG0(0x138)=0x03F87201`, `ADDA_NEWIF_CFG1(0x13c)=0x03117180`.
  - **Next 5-minute debug to get non-zero mic audio:**
    1. Check `AFE_ADDA_UL_DL_CON0` offset in MT6735 GPL `AudDrv_Afe.h` (may be `0x0130` on MT6735, NOT `0x0128`!).
    2. Check `AFE_SGEN_CON0` (`0x01f0`) internal sine generator routed to `O09`/`O10` to separate AFE digital path from PMIC `AUD_DAT_MISO` (GPIO144).
    3. Verify PMIC-side `MT6328_AFE_UL_SRC0_CON0_L (0x200c)` & `MT6328_AUDENC_ANA_CON0/9/10` + `MT6328_TOP_CKPDN_CON0` readback while `arecord` runs (also check if `mt6328` needs `MT6328_AFE_PMIC_NEWIF_CFG2` UL clock phase or `AFE_ADDA_TOP_CON0` `0x0120` bit 0).
    4. Also verify speaker audible output (`Ext Spk` -> try `SPK Path Switch` + `Speaker Mode ClassD` vs `HP Path Switch` depending on whether XiaomoCamera's GPIO117 external amp takes `HPL` or `SPK`!).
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
3. **4 Harmless `earlycon.c` Modpost Warnings:** `early_ramoops_write` in `/root/stage2/linux/drivers/tty/serial/earlycon.c` calls `early_ioremap`/`early_iounmap` (`.init.text`). Mark `early_ramoops_write` as `__ref` (or disable `CONFIG_SERIAL_EARLYCON` / move to `__init` setup) before final polish.
4. **PowerShell + `wsl` Quoting:** When piping bash scripts into `wsl -d Debian -u root -- bash -s`, always strip CR with `(@' ... '@ -replace "\r","") | wsl ...` so bash never sees `\r`!
5. **`mt6328.c` minor compiler warnings:** Check return value of `regulator_enable(p->vaud28)` (2 `-Wunused-result` warnings) and fix cleanly.

---

## 5. Next Priority Blueprint: Wi-Fi (MT6735 CONNSYS / MT6625L)

Everything needed to bring up 64-bit mainline Linux 7.3 Wi-Fi (`wlan0`) is already mapped and proven working on MT6735/MT6737 hardware by **`g8row/pocketdeck`** (Lenovo TB-7304X, MT6737M) and **`mat6rdxr293/asus-z301ml-android15`** (MT8735/MT6735):

### 5.1 Driver Source to Port
- **Recommended clean source:** `https://github.com/g8row/pocketdeck` -> `device/wcn/` + `device/patches/0011-wcn-mediatek.sh` (already ported to Linux 7.0, builds `wmt_drv` / `wmt_chrdev_wifi` / `wlan_mt6735` cleanly!).
- **Alternative reference (with BT + 5 GHz fixes):** `https://github.com/mat6rdxr293/asus-z301ml-android15` -> `connsys/`.

### 5.2 XiaomoCamera Exact DTS Nodes (Verified from `/root/stage2/stock.dts`)
```dts
/* 1. Reserved 2 MiB-aligned no-map EMI window for CONNSYS!
 *    Check factory LK memory reservation / consys-reserve-memory (1-2 MiB, e.g. 0x7f800000 or 0x5e400000)
 *    IMPORTANT: EMI MPU on MT6735 allows CONNSYS access to the exact region LK reserved!
 *    Inspect /proc/iomem or Stage 1 dmesg for exact consys_mem physical base before picking address! */

/* 2. Under &{/soc} (include <dt-bindings/clock/mediatek,mt6735-pericfg.h>): */
btif@1100c000 {
    compatible = "mediatek,btif";
    reg = <0 0x1100c000 0 0x1000>;
    interrupts = <GIC_SPI 90 IRQ_TYPE_LEVEL_LOW>;
    clocks = <&pericfg CLK_PERI_BTIF>, <&pericfg CLK_PERI_APDMA>;
    clock-names = "btifc", "apdmac";
};
btif_tx@11000880 {
    compatible = "mediatek,btif_tx";
    reg = <0 0x11000880 0 0x80>;
    interrupts = <GIC_SPI 113 IRQ_TYPE_LEVEL_LOW>;
};
btif_rx@11000900 {
    compatible = "mediatek,btif_rx";
    reg = <0 0x11000900 0 0x80>;
    interrupts = <GIC_SPI 114 IRQ_TYPE_LEVEL_LOW>;
};
consys@18070000 {
    compatible = "mediatek,mt6735-consys";
    reg = <0 0x18070000 0 0x200>, <0 0x10212000 0 0x100>,
          <0 0x10000000 0 0x2000>, <0 0x10006000 0 0x1000>;
    interrupts = <GIC_SPI 227 IRQ_TYPE_LEVEL_LOW>, <GIC_SPI 225 IRQ_TYPE_LEVEL_LOW>;
    clocks = <&infracfg CLK_INFRA_CONNMCU_BUS>, <&infracfg CLK_INFRA_CONNMCU_BUS>;
    clock-names = "conn", "bus";
    vcn18-supply = <&mt6328_vcn18_reg>;
    vcn28-supply = <&mt6328_vcn28_reg>;
    vcn33_bt-supply = <&mt6328_vcn33_bt_reg>;
    vcn33_wifi-supply = <&mt6328_vcn33_wifi_reg>;
};
wifi@180f0000 {
    compatible = "mediatek,wifi";
    reg = <0 0x180f0000 0 0x5c>;
    interrupts = <GIC_SPI 226 IRQ_TYPE_LEVEL_LOW>;
    clocks = <&pericfg CLK_PERI_APDMA>;
    clock-names = "wifi-dma";
};
```

### 5.3 XiaomoCamera Factory Firmware & NVRAM (ALREADY PRE-STAGED IN `/lib/firmware/`!)
Already extracted directly from read-only `/dev/mmcblk0p20` (`system`) and `/dev/mmcblk0p18` (`nvdata`) into `/data/debian-arm64/lib/firmware/` (ready on live camera right now!):
- `WIFI_RAM_CODE_6735` (420,304 B)
- `ROMv2_lm_patch_1_0_hdr.bin` (132,436 B)
- `ROMv2_lm_patch_1_1_hdr.bin` (63,312 B)
- `WMT_SOC.cfg` (80 B: `coex_wmt_ant_mode=1`, `wmt_gps_lna_pin=0`, `wmt_gps_lna_enable=0`, `co_clock_flag=3`)
- `WIFI` (514 B factory MAC + RF calibration from `/dev/mmcblk0p18` `/APCFG/APRDEB/WIFI`)
- `WIFI_CUSTOM` (6 B)
- Exact `stock.dts` reserved-memory node:
  ```dts
  consys-reserve-memory {
      compatible = "mediatek,consys-reserve-memory";
      no-map;
      size = <0x00 0x100000>;
      alignment = <0x00 0x200000>;
  };
  ```
- Note: Build `wcn` as loadable modules (`=m`) or check gzip kernel size limit (~8.3–10 MiB; we have ~6.8 MiB free in `mmcblk0p8`, though `zImage` decompression buffer at `0x40200000..0x44000000` gives 62 MiB room!).
- Activation sequence on live Debian 13: `echo 1 > /dev/wmtWifi` (or `wmt_loader` / `stp_uart_launcher` replacement in `pocketdeck`) -> `ip link set wlan0 up` -> `iw dev wlan0 scan`!

---

## 6. Reproducibility & Final Commit Checklist
- Ensure `stage2/setup_kernel_tree.py` invokes ALL patch scripts in order:
  1. `patches/apply_mt6735_smp.py`
  2. `patches/apply_mt6328_rtc_bat.py`
  3. `patches/apply_mt6735_phase2_extras.py`
  4. `patches/apply_mt6735_audio.py`
  5. (Future) `patches/apply_mt6735_wcn.py`
- Remove the 4 `earlycon.c` modpost warnings & 2 `mt6328.c` `regulator_enable` warnings.
- Commit & push to `stage-2-mainline-arm64` (NO Git LFS; full credit attribution to `mt6735-mainline`, `mt6735-smp-fix`, `g8row/pocketdeck`, `HuskerMinion/techo5`, `mat6rdxr293/asus-z301ml-android15`, and MediaTek GPL `s5k3l8` / `mt_soc_audio_v3`).
