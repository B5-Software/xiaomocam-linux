// SPDX-License-Identifier: GPL-2.0-only
/*
 * Mainline Linux 7.x V4L2 I2C Camera Sensor Subdev Driver for Samsung S5K3L8 (13MP)
 * (XiaomoCamera MT6737T — i2c-0 @ 0x10, 4-lane MIPI CSI-2 RAW10, CMMCLK0=GPIO45)
 */

#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/pm_runtime.h>
#include <linux/regulator/consumer.h>
#include <media/v4l2-ctrls.h>
#include <media/v4l2-device.h>
#include <media/v4l2-subdev.h>

#include "s5k3l8_regs.h"

#define S5K3L8_REG_MODEL_ID          0x0000
#define S5K3L8_REG_REV_NUM           0x0002
#define S5K3L8_REG_FRAME_COUNT       0x0005
#define S5K3L8_REG_MODE_SELECT       0x0100
#define S5K3L8_REG_COARSE_INT_TIME   0x0202
#define S5K3L8_REG_ANALOG_GAIN       0x0204
#define S5K3L8_REG_FRAME_LEN_LINES   0x0340
#define S5K3L8_REG_TEST_PATTERN      0x0600

#define S5K3L8_CHIP_ID               0x30c8

#define S5K3L8_PREVIEW_W             2104
#define S5K3L8_PREVIEW_H             1560
#define S5K3L8_CAPTURE_W             4208
#define S5K3L8_CAPTURE_H             3120

/* MT6735 SENINF MCLK helper (0x15008000): drives 24 MHz CMMCLK0 from 48 MHz camtg_sel */
#define MT6735_SENINF_BASE           0x15008000UL
#define MT6735_SENINF_TOP_CTRL       0x0000
#define MT6735_SENINF1_CTRL          0x0100
#define MT6735_SENINF_TG1_PH_CNT     0x0200
#define MT6735_SENINF_TG1_SEN_CK     0x0204

static const char * const s5k3l8_supply_names[] = {
	"vcamio", /* 1.8V I/O */
	"vcama",  /* 2.8V Analog */
	"vcamd",  /* 1.2V Digital */
	"vcamaf", /* 2.8V AF VCM */
};

static const int s5k3l8_supply_uv[] = {
	1800000,
	2800000,
	1200000,
	2800000,
};

struct s5k3l8 {
	struct i2c_client *client;
	struct mutex lock;
	struct v4l2_subdev sd;
	struct media_pad pad;
	struct v4l2_ctrl_handler ctrl_handler;
	struct regulator_bulk_data supplies[ARRAY_SIZE(s5k3l8_supply_names)];
	struct gpio_desc *ldo_gpio;
	struct gpio_desc *pwdn_gpio;
	struct gpio_desc *reset_gpio;
	struct clk *mclk;
	struct clk *mclk_parent;
	struct clk *seninf_clk;
	struct clk *sen_tg_clk;
	struct clk *cam_smi_clk;
	struct clk *cam_cam_clk;
	struct clk *larb2_clk;
	void __iomem *seninf_base;
	u16 chip_id;
	u16 chip_rev;
	u32 width;
	u32 height;
	bool powered;
	bool streaming;
	int power_count;
};

static inline struct s5k3l8 *to_s5k3l8(struct v4l2_subdev *sd)
{
	return container_of(sd, struct s5k3l8, sd);
}

static int s5k3l8_read8(struct i2c_client *client, u16 reg, u8 *val)
{
	u8 rbuf[2] = { (u8)(reg >> 8), (u8)(reg & 0xff) };
	u8 v = 0;
	struct i2c_msg msgs[2] = {
		{ .addr = client->addr, .flags = 0, .len = 2, .buf = rbuf },
		{ .addr = client->addr, .flags = I2C_M_RD, .len = 1, .buf = &v },
	};
	int ret = i2c_transfer(client->adapter, msgs, 2);
	if (ret != 2)
		return ret < 0 ? ret : -EIO;
	*val = v;
	return 0;
}

static int s5k3l8_read16(struct i2c_client *client, u16 reg, u16 *val)
{
	u8 rbuf[2] = { (u8)(reg >> 8), (u8)(reg & 0xff) };
	u8 vbuf[2] = { 0, 0 };
	struct i2c_msg msgs[2] = {
		{ .addr = client->addr, .flags = 0, .len = 2, .buf = rbuf },
		{ .addr = client->addr, .flags = I2C_M_RD, .len = 2, .buf = vbuf },
	};
	int ret = i2c_transfer(client->adapter, msgs, 2);
	if (ret != 2)
		return ret < 0 ? ret : -EIO;
	*val = ((u16)vbuf[0] << 8) | vbuf[1];
	return 0;
}

