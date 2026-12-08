#!/usr/bin/env python3
"""
Install MT6735 AFE + MT6328 PMIC Codec + Machine ALSA SoC drivers into mainline Linux 7.x.
Idempotent: safe to re-run on an already-patched kernel tree.
Credits:
  - Base MT6735 AFE / MT6328 DL codec / machine driver: mat6rdxr293/asus-z301ml-android15
  - MT6735 VUL (O09/O10) AFE_CONN3 interconnection & MT6328 UL/ADC mic capture: XiaomoCamera Stage 2
"""
import os
import shutil
import sys

def patch_once(path, marker, anchor, addition, after=True):
    txt = open(path, encoding="utf-8").read()
    if marker in txt:
        print(f"  [skip] {path} already has {marker}")
        return
    if anchor not in txt:
        raise RuntimeError(f"Anchor not found in {path}: {anchor!r}")
    if after:
        txt = txt.replace(anchor, anchor + addition, 1)
    else:
        txt = txt.replace(anchor, addition + anchor, 1)
    open(path, "w", encoding="utf-8", newline="\n").write(txt)
    print(f"  [patched] {path}")

def main():
    if len(sys.argv) < 2:
        sys.exit("Usage: apply_mt6735_audio.py <linux_dir> [stage2_dir]")
    linux_dir = sys.argv[1]
    stage2_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    snd_src = os.path.join(stage2_dir, "drivers", "sound")

    # 1. Copy MT6328 codec & MT6735 AFE/machine drivers
    shutil.copy2(os.path.join(snd_src, "mt6328.c"),
                 os.path.join(linux_dir, "sound", "soc", "codecs", "mt6328.c"))
    mt6735_dst = os.path.join(linux_dir, "sound", "soc", "mediatek", "mt6735")
    os.makedirs(mt6735_dst, exist_ok=True)
    for fn in os.listdir(os.path.join(snd_src, "mt6735")):
        shutil.copy2(os.path.join(snd_src, "mt6735", fn), os.path.join(mt6735_dst, fn))
    print(f"  [copied] mt6328.c + sound/soc/mediatek/mt6735/*")

    # 2. sound/soc/codecs/Kconfig & Makefile
    patch_once(
        os.path.join(linux_dir, "sound", "soc", "codecs", "Kconfig"),
        "config SND_SOC_MT6328",
        'config SND_SOC_MT6351\n',
        '''config SND_SOC_MT6328
\ttristate "MediaTek MT6328 Codec"
\tdepends on MFD_MT6397

''',
        after=False,
    )
    patch_once(
        os.path.join(linux_dir, "sound", "soc", "codecs", "Makefile"),
        "snd-soc-mt6328-y",
        "snd-soc-mt6351-y := mt6351.o\n",
        "snd-soc-mt6328-y := mt6328.o\n",
        after=False,
    )
    patch_once(
        os.path.join(linux_dir, "sound", "soc", "codecs", "Makefile"),
        "CONFIG_SND_SOC_MT6328",
        "obj-$(CONFIG_SND_SOC_MT6351)\t+= snd-soc-mt6351.o\n",
        "obj-$(CONFIG_SND_SOC_MT6328)\t+= snd-soc-mt6328.o\n",
        after=False,
    )

    # 3. sound/soc/mediatek/Kconfig & Makefile
    patch_once(
        os.path.join(linux_dir, "sound", "soc", "mediatek", "Kconfig"),
        "config SND_SOC_MT6735",
        'config SND_SOC_MT6797\n',
        '''config SND_SOC_MT6735
\ttristate "ASoC support for Mediatek MT6735/MT6737T chip"
\tdepends on ARCH_MEDIATEK
\tselect SND_SOC_MEDIATEK
\thelp
\t  This adds ASoC platform driver support for Mediatek MT6735/MT6737T
\t  chip that can be used with MT6328 PMIC codec.

config SND_SOC_MT6735_MT6328
\ttristate "ASoC Audio driver for MT6735/MT6737T with MT6328 codec"
\tdepends on SND_SOC_MT6735 && SND_SOC_MT6328
\thelp
\t  This adds ASoC machine driver support for MT6735/MT6737T boards
\t  with MT6328 PMIC codec (XiaomoCamera / ASUS Z301ML).

''',
        after=False,
    )
    patch_once(
        os.path.join(linux_dir, "sound", "soc", "mediatek", "Makefile"),
        "CONFIG_SND_SOC_MT6735",
        "obj-$(CONFIG_SND_SOC_MT6797) += mt6797/\n",
        "obj-$(CONFIG_SND_SOC_MT6735) += mt6735/\n",
        after=False,
    )

    # 4. drivers/mfd/mt6397-core.c: add mt6328-sound MFD cell
    patch_once(
        os.path.join(linux_dir, "drivers", "mfd", "mt6397-core.c"),
        "mt6328-sound",
        '\t\t.of_compatible = "mediatek,mt6328-keys"\n\t},',
        ' {\n\t\t.name = "mt6328-sound",\n\t\t.of_compatible = "mediatek,mt6328-sound"\n\t},',
        after=True,
    )
    print("MT6735 + MT6328 audio patch complete!")

if __name__ == "__main__":
    main()
