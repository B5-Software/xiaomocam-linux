#!/usr/bin/env python3
"""
Integrate XiaomoCamera MT6737T DTS, custom drivers (AW3648, AW9120),
and xiaomocam_arm64_defconfig cleanly into a mainline Linux 7.3+ source tree.
"""
import os
import shutil
import sys

LINUX_DIR = sys.argv[1] if len(sys.argv) > 1 else "/root/stage2/linux"
STAGE2_DIR = os.path.dirname(os.path.abspath(__file__))


def copy(src_rel, dst_rel):
    src = os.path.join(STAGE2_DIR, src_rel)
    dst = os.path.join(LINUX_DIR, dst_rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    print(f"  [COPY] {src_rel} -> {dst_rel}")


def main():
    copy("dts/mt6737t-xiaomo-camera.dts", "arch/arm64/boot/dts/mediatek/mt6737t-xiaomo-camera.dts")
    copy("drivers/leds-aw3648.c", "drivers/leds/leds-aw3648.c")
    copy("drivers/leds-aw9120.c", "drivers/leds/leds-aw9120.c")
    copy("drivers/mt6328-battery.c", "drivers/power/supply/mt6328-battery.c")
    copy("drivers/s5k3l8.c", "drivers/media/i2c/s5k3l8.c")
    copy("drivers/s5k3l8_regs.h", "drivers/media/i2c/s5k3l8_regs.h")
    copy("drivers/mt6735-cam.c", "drivers/media/platform/mediatek/mt6735-cam.c")
    copy("drivers/mtk-rtc-boot-mode.c", "drivers/power/reset/mtk-rtc-boot-mode.c")
    copy("configs/xiaomocam_arm64_defconfig", "arch/arm64/configs/xiaomocam_arm64_defconfig")

    # Wire DTS Makefile
    dts_mk = os.path.join(LINUX_DIR, "arch/arm64/boot/dts/mediatek/Makefile")
    txt = open(dts_mk).read()
    line = "dtb-$(CONFIG_ARCH_MEDIATEK) += mt6737t-xiaomo-camera.dtb\n"
    if "mt6737t-xiaomo-camera.dtb" not in txt:
        anchor = "dtb-$(CONFIG_ARCH_MEDIATEK) += mt6737t-samsung-grandpplte.dtb\n"
        assert anchor in txt, "Anchor not found in mediatek DTS Makefile"
        txt = txt.replace(anchor, anchor + line, 1)
        open(dts_mk, "w").write(txt)
        print("  [PATCH] arch/arm64/boot/dts/mediatek/Makefile")

    # Wire drivers/leds/Kconfig
    leds_kc = os.path.join(LINUX_DIR, "drivers/leds/Kconfig")
    txt = open(leds_kc).read()
    if "config LEDS_AW3648" not in txt:
        block = (
            "\nconfig LEDS_AW3648\n"
            "\ttristate \"Awinic AW3648 Dual-LED Flash/Torch & 5V Boost\"\n"
            "\tdepends on LEDS_CLASS && I2C\n"
            "\thelp\n"
            "\t  Support for Awinic AW3648 I2C flash/torch and 5V boost controller.\n"
            "\nconfig LEDS_AW9120\n"
            "\ttristate \"Awinic AW9120 12-Channel LED Ring Controller\"\n"
            "\tdepends on LEDS_CLASS && I2C\n"
            "\thelp\n"
            "\t  Support for Awinic AW9120 I2C 12-LED ring controller.\n\n"
        )
        assert "endif # NEW_LEDS" in txt
        txt = txt.replace("endif # NEW_LEDS", block + "endif # NEW_LEDS", 1)
        open(leds_kc, "w").write(txt)
        print("  [PATCH] drivers/leds/Kconfig")

    # Wire drivers/leds/Makefile
    leds_mk = os.path.join(LINUX_DIR, "drivers/leds/Makefile")
    txt = open(leds_mk).read()
    if "CONFIG_LEDS_AW3648" not in txt:
        txt += (
            "\nobj-$(CONFIG_LEDS_AW3648)\t\t+= leds-aw3648.o\n"
            "obj-$(CONFIG_LEDS_AW9120)\t\t+= leds-aw9120.o\n"
        )
        open(leds_mk, "w").write(txt)
        print("  [PATCH] drivers/leds/Makefile")

    # Wire drivers/power/supply Kconfig + Makefile (mt6328-battery)
    ps_kc = os.path.join(LINUX_DIR, "drivers/power/supply/Kconfig")
    txt = open(ps_kc).read()
    if "config BATTERY_MT6328" not in txt:
        block = (
            "\nconfig BATTERY_MT6328\n"
            "\ttristate \"MediaTek MT6328 PMIC Battery & USB Voltage Monitor\"\n"
            "\tdepends on MFD_MT6397\n"
            "\thelp\n"
            "\t  Power supply driver reading VBAT and USB VCDT from MT6328 AUXADC.\n\n"
        )
        assert "endif # POWER_SUPPLY" in txt
        txt = txt.replace("endif # POWER_SUPPLY", block + "endif # POWER_SUPPLY", 1)
        open(ps_kc, "w").write(txt)
        print("  [PATCH] drivers/power/supply/Kconfig")

    ps_mk = os.path.join(LINUX_DIR, "drivers/power/supply/Makefile")
    txt = open(ps_mk).read()
    if "CONFIG_BATTERY_MT6328" not in txt:
        txt += "\nobj-$(CONFIG_BATTERY_MT6328)\t+= mt6328-battery.o\n"
        open(ps_mk, "w").write(txt)
        print("  [PATCH] drivers/power/supply/Makefile")

    # Wire drivers/media/i2c Kconfig + Makefile (s5k3l8)
    cam_kc = os.path.join(LINUX_DIR, "drivers/media/i2c/Kconfig")
    txt = open(cam_kc).read()
    if "config VIDEO_S5K3L8" not in txt:
        block = (
            "\nconfig VIDEO_S5K3L8\n"
            "\ttristate \"Samsung S5K3L8 13MP MIPI CSI-2 camera sensor\"\n"
            "\tdepends on I2C && VIDEO_DEV\n"
            "\tselect MEDIA_CONTROLLER\n"
            "\tselect VIDEO_V4L2_SUBDEV_API\n"
            "\thelp\n"
            "\t  V4L2 subdev driver for Samsung S5K3L8 13MP sensor on XiaomoCamera.\n\n"
        )
        assert "endif # VIDEO_DEV" in txt
        txt = txt.replace("endif # VIDEO_DEV", block + "endif # VIDEO_DEV", 1)
        open(cam_kc, "w").write(txt)
        print("  [PATCH] drivers/media/i2c/Kconfig")

    cam_mk = os.path.join(LINUX_DIR, "drivers/media/i2c/Makefile")
    txt = open(cam_mk).read()
    if "CONFIG_VIDEO_S5K3L8" not in txt:
        txt += "\nobj-$(CONFIG_VIDEO_S5K3L8)\t+= s5k3l8.o\n"
        open(cam_mk, "w").write(txt)
        print("  [PATCH] drivers/media/i2c/Makefile")

    # Wire drivers/media/platform/mediatek Kconfig + Makefile (mt6735-cam)
    mcam_kc = os.path.join(LINUX_DIR, "drivers/media/platform/mediatek/Kconfig")
    txt = open(mcam_kc).read()
    if "config VIDEO_MT6735_CAM" not in txt:
        txt += (
            "\nconfig VIDEO_MT6735_CAM\n"
            "\ttristate \"MediaTek MT6735/MT6737T ISP 3.0 Pass-1 + SENINF V4L2 Capture\"\n"
            "\tdepends on V4L_PLATFORM_DRIVERS && VIDEO_DEV && (ARCH_MEDIATEK || COMPILE_TEST)\n"
            "\tselect VIDEOBUF2_DMA_CONTIG\n"
            "\tselect V4L2_FWNODE\n"
            "\tselect V4L2_ASYNC\n"
            "\thelp\n"
            "\t  V4L2 capture driver for MT6735/MT6737T MIPI CSI-2 SENINF + ISP Pass-1 IMGO.\n"
        )
        open(mcam_kc, "w").write(txt)
        print("  [PATCH] drivers/media/platform/mediatek/Kconfig")

    mcam_mk = os.path.join(LINUX_DIR, "drivers/media/platform/mediatek/Makefile")
    txt = open(mcam_mk).read()
    if "CONFIG_VIDEO_MT6735_CAM" not in txt:
        txt += "\nobj-$(CONFIG_VIDEO_MT6735_CAM)\t+= mt6735-cam.o\n"
        open(mcam_mk, "w").write(txt)
        print("  [PATCH] drivers/media/platform/mediatek/Makefile")

    # Wire drivers/power/reset Kconfig + Makefile (mtk-rtc-boot-mode)
    pr_kc = os.path.join(LINUX_DIR, "drivers/power/reset/Kconfig")
    txt = open(pr_kc).read()
    if "config MTK_RTC_BOOT_MODE" not in txt:
        block = (
            "\nconfig MTK_RTC_BOOT_MODE\n"
            "\tbool \"MediaTek MT6328 RTC Boot Mode & Power-Off Handler\"\n"
            "\tdepends on MTK_PMIC_WRAP\n"
            "\thelp\n"
            "\t  Sets LK next-boot mode (recovery/bootloader) via MT6328 RTC_PDN1 and\n"
            "\t  implements MT6328 PMIC power-off.\n\n"
        )
        assert "endif" in txt
        idx = txt.rfind("endif")
        txt = txt[:idx] + block + txt[idx:]
        open(pr_kc, "w").write(txt)
        print("  [PATCH] drivers/power/reset/Kconfig")

    pr_mk = os.path.join(LINUX_DIR, "drivers/power/reset/Makefile")
    txt = open(pr_mk).read()
    if "CONFIG_MTK_RTC_BOOT_MODE" not in txt:
        txt += "\nobj-$(CONFIG_MTK_RTC_BOOT_MODE)\t+= mtk-rtc-boot-mode.o\n"
        open(pr_mk, "w").write(txt)
        print("  [PATCH] drivers/power/reset/Makefile")

    # Apply MT6735 AFE + MT6328 Audio drivers & Kconfig/Makefile/MFD wiring
    import subprocess
    audio_patch = os.path.join(STAGE2_DIR, "patches", "apply_mt6735_audio.py")
    if os.path.exists(audio_patch):
        subprocess.check_call([sys.executable, audio_patch, LINUX_DIR, STAGE2_DIR])

    print("[OK] XiaomoCamera Stage 2 files integrated cleanly!")


if __name__ == "__main__":
    main()