static int s5k3l8_write8(struct i2c_client *client, u16 reg, u8 val)
{
	u8 buf[3] = { (u8)(reg >> 8), (u8)(reg & 0xff), val };
	int ret = i2c_master_send(client, buf, 3);
	return ret == 3 ? 0 : (ret < 0 ? ret : -EIO);
}

static int s5k3l8_write16(struct i2c_client *client, u16 reg, u16 val)
{
	u8 buf[4] = {
		(u8)(reg >> 8), (u8)(reg & 0xff),
		(u8)(val >> 8), (u8)(val & 0xff),
	};
	int ret = i2c_master_send(client, buf, 4);
	return ret == 4 ? 0 : (ret < 0 ? ret : -EIO);
}

static int s5k3l8_write_table(struct i2c_client *client,
			      const struct s5k3l8_reg *regs, size_t n)
{
	size_t i;
	int ret;

	for (i = 0; i < n; i++) {
		ret = s5k3l8_write16(client, regs[i].reg, regs[i].val);
		if (ret) {
			dev_err(&client->dev, "write reg 0x%04x=0x%04x failed (%zu/%zu): %d\n",
				regs[i].reg, regs[i].val, i, n, ret);
			return ret;
		}
	}
	return 0;
}

static int s5k3l8_power_on(struct s5k3l8 *s)
{
	int i, ret;

	if (s->powered)
		return 0;

	gpiod_set_value_cansleep(s->reset_gpio, 0);
	gpiod_set_value_cansleep(s->pwdn_gpio, 0);

	for (i = 0; i < ARRAY_SIZE(s->supplies); i++) {
		ret = regulator_set_voltage(s->supplies[i].consumer,
					    s5k3l8_supply_uv[i],
					    s5k3l8_supply_uv[i]);
		if (ret)
			dev_warn(&s->client->dev, "set_voltage %s=%duV failed: %d\n",
				 s5k3l8_supply_names[i], s5k3l8_supply_uv[i], ret);
	}

	gpiod_set_value_cansleep(s->ldo_gpio, 1);
	ret = regulator_bulk_enable(ARRAY_SIZE(s->supplies), s->supplies);
	if (ret) {
		dev_err(&s->client->dev, "failed to enable camera regulators: %d\n", ret);
		return ret;
	}

	if (s->mclk && s->mclk_parent)
		clk_set_parent(s->mclk, s->mclk_parent);
	if (s->mclk)
		clk_prepare_enable(s->mclk);
	if (s->larb2_clk)
		clk_prepare_enable(s->larb2_clk);
	if (s->cam_smi_clk)
		clk_prepare_enable(s->cam_smi_clk);
	if (s->cam_cam_clk)
		clk_prepare_enable(s->cam_cam_clk);
	if (s->sen_tg_clk)
		clk_prepare_enable(s->sen_tg_clk);
	if (s->seninf_clk)
		clk_prepare_enable(s->seninf_clk);

	if (s->seninf_base) {
		/*
		 * Exact MT6735 SENINF MCLK1 (CMMCLK0 = GPIO45, 48 MHz / 2 = 24 MHz):
		 *  - SENINF_TOP_CTRL   (0x15008000): clear 0xc00, set 0x300
		 *  - SENINF_TG1_SEN_CK (0x15008204): = 0x00010001 (CLKCNT=1, CLKFL=1)
		 *  - SENINF_TG1_PH_CNT (0x15008200): = 0xb0000001 (PCEN | MCLK1_EN | CLK_POL | TGCLK_SEL=1)
		 *  - SENINF1_CTRL      (0x15008100): |= 0x00000001 (SENINF1_EN)
		 */
		u32 top = readl(s->seninf_base + MT6735_SENINF_TOP_CTRL);
		writel((top & ~0x00000c00U) | 0x00000300U, s->seninf_base + MT6735_SENINF_TOP_CTRL);
		writel(0x00010001, s->seninf_base + MT6735_SENINF_TG1_SEN_CK);
		writel(0xb0000001, s->seninf_base + MT6735_SENINF_TG1_PH_CNT);
		writel(readl(s->seninf_base + MT6735_SENINF1_CTRL) | 0x00000001,
		       s->seninf_base + MT6735_SENINF1_CTRL);
	}

	usleep_range(5000, 8000);
	gpiod_set_value_cansleep(s->pwdn_gpio, 1);
	usleep_range(5000, 8000);
	gpiod_set_value_cansleep(s->reset_gpio, 1);
	usleep_range(10000, 15000);

	s->powered = true;
	return 0;
}

