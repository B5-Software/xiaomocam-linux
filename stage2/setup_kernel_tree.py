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

    print("[OK] XiaomoCamera Stage 2 files integrated cleanly!")


if __name__ == "__main__":
    main()
