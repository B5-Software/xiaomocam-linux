#!/usr/bin/env python3
"""
Apply clean MT6735/MT6737T Phase 2 upstream fixes to Linux 7.3+ source tree:
  1. MT6328 VPROC vosel register typo (MT6328_VPA_CON11 -> MT6328_VPROC_CON11)
  2. MT6735 APMIXEDSYS PLL .fmax = 2000 MHz + PLL_POSTDIV_SAFE on ARMPLL
  3. MediaTek clk-pll two-step safe post-divider transition (no VCO overshoot)
  4. MT6735 3-bank hardware thermal sensor (CPU / SoC+GPU / LTE) in auxadc_thermal.c

Credits: hardware findings & upstream fixes adapted from g8row/pocketdeck (GPL-2.0).
"""
import os
import sys

K = sys.argv[1] if len(sys.argv) > 1 else "/root/stage2/linux"


def patch_mt6328_vproc():
    p = os.path.join(K, "drivers/regulator/mt6328-regulator.c")
    s = open(p).read()
    old = "MT6328_VPA_CON11, 0x7f, MT6328_VPROC_CON12"
    new = "MT6328_VPROC_CON11, 0x7f, MT6328_VPROC_CON12"
    if new in s:
        print("  [SKIP] mt6328-regulator VPROC vosel already fixed")
        return
    assert old in s, "MT6328 VPROC vosel anchor not found"
    open(p, "w").write(s.replace(old, new, 1))
    print("  [PATCH] drivers/regulator/mt6328-regulator.c (VPROC vosel -> MT6328_VPROC_CON11)")


def patch_armpll_cpufreq():
    # 1. clk-mt6735-apmixedsys.c: fmax = 2000 MHz + PLL_POSTDIV_SAFE
    p = os.path.join(K, "drivers/clk/mediatek/clk-mt6735-apmixedsys.c")
    s = open(p).read()
    if "MT6735_PLL_FMAX" not in s:
        a = "#define CON0_RST_BAR\t\tBIT(24)\n"
        b = '\t\t.parent_name = "clk26m",\t\t\t\t\\\n'
        assert a in s and s.count(b) == 1
        s = s.replace(a, a + "#define MT6735_PLL_FMAX\t\t(2000UL * MHZ)\n", 1)
        s = s.replace(b, b + "\t\t.fmax = MT6735_PLL_FMAX,\t\t\t\t\\\n", 1)
        print("  [PATCH] clk-mt6735-apmixedsys.c (.fmax = 2000 MHz)")
    if "PLL_POSTDIV_SAFE" not in s:
        old = "ARMPLL_CON1, 21, PLL_AO),"
        new = "ARMPLL_CON1, 21, PLL_AO | PLL_POSTDIV_SAFE),"
        assert s.count(old) == 1
        s = s.replace(old, new, 1)
        print("  [PATCH] clk-mt6735-apmixedsys.c (ARMPLL PLL_POSTDIV_SAFE)")
    open(p, "w").write(s)

    # 2. clk-pll.h: define PLL_POSTDIV_SAFE
    h = os.path.join(K, "drivers/clk/mediatek/clk-pll.h")
    s = open(h).read()
    if "PLL_POSTDIV_SAFE" not in s:
        a = "#define PLL_PARENT_EN\tBIT(2)\n"
        assert a in s
        s = s.replace(a, a + "#define PLL_POSTDIV_SAFE\tBIT(3)\n", 1)
        open(h, "w").write(s)
        print("  [PATCH] drivers/clk/mediatek/clk-pll.h (PLL_POSTDIV_SAFE)")

    # 3. clk-pll.c: two-step safe postdiv transition
    c = os.path.join(K, "drivers/clk/mediatek/clk-pll.c")
    s = open(c).read()
    if "PLL_POSTDIV_SAFE" not in s:
        old_sig = "static void mtk_pll_set_rate_regs(struct mtk_clk_pll *pll, u32 pcw,\n\t\tint postdiv)\n{"
        assert s.count(old_sig) == 1
        s = s.replace(old_sig, "static void __mtk_pll_set_rate_regs(struct mtk_clk_pll *pll, u32 pcw,\n\t\tint postdiv)\n{", 1)
        anchor = "/*\n * mtk_pll_calc_values"
        assert s.count(anchor) == 1
        wrapper = """static void mtk_pll_set_rate_regs(struct mtk_clk_pll *pll, u32 pcw,
\t\tint postdiv)
{
\tif (pll->data->flags & PLL_POSTDIV_SAFE) {
\t\tint cur_pd = 1 << ((readl(pll->pd_addr) >> pll->data->pd_shift) & POSTDIV_MASK);
\t\tu32 cur_pcw = (readl(pll->pcw_addr) >> pll->data->pcw_shift) &
\t\t\t      GENMASK(pll->data->pcwbits - 1, 0);

\t\tif (postdiv < cur_pd)
\t\t\t__mtk_pll_set_rate_regs(pll, pcw, cur_pd);
\t\telse if (postdiv > cur_pd)
\t\t\t__mtk_pll_set_rate_regs(pll, cur_pcw, postdiv);
\t}
\t__mtk_pll_set_rate_regs(pll, pcw, postdiv);
}

"""
        s = s.replace(anchor, wrapper + anchor, 1)
        open(c, "w").write(s)
        print("  [PATCH] drivers/clk/mediatek/clk-pll.c (two-step PLL_POSTDIV_SAFE)")