static void s5k3l8_power_off(struct s5k3l8 *s)
{
	if (!s->powered)
		return;

	gpiod_set_value_cansleep(s->reset_gpio, 0);
	gpiod_set_value_cansleep(s->pwdn_gpio, 0);
	usleep_range(1000, 2000);

	if (s->seninf_base)
		writel(0x0, s->seninf_base + MT6735_SENINF_TG1_PH_CNT);
	if (s->seninf_clk)
		clk_disable_unprepare(s->seninf_clk);
	if (s->sen_tg_clk)
		clk_disable_unprepare(s->sen_tg_clk);
	if (s->cam_cam_clk)
		clk_disable_unprepare(s->cam_cam_clk);
	if (s->cam_smi_clk)
		clk_disable_unprepare(s->cam_smi_clk);
	if (s->larb2_clk)
		clk_disable_unprepare(s->larb2_clk);
	if (s->mclk)
		clk_disable_unprepare(s->mclk);

	regulator_bulk_disable(ARRAY_SIZE(s->supplies), s->supplies);
	gpiod_set_value_cansleep(s->ldo_gpio, 0);
	s->powered = false;
	s->streaming = false;
}

static int s5k3l8_s_power(struct v4l2_subdev *sd, int on)
{
	struct s5k3l8 *s = to_s5k3l8(sd);
	int ret = 0;

	mutex_lock(&s->lock);
	if (on) {
		if (s->power_count == 0) {
			ret = s5k3l8_power_on(s);
			if (ret)
				goto out;
		}
		s->power_count++;
	} else {
		if (s->power_count > 0 && --s->power_count == 0)
			s5k3l8_power_off(s);
	}
out:
	mutex_unlock(&s->lock);
	return ret;
}

static int s5k3l8_s_stream(struct v4l2_subdev *sd, int enable)
{
	struct s5k3l8 *s = to_s5k3l8(sd);
	int ret = 0;
	u16 mode_rb = 0;
	u8 fc1 = 0, fc2 = 0;

	mutex_lock(&s->lock);
	if (enable) {
		if (!s->powered) {
			ret = s5k3l8_power_on(s);
			if (ret)
				goto out;
		}
		ret = s5k3l8_write_table(s->client, s5k3l8_init_regs,
					 ARRAY_SIZE(s5k3l8_init_regs));
		if (ret)
			goto out;
		/* Continuous MIPI clock mode (end of sensor_init in s5k3l8mipiraw_Sensor.c) */
		s5k3l8_write8(s->client, 0xb0a0, 0x7d);

		if (s->width >= S5K3L8_CAPTURE_W)
			ret = s5k3l8_write_table(s->client, s5k3l8_capture_regs,
						 ARRAY_SIZE(s5k3l8_capture_regs));
		else
			ret = s5k3l8_write_table(s->client, s5k3l8_preview_regs,
						 ARRAY_SIZE(s5k3l8_preview_regs));
		if (ret)
			goto out;

		/* Apply user V4L2 controls (exposure, gain, test pattern) */
		s->streaming = true;
		__v4l2_ctrl_handler_setup(&s->ctrl_handler);

		/* Direct register page + S5K3L8 stream-on (preserve 0x3c1e!) */
		s5k3l8_write16(s->client, 0x6028, 0x4000);
		ret = s5k3l8_write16(s->client, S5K3L8_REG_MODE_SELECT, 0x0100);
		if (ret) {
			s->streaming = false;
			goto out;
		}
		msleep(20);
		s5k3l8_read16(s->client, S5K3L8_REG_MODE_SELECT, &mode_rb);
		s5k3l8_read8(s->client, S5K3L8_REG_FRAME_COUNT, &fc1);
		msleep(45);
		s5k3l8_read8(s->client, S5K3L8_REG_FRAME_COUNT, &fc2);
		dev_info(&s->client->dev,
			 "S5K3L8 streaming ON (%ux%u 4-lane MIPI RAW10, 0x0100=0x%04x fc=%u->%u)\n",
			 s->width, s->height, mode_rb, fc1, fc2);
	} else {
		if (s->powered) {
			s5k3l8_write16(s->client, 0x6028, 0x4000);
			s5k3l8_write16(s->client, S5K3L8_REG_MODE_SELECT, 0x0000);
		}
		s->streaming = false;
		dev_info(&s->client->dev, "S5K3L8 streaming OFF\n");
	}
out:
	mutex_unlock(&s->lock);
	return ret;
}

