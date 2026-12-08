// SPDX-License-Identifier: GPL-2.0-only
/*
 * MediaTek MT6328 PMIC Battery & USB Power Supply + Fuel Gauge Driver
 *
 * MT6328 AUXADC trigger sequence & FGADC registers verified against MT6735 BSP
 * and g8row/pocketdeck mt6328-auxadc.c:
 *   - Enable TOP_CLKSQ (0x028a BIT 8), AUXADC_CON0 (0x0e94 BIT 15), AUXADC_CON12 (0x0eb0 BIT 7)
 *   - Trigger AP conversion via AUXADC_RQST0_SET (0x0e8a = BIT(ch))
 *   - Poll RDY (BIT 15) on channel AP output register:
 *       CH0 BATSNS (15-bit, /3 internal): 0x0e2e -> mV = raw * 5400 / 32768
 *       CH2 VCDT   (12-bit, board div):   0x0e04 -> mV = raw * 15120 / 4096
 *   - FGADC (0x0ca4/0x0cb2): signed battery current (positive = charging)
 */

#include <linux/delay.h>
#include <linux/math64.h>
#include <linux/mfd/mt6397/core.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>

#define MT6328_TOP_CKPDN_CON2_CLR	0x024c
#define MT6328_FGADC_ANA_CK_PDN		BIT(2)
#define MT6328_FGADC_DIG_CK_PDN		BIT(3)
#define MT6328_TOP_CLKSQ		0x028a
#define MT6328_CLKSQ_EN_AUX_AP		BIT(8)

#define MT6328_FGADC_CON0		0x0ca4
#define MT6328_FG_ON_CFG		0x0029
#define MT6328_FG_RESET			0x7100
#define MT6328_FG_SW_READ_PRE		0x0200
#define MT6328_FG_LATCHDATA_ST		BIT(10)
#define MT6328_FG_SW_CLEAR		0x0800
#define MT6328_FGADC_CON7		0x0cb2
#define MT6328_FGADC_CON11		0x0cba

#define MT6328_AUXADC_VCDT_REG		0x0e04 /* CH2: 12-bit */
#define MT6328_AUXADC_BATSNS_AP_REG	0x0e2e /* CH0: 15-bit */
#define MT6328_AUXADC_RQST0_SET		0x0e8a
#define MT6328_AUXADC_CON0		0x0e94
#define MT6328_AUXADC_CK_AON		BIT(15)
#define MT6328_AUXADC_CON12		0x0eb0
#define MT6328_AUXADC_VBUF_EN		BIT(7)
#define MT6328_AUXADC_RDY		BIT(15)

struct mt6328_battery {
	struct device *dev;
	struct regmap *regmap;
	struct mutex lock;
	struct power_supply *bat_psy;
	struct power_supply *usb_psy;
	bool fg_ready;
};

static int mt6328_auxadc_read_ch(struct mt6328_battery *b, int ch, u16 out_reg, int bits, int *raw)
{
	unsigned int v = 0;
	int ret;

	mutex_lock(&b->lock);
	ret = regmap_set_bits(b->regmap, MT6328_AUXADC_CON0, MT6328_AUXADC_CK_AON);
	if (!ret)
		ret = regmap_set_bits(b->regmap, MT6328_AUXADC_CON12, MT6328_AUXADC_VBUF_EN);
	if (!ret)
		ret = regmap_set_bits(b->regmap, MT6328_TOP_CLKSQ, MT6328_CLKSQ_EN_AUX_AP);
	if (!ret)
		ret = regmap_write(b->regmap, MT6328_AUXADC_RQST0_SET, BIT(ch));
	if (!ret) {
		udelay(50);
		ret = regmap_read_poll_timeout(b->regmap, out_reg, v,
					       v & MT6328_AUXADC_RDY, 1000, 30000);
	}
	mutex_unlock(&b->lock);
	if (ret)
		return ret;
	*raw = v & GENMASK(bits - 1, 0);
	return 0;
}

static int mt6328_read_vbat_uv(struct mt6328_battery *b, int *uv)
{
	int raw = 0, ret;

	ret = mt6328_auxadc_read_ch(b, 0, MT6328_AUXADC_BATSNS_AP_REG, 15, &raw);
	if (ret)
		return ret;
	/* 15-bit, 1800mV * 3 = 5400mV full scale */
	*uv = (int)div_u64((u64)raw * 5400000ULL, 32768U);
	return 0;
}