def patch_mt6735_thermal():
    p = os.path.join(K, "drivers/thermal/mediatek/auxadc_thermal.c")
    s = open(p).read()
    if "mt6735_thermal_data" in s:
        print("  [SKIP] auxadc_thermal.c MT6735 already patched")
        return
    a = "static const struct mtk_thermal_data mt8173_thermal_data = {"
    assert s.count(a) == 1
    data = """/*
 * MT6735 / MT6737T: three banks with one sensor each (CPU, SoC+GPU, LTE),
 * sharing MT8173's MTK_THERMAL_V1 controller & efuse calibration layout.
 */
static const int mt6735_bank_data[3][1] = {
\t{ MT8173_TS3 }, /* CPU, TS_MCU3 */
\t{ MT8173_TS1 }, /* SoC + GPU, TS_MCU1 */
\t{ MT8173_TS2 }, /* LTE, TS_MCU2 */
};

static const struct mtk_thermal_data mt6735_thermal_data = {
\t.auxadc_channel = MT8173_TEMP_AUXADC_CHANNEL,
\t.num_banks = 3,
\t.num_sensors = MT8173_NUM_SENSORS,
\t.vts_index = mt8173_vts_index,
\t.cali_val = MT8173_CALIBRATION,
\t.num_controller = MT8173_NUM_CONTROLLER,
\t.controller_offset = mt8173_tc_offset,
\t.need_switch_bank = true,
\t.bank_data = {
\t\t{ .num_sensors = 1, .sensors = mt6735_bank_data[0], },
\t\t{ .num_sensors = 1, .sensors = mt6735_bank_data[1], },
\t\t{ .num_sensors = 1, .sensors = mt6735_bank_data[2], },
\t},
\t.msr = mt8173_msr,
\t.adcpnp = mt8173_adcpnp,
\t.sensor_mux_values = mt8173_mux_values,
\t.version = MTK_THERMAL_V1,
};

"""
    s = s.replace(a, data + a, 1)
    m = """\t{
\t\t.compatible = "mediatek,mt8173-thermal",
\t\t.data = (void *)&mt8173_thermal_data,
\t},"""
    assert s.count(m) == 1
    s = s.replace(m, m + """
\t{
\t\t.compatible = "mediatek,mt6735-thermal",
\t\t.data = (void *)&mt6735_thermal_data,
\t},""", 1)
    open(p, "w").write(s)
    print("  [PATCH] drivers/thermal/mediatek/auxadc_thermal.c (mediatek,mt6735-thermal)")


def main():
    patch_mt6328_vproc()
    patch_armpll_cpufreq()
    patch_mt6735_thermal()
    print("[OK] MT6735 Phase 2 extras applied cleanly!")


if __name__ == "__main__":
    main()