static int s5k3l8_s_ctrl(struct v4l2_ctrl *ctrl)
{
	struct s5k3l8 *s = container_of(ctrl->handler, struct s5k3l8, ctrl_handler);

	if (!s->powered)
		return 0;

	switch (ctrl->id) {
	case V4L2_CID_EXPOSURE:
		/* Ensure frame length lines >= exposure + 8 (default 0x0c86 = 3206) */
		s5k3l8_write16(s->client, S5K3L8_REG_FRAME_LEN_LINES,
			       (u16)max_t(s32, 3206, ctrl->val + 8));
		return s5k3l8_write16(s->client, S5K3L8_REG_COARSE_INT_TIME, (u16)ctrl->val);
	case V4L2_CID_ANALOGUE_GAIN:
		return s5k3l8_write16(s->client, S5K3L8_REG_ANALOG_GAIN, (u16)ctrl->val);
	case V4L2_CID_TEST_PATTERN:
		return s5k3l8_write16(s->client, S5K3L8_REG_TEST_PATTERN, (u16)ctrl->val);
	default:
		return -EINVAL;
	}
}

static const struct v4l2_ctrl_ops s5k3l8_ctrl_ops = {
	.s_ctrl = s5k3l8_s_ctrl,
};

static int s5k3l8_get_fmt(struct v4l2_subdev *sd,
			  struct v4l2_subdev_state *state,
			  struct v4l2_subdev_format *fmt)
{
	struct s5k3l8 *s = to_s5k3l8(sd);

	mutex_lock(&s->lock);
	fmt->format.width = s->width;
	fmt->format.height = s->height;
	fmt->format.code = MEDIA_BUS_FMT_SGRBG10_1X10;
	fmt->format.field = V4L2_FIELD_NONE;
	fmt->format.colorspace = V4L2_COLORSPACE_RAW;
	mutex_unlock(&s->lock);
	return 0;
}

static int s5k3l8_set_fmt(struct v4l2_subdev *sd,
			  struct v4l2_subdev_state *state,
			  struct v4l2_subdev_format *fmt)
{
	struct s5k3l8 *s = to_s5k3l8(sd);

	mutex_lock(&s->lock);
	if (fmt->format.width > 3000 || fmt->format.height > 2000) {
		s->width = S5K3L8_CAPTURE_W;
		s->height = S5K3L8_CAPTURE_H;
	} else {
		s->width = S5K3L8_PREVIEW_W;
		s->height = S5K3L8_PREVIEW_H;
	}
	fmt->format.width = s->width;
	fmt->format.height = s->height;
	fmt->format.code = MEDIA_BUS_FMT_SGRBG10_1X10;
	fmt->format.field = V4L2_FIELD_NONE;
	fmt->format.colorspace = V4L2_COLORSPACE_RAW;
	mutex_unlock(&s->lock);
	return 0;
}

static const struct v4l2_subdev_core_ops s5k3l8_core_ops = {
	.s_power = s5k3l8_s_power,
};

static const struct v4l2_subdev_video_ops s5k3l8_video_ops = {
	.s_stream = s5k3l8_s_stream,
};

static const struct v4l2_subdev_pad_ops s5k3l8_pad_ops = {
	.get_fmt = s5k3l8_get_fmt,
	.set_fmt = s5k3l8_set_fmt,
};

static const struct v4l2_subdev_ops s5k3l8_subdev_ops = {
	.core = &s5k3l8_core_ops,
	.video = &s5k3l8_video_ops,
	.pad = &s5k3l8_pad_ops,
};

static ssize_t chip_id_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct i2c_client *c = to_i2c_client(dev);
	struct s5k3l8 *s = to_s5k3l8(i2c_get_clientdata(c));
	return sysfs_emit(buf, "0x%04x (rev 0x%04x)\n", s->chip_id, s->chip_rev);
}
static DEVICE_ATTR_RO(chip_id);

