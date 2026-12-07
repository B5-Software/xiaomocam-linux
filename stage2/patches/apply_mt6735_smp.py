#!/usr/bin/env python3
"""
Patch drivers/firmware/psci/psci.c to power on MT6735/MT6737T secondary CPUs
(CPU1..CPU3) via SPM MTCMOS registers (0x10006000) right after BL31 PSCI CPU_ON.

Exact hardware sequence verified against MT6737T silicon & mt6735-smp-fix:
  - SPM_POWERON_CONFIG_SET = 0x10006000 (0x0b160001)
  - SPM_CA7_CPUn_PWR_CON   = 0x10006218 + 4*(cpu-1)
  - SPM_CA7_CPUn_L1_PDN    = 0x10006264 + 8*(cpu-1)
  - SPM_PWR_STATUS[_2ND]   = 0x1000660c / 0x10006610, bit = 0x2000 >> cpu
  - Critical bit: SRAM_ISOINT_B (0x40) MUST be set before clearing SRAM_CKISO (0x20)!
"""
import os
import sys

LINUX_DIR = sys.argv[1] if len(sys.argv) > 1 else "/root/stage2/linux"
PSCI_C = os.path.join(LINUX_DIR, "drivers/firmware/psci/psci.c")

HELPER = """
#include <linux/io.h>
#include <linux/delay.h>

static void mt6735_spm_cpu_power_on(unsigned long cpuid)
{
	static void __iomem *spm;
	unsigned int cpu = cpuid & 0xff;
	void __iomem *ctl, *l1_pdn;
	u32 sta;
	int tries;

	if (cpu < 1 || cpu > 3)
		return;
	if (!of_machine_is_compatible("mediatek,mt6735"))
		return;

	if (!spm) {
		spm = ioremap(0x10006000UL, 0x1000);
		if (!spm)
			return;
	}

	ctl    = spm + 0x218 + 4 * (cpu - 1);
	l1_pdn = spm + 0x264 + 8 * (cpu - 1);
	sta    = 0x2000U >> cpu; /* CPU1=bit12, CPU2=bit11, CPU3=bit10 */

	/* Unlock SPM power-on config */
	writel_relaxed(0x0b160001U, spm + 0x000);

	/* 1. Power on MTCMOS switches */
	writel_relaxed(readl_relaxed(ctl) | BIT(2), ctl); /* PWR_ON */
	writel_relaxed(readl_relaxed(ctl) | BIT(3), ctl); /* PWR_ON_2ND */
	for (tries = 10000; tries > 0; tries--) {
		if ((readl_relaxed(spm + 0x60c) & sta) &&
		    (readl_relaxed(spm + 0x610) & sta))
			break;
		udelay(1);
	}

	/* 2. Clear power isolation */
	writel_relaxed(readl_relaxed(ctl) & ~BIT(1), ctl); /* PWR_ISO = 0 */

	/* 3. Power on L1 cache SRAM */
	writel_relaxed(readl_relaxed(l1_pdn) & ~BIT(0), l1_pdn); /* L1_PDN = 0 */
	for (tries = 10000; tries > 0; tries--) {
		if (!(readl_relaxed(l1_pdn) & BIT(8))) /* L1_PDN_ACK == 0 */
			break;
		udelay(1);
	}

	/* 4. Release SRAM isolation (SRAM_ISOINT_B=1, SRAM_CKISO=0), enable clock, release reset */
	writel_relaxed(readl_relaxed(ctl) | BIT(6), ctl);  /* SRAM_ISOINT_B = 1 */
	writel_relaxed(readl_relaxed(ctl) & ~BIT(5), ctl); /* SRAM_CKISO = 0 */
	writel_relaxed(readl_relaxed(ctl) & ~BIT(4), ctl); /* PWR_CLK_DIS = 0 */
	writel_relaxed(readl_relaxed(ctl) | BIT(0), ctl);  /* PWR_RST_B = 1 */
	wmb();
	pr_info("psci: MT6735 SPM powered on CPU%u (ctl=0x%x, l1=0x%x)\\n",
		cpu, readl_relaxed(ctl), readl_relaxed(l1_pdn));
}
"""

def main():
    txt = open(PSCI_C).read()
    if "mt6735_spm_cpu_power_on" in txt:
        print("[SKIP] mt6735_spm_cpu_power_on already patched")
        return

    old = """static int __psci_cpu_on(u32 fn, unsigned long cpuid, unsigned long entry_point)
{
\tint err;

\terr = invoke_psci_fn(fn, cpuid, entry_point, 0);
\treturn psci_to_linux_errno(err);
}"""
    new = HELPER + """
static int __psci_cpu_on(u32 fn, unsigned long cpuid, unsigned long entry_point)
{
\tint err;

\terr = invoke_psci_fn(fn, cpuid, entry_point, 0);
\tif (!err)
\t\tmt6735_spm_cpu_power_on(cpuid);
\treturn psci_to_linux_errno(err);
}"""
    assert old in txt, "Target __psci_cpu_on not found in psci.c"
    open(PSCI_C, "w").write(txt.replace(old, new, 1))
    print("[OK] Patched drivers/firmware/psci/psci.c with exact MT6735 4-core SMP sequence!")


if __name__ == "__main__":
    main()
