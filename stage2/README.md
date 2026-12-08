# XiaomoCamera Stage 2 — Pure 64-bit AArch64 Mainline Linux 7.3-rc3

This directory contains the 64-bit ARM64 mainline Linux kernel bringup files for **XiaomoCamera (MediaTek MT6737T + MT6328)**.

> Stage 1 (`main` / tag `stage-1-final` / release `v1.0.1`) remains completely untouched in the `boot` partition (`mmcblk0p7`). Stage 2 dual-boots non-destructively from the `recovery` partition (`mmcblk0p8`) via `adb reboot recovery`.

## Verified Live on Real Hardware (`Linux 7.3.0-rc3-xiaomocam-arm64 aarch64`)

| Subsystem | Driver / Node | Status |
|---|---|---|
| **Kernel & Boot** | Stock LK K64 (`0x40200000` 2 MiB-aligned) -> BL31 EL2 -> Linux 7.3.0-rc3 `aarch64` | Verified (`0.31s` to userspace) |
| **4-Core 64-bit SMP** | `arm,psci` (`0x84000003`) + MT6735 SPM MTCMOS (`SRAM_ISOINT_B` + `L1_PDN`) | Verified (`cpu0..3` online in `2.7 ms`, no `uniLoader` needed) |
| **GPU (Mali-T720 MP2)** | Mainline `panfrost 1.6.0` @ 450 MHz (`/dev/dri/card0`, `/dev/dri/renderD128`) | Verified |
| **AW9120 12-LED Ring** | `drivers/leds/leds-aw9120.c` (`i2c-1 @ 0x2c`, `chip_id=0xb223`, batch `frame` sysfs) | Verified |
| **AW3648 Flash & 5V Boost** | `drivers/leds/leds-aw3648.c` (`i2c-2 @ 0x63`, `chip_id=0x0a`, shared 5V boost) | Verified |
| **eMMC & MicroSD** | `mtk-msdc` (`mmc0` 7.28 GiB eMMC all 23 GPT partitions, `mmc1` SD CD GPIO 5) | Verified |
| **USB2 Gadget** | `musb-mtk` + `phy-mtk-tphy` + ConfigFS RNDIS (MS OS Descriptors, Windows plug-and-play `192.168.42.129`) | Verified |
| **PMIC & Power Key** | `mtk-pmic-wrap` + `mt6328-regulator` + `mt6328-keys` (`/dev/input/event0`) | Verified |
| **I2C0..3 & AuxADC** | 4× `i2c-mt65xx` + `mt6577_auxadc` (`iio:device0`, 16 channels) | Verified |
| **IOMMU / SMI / WDT / PStore** | `mtk-iommu` + 4× `mtk-smi` LARBs + `mtk-wdt` (`toprgu`) + `pstore/ramoops` | Verified (zero Oops) |
| **MT6625L Wi-Fi** | WMT/BTIF + `wlan_gen2` (`mt6625_0`) | 2.4 GHz and 5 GHz scans verified |
| **MT6328 microphone** | MT6735 AFE + MT6328 codec (`hw:0,2`) | Stereo 48 kHz capture returns varying PCM samples |

## Files

- `dts/mt6737t-xiaomo-camera.dts` — Board Device Tree Source for XiaomoCamera MT6737T
- `configs/xiaomocam_arm64_defconfig` — Streamlined ARM64 Linux 7.3+ kernel defconfig
- `drivers/leds-aw3648.c` — Mainline Linux 7.x I2C driver for AW3648 dual-LED flash/torch & 5V boost
- `drivers/leds-aw9120.c` — Mainline Linux 7.x I2C driver for AW9120 12-LED lens ring
- `patches/apply_mt6735_smp.py` — In-kernel MT6735 SPM MTCMOS secondary CPU bringup hook (register sequence credited to `mt6735-smp-fix` by Sonya Sireneva & Kaloyan Donev)
- `setup_kernel_tree.py` — Integrates DTS, drivers, and defconfig into a `mt6735-mainline/linux` tree
- `build_initramfs64.sh` — Builds pure AArch64 BusyBox bringup initramfs (USB RNDIS + DHCP + telnetd + LED boot comet)
- `mkboot64.py` — Packs `Image.gz` + appended DTB + ARM64 initramfs into a 2 MiB-aligned MT6737T K64 `boot.img`

## Building with MT6625L Wi-Fi

Use `mt6735-mainline/linux` at `a62a3e8f93c1f1d047167c6944339732ffa38f54`. The setup script applies the board patches and can import the GPL CONSYS driver directly from a pinned PocketDeck Git revision.

```sh
# Run in WSL. S2 is the absolute path to this stage2 directory.
git clone https://github.com/g8row/pocketdeck.git /root/stage2/pocketdeck
P=/root/stage2/pocketdeck
L=/root/stage2/linux
git -C "$P" fetch origin f60c24d3cdd8e3b0fe510a6a3152adacb47b2856
python3 "$S2/setup_kernel_tree.py" "$L" --pocketdeck "$P"
cd "$L"
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu-
make -j4 xiaomocam_arm64_defconfig
scripts/kconfig/merge_config.sh -m .config "$S2/configs/mt6735_wcn.config"
make -j4 olddefconfig
make -j4 Image.gz mediatek/mt6737t-xiaomo-camera.dtb
```

For incremental builds, keep the existing `.config` and rerun the setup and build commands after edits. See [the Stage 2 handoff](HANDOFF_STAGE2.md#23-direct-stage-2---stage-2-flash--reboot-25s-zero-adb-bounce) for packing and flashing recovery.

## Credits

- SoC DTSI, clocks, pinctrl, SCPSYS, and MT6328 work: `mt6735-mainline` community (Yassine Oudjana et al.)
- MT6735 SPM MTCMOS secondary CPU power-on register sequence (`SRAM_ISOINT_B` / `L1_PDN` / `PWR_STATUS` mapping): `mt6735-smp-fix` (Sonya Sireneva & Kaloyan Donev)
- CONSYS/WMT/BTIF and `wlan_gen2` port: [g8row/pocketdeck](https://github.com/g8row/pocketdeck/tree/f60c24d3cdd8e3b0fe510a6a3152adacb47b2856/device/wcn), based on MediaTek's GPL BSP, the Lenovo P1m kernel, and frank-w's BPI-R2 port
- MT6735/MT6328 ASoC base: [ASUS Z301ML mainline port](https://github.com/mat6rdxr293/asus-z301ml-android15) and MediaTek's GPL `mt_soc_audio_v3`