static ssize_t frame_count_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct i2c_client *c = to_i2c_client(dev);
	struct s5k3l8 *s = to_s5k3l8(i2c_get_clientdata(c));
	u8 fc = 0;
	int ret = -ENODEV;

	mutex_lock(&s->lock);
	if (s->powered)
		ret = s5k3l8_read8(c, S5K3L8_REG_FRAME_COUNT, &fc);
	mutex_unlock(&s->lock);
	if (ret)
		return sysfs_emit(buf, "off (%d)\n", ret);
	return sysfs_emit(buf, "%u\n", fc);
}
static DEVICE_ATTR_RO(frame_count);

static ssize_t sensor_power_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct i2c_client *c = to_i2c_client(dev);
	struct s5k3l8 *s = to_s5k3l8(i2c_get_clientdata(c));
	return sysfs_emit(buf, "%d\n", s->powered ? 1 : 0);
}

static ssize_t sensor_power_store(struct device *dev, struct device_attribute *attr,
				  const char *buf, size_t count)
{
	struct i2c_client *c = to_i2c_client(dev);
	struct s5k3l8 *s = to_s5k3l8(i2c_get_clientdata(c));
	bool on;

	if (kstrtobool(buf, &on))
		return -EINVAL;
	s5k3l8_s_power(&s->sd, on ? 1 : 0);
	return count;
}
static DEVICE_ATTR_RW(sensor_power);

static struct attribute *s5k3l8_attrs[] = {
	&dev_attr_chip_id.attr,
	&dev_attr_frame_count.attr,
	&dev_attr_sensor_power.attr,
	NULL,
};
ATTRIBUTE_GROUPS(s5k3l8);