static int mt6328_read_vusb_uv(struct mt6328_battery *b, int *uv)
{
	int raw = 0, ret;

	ret = mt6328_auxadc_read_ch(b, 2, MT6328_AUXADC_VCDT_REG, 12, &raw);
	if (ret)
		return ret;
	/* 12-bit, board divider ~15120mV full scale */
	*uv = (int)div_u64((u64)raw * 15120000ULL, 4096U);
	return 0;
}

static int mt6328_fg_init(struct mt6328_battery *b)
{
	int ret;

	ret = regmap_write(b->regmap, MT6328_TOP_CKPDN_CON2_CLR,
			   MT6328_FGADC_ANA_CK_PDN | MT6328_FGADC_DIG_CK_PDN);
	if (!ret)
		ret = regmap_update_bits(b->regmap, MT6328_FGADC_CON0, 0x00ff, MT6328_FG_ON_CFG & ~1);
	if (!ret)
		ret = regmap_update_bits(b->regmap, MT6328_FGADC_CON0, 0x00ff, MT6328_FG_ON_CFG);
	if (!ret)
		ret = regmap_update_bits(b->regmap, MT6328_FGADC_CON0, 0xff00, MT6328_FG_RESET);
	if (!ret)
		ret = regmap_update_bits(b->regmap, MT6328_FGADC_CON11, 0x000f, 8);
	return ret;
}

static int mt6328_read_fg_ua(struct mt6328_battery *b, int *ua)
{
	unsigned int v = 0, out = 0;
	int ret, ret2;

	if (!b->fg_ready)
		return -ENODATA;

	mutex_lock(&b->lock);
	ret = regmap_update_bits(b->regmap, MT6328_FGADC_CON0, 0xff00, MT6328_FG_SW_READ_PRE);
	if (!ret)
		ret = regmap_read_poll_timeout(b->regmap, MT6328_FGADC_CON0, v,
					       v & MT6328_FG_LATCHDATA_ST, 100, 20000);
	if (!ret)
		ret = regmap_read(b->regmap, MT6328_FGADC_CON7, &out);
	ret2 = regmap_update_bits(b->regmap, MT6328_FGADC_CON0, 0xff00, MT6328_FG_SW_CLEAR);
	if (!ret2)
		ret2 = regmap_read_poll_timeout(b->regmap, MT6328_FGADC_CON0, v,
						!(v & MT6328_FG_LATCHDATA_ST), 100, 20000);
	regmap_update_bits(b->regmap, MT6328_FGADC_CON0, 0xff00, 0);
	mutex_unlock(&b->lock);
	if (ret || ret2)
		return ret ? ret : ret2;

	/* 158.122 uA/LSB @ 20mOhm (316.244 uA/LSB @ 10mOhm) */
	*ua = (int)div_s64((s64)(s16)out * 316244LL, 1000);
	return 0;
}

static int mt6328_vbat_to_cap(int uv)
{
	static const int mv_lut[] = { 3400, 3600, 3700, 3750, 3800, 3850, 3920, 4000, 4080, 4150, 4200 };
	static const int pc_lut[] = {    0,   10,   20,   30,   45,   60,   72,   82,   90,   96,  100 };
	int mv = uv / 1000;
	int i;

	if (mv <= mv_lut[0])
		return 0;
	if (mv >= mv_lut[ARRAY_SIZE(mv_lut) - 1])
		return 100;
	for (i = 0; i < (int)ARRAY_SIZE(mv_lut) - 1; i++) {
		if (mv <= mv_lut[i + 1]) {
			return pc_lut[i] + (mv - mv_lut[i]) * (pc_lut[i + 1] - pc_lut[i]) /
					   (mv_lut[i + 1] - mv_lut[i]);
		}
	}
	return 100;
}

static enum power_supply_property mt6328_bat_props[] = {
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_TECHNOLOGY,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_CURRENT_NOW,
	POWER_SUPPLY_PROP_CAPACITY,
};

static int mt6328_bat_get_prop(struct power_supply *psy, enum power_supply_property psp,
			       union power_supply_propval *val)
{
	struct mt6328_battery *b = power_supply_get_drvdata(psy);
	int vbat = 0, vusb = 0, curr = 0, ret;

