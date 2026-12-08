#!/usr/bin/env python3
"""
Patch mainline Linux 7.3 tree to add:
  1. MT6328 RTC (base 0x4000, verified on live MT6328 silicon!) & MT6328 battery monitor cells in mt6397-core.c
  2. MT6328 RTC match in rtc-mt6397.c
  3. MT6735/MT6737T machine match in mediatek-cpufreq.c
"""
import os
import sys

LINUX_DIR = sys.argv[1] if len(sys.argv) > 1 else "/root/stage2/linux"


def patch_mt6397_core():
    p = os.path.join(LINUX_DIR, "drivers/mfd/mt6397-core.c")
    txt = open(p).read()
    if "MT6328_RTC_BASE" in txt:
        print("  [SKIP] mt6397-core.c already patched")
        return

    anchor1 = "#define MT6331_RTC_BASE\t\t0x4000\n"
    add1 = (
        anchor1
        + "#define MT6328_RTC_BASE\t\t0x4000\n"
        + "#define MT6328_RTC_SIZE\t\t0x3e\n"
    )
    assert anchor1 in txt
    txt = txt.replace(anchor1, add1, 1)

    anchor2 = "static const struct resource mt6328_keys_resources[] = {"
    add2 = (
        "static const struct resource mt6328_rtc_resources[] = {\n"
        "\tDEFINE_RES_MEM(MT6328_RTC_BASE, MT6328_RTC_SIZE),\n"
        "\tDEFINE_RES_IRQ(MT6328_IRQ_STATUS_RTC),\n"
        "};\n\n"
        + anchor2
    )
    assert anchor2 in txt
    txt = txt.replace(anchor2, add2, 1)

    old_devs = (
        "static const struct mfd_cell mt6328_devs[] = {\n"
        "\t{\n"
        "\t\t.name = \"mt6328-regulator\",\n"
        "\t\t.of_compatible = \"mediatek,mt6328-regulator\"\n"
        "\t}, {\n"
        "\t\t.name = \"mt6328-keys\",\n"
        "\t\t.num_resources = ARRAY_SIZE(mt6328_keys_resources),\n"
        "\t\t.resources = mt6328_keys_resources,\n"
        "\t\t.of_compatible = \"mediatek,mt6328-keys\"\n"
        "\t},\n"
        "};"
    )
    new_devs = (
        "static const struct mfd_cell mt6328_devs[] = {\n"
        "\t{\n"
        "\t\t.name = \"mt6328-rtc\",\n"
        "\t\t.num_resources = ARRAY_SIZE(mt6328_rtc_resources),\n"
        "\t\t.resources = mt6328_rtc_resources,\n"
        "\t\t.of_compatible = \"mediatek,mt6328-rtc\",\n"
        "\t}, {\n"
        "\t\t.name = \"mt6328-regulator\",\n"
        "\t\t.of_compatible = \"mediatek,mt6328-regulator\"\n"
        "\t}, {\n"
        "\t\t.name = \"mt6328-keys\",\n"
        "\t\t.num_resources = ARRAY_SIZE(mt6328_keys_resources),\n"
        "\t\t.resources = mt6328_keys_resources,\n"
        "\t\t.of_compatible = \"mediatek,mt6328-keys\"\n"
        "\t}, {\n"
        "\t\t.name = \"mt6328-battery\",\n"
        "\t\t.of_compatible = \"mediatek,mt6328-battery\"\n"
        "\t},\n"
        "};"
    )
    assert old_devs in txt
    txt = txt.replace(old_devs, new_devs, 1)
    open(p, "w").write(txt)
    print("  [PATCH] drivers/mfd/mt6397-core.c (added mt6328-rtc + mt6328-battery)")


def patch_rtc():
    p = os.path.join(LINUX_DIR, "drivers/rtc/rtc-mt6397.c")
    txt = open(p).read()
    if "mediatek,mt6328-rtc" in txt:
        print("  [SKIP] rtc-mt6397.c already patched")
        return
    anchor = '{ .compatible = "mediatek,mt6323-rtc", .data = &mt6397_rtc_data },'
    assert anchor in txt
    txt = txt.replace(
        anchor,
        anchor + '\n\t{ .compatible = "mediatek,mt6328-rtc", .data = &mt6397_rtc_data },',
        1,
    )
    open(p, "w").write(txt)
    print("  [PATCH] drivers/rtc/rtc-mt6397.c (added mediatek,mt6328-rtc)")


def patch_cpufreq():
    p = os.path.join(LINUX_DIR, "drivers/cpufreq/mediatek-cpufreq.c")
    txt = open(p).read()
    if "mediatek,mt6735" in txt:
        print("  [SKIP] mediatek-cpufreq.c already patched")
        return
    anchor = '{ .compatible = "mediatek,mt2701", .data = &mt2701_platform_data },'
    assert anchor in txt
    txt = txt.replace(
        anchor,
        anchor + '\n\t{ .compatible = "mediatek,mt6735", .data = &mt2701_platform_data },',
        1,
    )
    open(p, "w").write(txt)
    print("  [PATCH] drivers/cpufreq/mediatek-cpufreq.c (added mediatek,mt6735)")


if __name__ == "__main__":
    patch_mt6397_core()
    patch_rtc()
    patch_cpufreq()
    print("[OK] MT6328 RTC/Battery + MT6735 CPUFreq patches applied!")