static int s5k3l8_probe(struct i2c_client *client)
{
	struct s5k3l8 *s;
	u16 id = 0, rev = 0;
	int i, ret;

	s = devm_kzalloc(&client->dev, sizeof(*s), GFP_KERNEL);
	if (!s)
		return -ENOMEM;

	s->client = client;
	s->width = S5K3L8_PREVIEW_W;
	s->height = S5K3L8_PREVIEW_H;
	mutex_init(&s->lock);

	for (i = 0; i < ARRAY_SIZE(s5k3l8_supply_names); i++)
		s->supplies[i].supply = s5k3l8_supply_names[i];
	ret = devm_regulator_bulk_get(&client->dev, ARRAY_SIZE(s->supplies), s->supplies);
	if (ret)
		return dev_err_probe(&client->dev, ret, "failed to get camera supplies\n");

	s->ldo_gpio = devm_gpiod_get_optional(&client->dev, "ldo", GPIOD_OUT_LOW);
	if (IS_ERR(s->ldo_gpio))
		return PTR_ERR(s->ldo_gpio);
	s->pwdn_gpio = devm_gpiod_get_optional(&client->dev, "pwdn", GPIOD_OUT_LOW);
	if (IS_ERR(s->pwdn_gpio))
		return PTR_ERR(s->pwdn_gpio);
	s->reset_gpio = devm_gpiod_get_optional(&client->dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(s->reset_gpio))
		return PTR_ERR(s->reset_gpio);

	s->mclk = devm_clk_get_optional(&client->dev, "mclk");
	if (IS_ERR(s->mclk))
		return PTR_ERR(s->mclk);
	s->mclk_parent = devm_clk_get_optional(&client->dev, "mclk_parent");
	if (IS_ERR(s->mclk_parent))
		return PTR_ERR(s->mclk_parent);
	s->seninf_clk = devm_clk_get_optional(&client->dev, "seninf");
	if (IS_ERR(s->seninf_clk))
		return PTR_ERR(s->seninf_clk);
	s->sen_tg_clk = devm_clk_get_optional(&client->dev, "sen_tg");
	if (IS_ERR(s->sen_tg_clk))
		return PTR_ERR(s->sen_tg_clk);
	s->cam_smi_clk = devm_clk_get_optional(&client->dev, "cam_smi");
	if (IS_ERR(s->cam_smi_clk))
		return PTR_ERR(s->cam_smi_clk);
	s->cam_cam_clk = devm_clk_get_optional(&client->dev, "cam_cam");
	if (IS_ERR(s->cam_cam_clk))
		return PTR_ERR(s->cam_cam_clk);
	s->larb2_clk = devm_clk_get_optional(&client->dev, "larb2");
	if (IS_ERR(s->larb2_clk))
		return PTR_ERR(s->larb2_clk);

	s->seninf_base = devm_ioremap(&client->dev, MT6735_SENINF_BASE, 0x1000);

	pm_runtime_enable(&client->dev);
	pm_runtime_get_sync(&client->dev);

	ret = s5k3l8_power_on(s);
	if (ret)
		goto err_pm;

	ret = s5k3l8_read16(client, S5K3L8_REG_MODEL_ID, &id);
	if (!ret)
		s5k3l8_read16(client, S5K3L8_REG_REV_NUM, &rev);

	s->chip_id = id;
	s->chip_rev = rev;
	if (ret || id != S5K3L8_CHIP_ID) {
		dev_warn(&client->dev,
			 "S5K3L8 ID read ret=%d got=0x%04x (expected 0x%04x)\n",
			 ret, id, S5K3L8_CHIP_ID);
	} else {
		dev_info(&client->dev, "Samsung S5K3L8 13MP sensor detected! (id=0x%04x rev=0x%04x)\n",
			 id, rev);
	}

	v4l2_i2c_subdev_init(&s->sd, client, &s5k3l8_subdev_ops);
	s->sd.flags |= V4L2_SUBDEV_FL_HAS_DEVNODE;
	s->sd.entity.function = MEDIA_ENT_F_CAM_SENSOR;
	s->pad.flags = MEDIA_PAD_FL_SOURCE;

	static const char * const s5k3l8_tp_menu[] = {
		"Disabled",
		"Solid Color",
		"Color Bars",
		"Fade to Grey Color Bars",
		"PN9",
	};

	v4l2_ctrl_handler_init(&s->ctrl_handler, 3);
	v4l2_ctrl_new_std(&s->ctrl_handler, &s5k3l8_ctrl_ops, V4L2_CID_EXPOSURE, 4, 65535, 1, 1200);
	v4l2_ctrl_new_std(&s->ctrl_handler, &s5k3l8_ctrl_ops, V4L2_CID_ANALOGUE_GAIN, 32, 512, 1, 64);
	v4l2_ctrl_new_std_menu_items(&s->ctrl_handler, &s5k3l8_ctrl_ops,
				     V4L2_CID_TEST_PATTERN,
				     ARRAY_SIZE(s5k3l8_tp_menu) - 1, 0, 0,
				     s5k3l8_tp_menu);
	s->sd.ctrl_handler = &s->ctrl_handler;

	ret = media_entity_pads_init(&s->sd.entity, 1, &s->pad);
	if (ret)
		goto err_ctrl;

	ret = v4l2_async_register_subdev(&s->sd);
	if (ret)
		goto err_ent;

	/* Keep ISP power domain reference held (MT6735 SCPSYS ISP power-cycling stalls) */
	s5k3l8_power_off(s);
	return 0;

err_ent:
	media_entity_cleanup(&s->sd.entity);
err_ctrl:
	v4l2_ctrl_handler_free(&s->ctrl_handler);
	s5k3l8_power_off(s);
err_pm:
	pm_runtime_put(&client->dev);
	pm_runtime_disable(&client->dev);
	return ret;
}

static void s5k3l8_remove(struct i2c_client *client)
{
	struct v4l2_subdev *sd = i2c_get_clientdata(client);
	struct s5k3l8 *s = to_s5k3l8(sd);

	v4l2_async_unregister_subdev(sd);
	media_entity_cleanup(&sd->entity);
	v4l2_ctrl_handler_free(&s->ctrl_handler);
	s5k3l8_power_off(s);
	pm_runtime_disable(&client->dev);
}

static const struct of_device_id s5k3l8_of_match[] = {
	{ .compatible = "samsung,s5k3l8" },
	{ }
};
MODULE_DEVICE_TABLE(of, s5k3l8_of_match);

static struct i2c_driver s5k3l8_driver = {
	.driver = {
		.name = "s5k3l8",
		.of_match_table = s5k3l8_of_match,
		.dev_groups = s5k3l8_groups,
	},
	.probe = s5k3l8_probe,
	.remove = s5k3l8_remove,
};
module_i2c_driver(s5k3l8_driver);

MODULE_DESCRIPTION("Samsung S5K3L8 13MP MIPI CSI-2 Camera Sensor Driver (64-bit Mainline)");
MODULE_LICENSE("GPL");