	switch (psp) {
	case POWER_SUPPLY_PROP_PRESENT:
		val->intval = 1;
		return 0;
	case POWER_SUPPLY_PROP_TECHNOLOGY:
		val->intval = POWER_SUPPLY_TECHNOLOGY_LIPO;
		return 0;
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		ret = mt6328_read_vbat_uv(b, &vbat);
		if (ret)
			return ret;
		val->intval = vbat;
		return 0;
	case POWER_SUPPLY_PROP_CURRENT_NOW:
		ret = mt6328_read_fg_ua(b, &curr);
		if (ret)
			return ret;
		val->intval = curr;
		return 0;
	case POWER_SUPPLY_PROP_CAPACITY:
		ret = mt6328_read_vbat_uv(b, &vbat);
		if (ret)
			return ret;
		val->intval = mt6328_vbat_to_cap(vbat);
		return 0;
	case POWER_SUPPLY_PROP_STATUS:
		ret = mt6328_read_vusb_uv(b, &vusb);
		if (ret)
			return ret;
		ret = mt6328_read_vbat_uv(b, &vbat);
		if (ret)
			return ret;
		if (vusb > 4000000)
			val->intval = (vbat >= 4180000) ? POWER_SUPPLY_STATUS_FULL
							: POWER_SUPPLY_STATUS_CHARGING;
		else
			val->intval = POWER_SUPPLY_STATUS_DISCHARGING;
		return 0;
	default:
		return -EINVAL;
	}
}

static const struct power_supply_desc mt6328_bat_desc = {
	.name           = "battery",
	.type           = POWER_SUPPLY_TYPE_BATTERY,
	.properties     = mt6328_bat_props,
	.num_properties = ARRAY_SIZE(mt6328_bat_props),
	.get_property   = mt6328_bat_get_prop,
};

static enum power_supply_property mt6328_usb_props[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
};

static int mt6328_usb_get_prop(struct power_supply *psy, enum power_supply_property psp,
			       union power_supply_propval *val)
{
	struct mt6328_battery *b = power_supply_get_drvdata(psy);
	int vusb = 0, ret;

	ret = mt6328_read_vusb_uv(b, &vusb);
	if (ret)
		return ret;
	if (psp == POWER_SUPPLY_PROP_ONLINE)
		val->intval = (vusb > 4000000) ? 1 : 0;
	else if (psp == POWER_SUPPLY_PROP_VOLTAGE_NOW)
		val->intval = vusb;
	else
		return -EINVAL;
	return 0;
}

static const struct power_supply_desc mt6328_usb_desc = {
	.name           = "usb",
	.type           = POWER_SUPPLY_TYPE_USB,
	.properties     = mt6328_usb_props,
	.num_properties = ARRAY_SIZE(mt6328_usb_props),
	.get_property   = mt6328_usb_get_prop,
};

static int mt6328_battery_probe(struct platform_device *pdev)
{
	struct mt6397_chip *mt6397 = dev_get_drvdata(pdev->dev.parent);
	struct power_supply_config psy_cfg = {};
	struct mt6328_battery *b;
	int vbat = 0, vusb = 0, curr = 0;

	if (!mt6397 || !mt6397->regmap)
		return -ENODEV;

	b = devm_kzalloc(&pdev->dev, sizeof(*b), GFP_KERNEL);
	if (!b)
		return -ENOMEM;

	b->dev = &pdev->dev;
	b->regmap = mt6397->regmap;
	mutex_init(&b->lock);

	if (!mt6328_fg_init(b))
		b->fg_ready = true;

	psy_cfg.drv_data = b;
	b->bat_psy = devm_power_supply_register(&pdev->dev, &mt6328_bat_desc, &psy_cfg);
	if (IS_ERR(b->bat_psy))
		return PTR_ERR(b->bat_psy);

	b->usb_psy = devm_power_supply_register(&pdev->dev, &mt6328_usb_desc, &psy_cfg);
	if (IS_ERR(b->usb_psy))
		return PTR_ERR(b->usb_psy);

	mt6328_read_vbat_uv(b, &vbat);
	mt6328_read_vusb_uv(b, &vusb);
	mt6328_read_fg_ua(b, &curr);
	dev_info(&pdev->dev, "MT6328 battery+FG ready (VBAT=%d mV, VUSB=%d mV, I=%d mA, cap=%d%%)\n",
		 vbat / 1000, vusb / 1000, curr / 1000, mt6328_vbat_to_cap(vbat));
	return 0;
}

static struct platform_driver mt6328_battery_driver = {
	.probe = mt6328_battery_probe,
	.driver = {
		.name = "mt6328-battery",
	},
};
module_platform_driver(mt6328_battery_driver);

MODULE_DESCRIPTION("MediaTek MT6328 PMIC Battery, USB & Fuel Gauge Monitor (64-bit Mainline)");
MODULE_LICENSE("GPL");
