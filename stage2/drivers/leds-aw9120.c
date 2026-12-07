// SPDX-License-Identifier: GPL-2.0-only
/*
 * Mainline Linux 7.x I2C driver for Awinic AW9120 12-Channel LED Ring Controller
 * (XiaomoCamera MT6737T — 12-LED lens ring @ i2c1 0x58)
 */

#include <linux/delay.h>
#include <linux/i2c.h>
#include <linux/leds.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>

#define AW9120_NUM_LEDS          12
#define AW9120_REG_RSTR          0x00
#define AW9120_REG_GCR           0x01
#define AW9120_REG_LER1          0x50
#define AW9120_REG_LER2          0x51
#define AW9120_REG_LCR           0x52
#define AW9120_REG_PMR           0x53
#define AW9120_REG_RMR           0x54
#define AW9120_REG_CTRS1         0x55
#define AW9120_REG_CTRS2         0x56
#define AW9120_REG_IMAX1         0x57
#define AW9120_REG_IMAX2         0x58
#define AW9120_REG_IMAX3         0x59
#define AW9120_REG_DIM_BASE      0x20 /* 0x20..0x2B: 12-channel 8-bit PWM dimmers */

struct aw9120_dev {
	struct i2c_client *client;
	struct mutex lock;
	struct led_classdev ring_cdev;
	u8 channels[AW9120_NUM_LEDS];
};

static int aw9120_write16(struct i2c_client *client, u8 reg, u16 val)
{
	u8 buf[3] = { reg, (u8)(val >> 8), (u8)(val & 0xFF) };
	int ret = i2c_master_send(client, buf, 3);
	return ret == 3 ? 0 : (ret < 0 ? ret : -EIO);
}

static int aw9120_read16(struct i2c_client *client, u8 reg, u16 *val)
{
	u8 buf[2];
	struct i2c_msg msgs[2] = {
		{ .addr = client->addr, .flags = 0, .len = 1, .buf = &reg },
		{ .addr = client->addr, .flags = I2C_M_RD, .len = 2, .buf = buf },
	};
	int ret = i2c_transfer(client->adapter, msgs, 2);
	if (ret != 2)
		return ret < 0 ? ret : -EIO;
	*val = ((u16)buf[0] << 8) | buf[1];
	return 0;
}

static int aw9120_hw_init(struct aw9120_dev *aw)
{
	struct i2c_client *c = aw->client;
	u16 id = 0;
	int ret;

	ret = aw9120_read16(c, AW9120_REG_RSTR, &id);
	if (ret)
		return ret;
	dev_info(&c->dev, "AW9120 detected (chip_id=0x%04x)\n", id);

	/* Soft reset + enable LED module */
	ret = aw9120_write16(c, AW9120_REG_RSTR, 0x55AA);
	if (ret)
		return ret;
	usleep_range(2000, 4000);
	aw9120_write16(c, AW9120_REG_GCR, 0x0001);
	aw9120_write16(c, AW9120_REG_LER1, 0x0FFF); /* Enable all 12 LEDs */
	aw9120_write16(c, AW9120_REG_LER2, 0x0000);
	aw9120_write16(c, AW9120_REG_CTRS1, 0x0FFF); /* I2C direct PWM mode */
	aw9120_write16(c, AW9120_REG_CTRS2, 0x0000);
	aw9120_write16(c, AW9120_REG_IMAX1, 0x3333);
	aw9120_write16(c, AW9120_REG_IMAX2, 0x3333);
	aw9120_write16(c, AW9120_REG_IMAX3, 0x3333);
	return 0;
}

static int aw9120_ring_set(struct led_classdev *cdev, enum led_brightness br)
{
	struct aw9120_dev *aw = container_of(cdev, struct aw9120_dev, ring_cdev);
	int i;

	mutex_lock(&aw->lock);
	for (i = 0; i < AW9120_NUM_LEDS; i++) {
		aw->channels[i] = (u8)br;
		aw9120_write16(aw->client, AW9120_REG_DIM_BASE + i, (u16)br);
	}
	mutex_unlock(&aw->lock);
	return 0;
}

static ssize_t frame_store(struct device *dev, struct device_attribute *attr,
			   const char *buf, size_t count)
{
	struct aw9120_dev *aw = dev_get_drvdata(dev);
	unsigned int vals[AW9120_NUM_LEDS];
	int n, i;

	n = sscanf(buf, "%u %u %u %u %u %u %u %u %u %u %u %u",
		   &vals[0], &vals[1], &vals[2], &vals[3],
		   &vals[4], &vals[5], &vals[6], &vals[7],
		   &vals[8], &vals[9], &vals[10], &vals[11]);
	if (n != AW9120_NUM_LEDS)
		return -EINVAL;

	mutex_lock(&aw->lock);
	for (i = 0; i < AW9120_NUM_LEDS; i++) {
		aw->channels[i] = (u8)min(vals[i], 255U);
		aw9120_write16(aw->client, AW9120_REG_DIM_BASE + i, aw->channels[i]);
	}
	mutex_unlock(&aw->lock);
	return count;
}
static DEVICE_ATTR_WO(frame);

static struct attribute *aw9120_attrs[] = {
	&dev_attr_frame.attr,
	NULL,
};
ATTRIBUTE_GROUPS(aw9120);

static int aw9120_probe(struct i2c_client *client)
{
	struct aw9120_dev *aw;
	int ret;

	aw = devm_kzalloc(&client->dev, sizeof(*aw), GFP_KERNEL);
	if (!aw)
		return -ENOMEM;

	aw->client = client;
	mutex_init(&aw->lock);
	i2c_set_clientdata(client, aw);

	ret = aw9120_hw_init(aw);
	if (ret) {
		dev_warn(&client->dev, "AW9120 init I2C deferred/warn (%d), registering anyway\n", ret);
	}

	aw->ring_cdev.name = "aw9120:ring";
	aw->ring_cdev.max_brightness = 255;
	aw->ring_cdev.brightness_set_blocking = aw9120_ring_set;

	ret = devm_led_classdev_register(&client->dev, &aw->ring_cdev);
	if (ret)
		return ret;

	dev_info(&client->dev, "AW9120 12-LED lens ring registered\n");
	return 0;
}

static void aw9120_remove(struct i2c_client *client)
{
	struct aw9120_dev *aw = i2c_get_clientdata(client);
	int i;

	mutex_lock(&aw->lock);
	for (i = 0; i < AW9120_NUM_LEDS; i++)
		aw9120_write16(client, AW9120_REG_DIM_BASE + i, 0);
	mutex_unlock(&aw->lock);
}

static const struct of_device_id aw9120_of_match[] = {
	{ .compatible = "awinic,aw9120" },
	{ }
};
MODULE_DEVICE_TABLE(of, aw9120_of_match);

static struct i2c_driver aw9120_driver = {
	.driver = {
		.name = "leds-aw9120",
		.of_match_table = aw9120_of_match,
		.dev_groups = aw9120_groups,
	},
	.probe = aw9120_probe,
	.remove = aw9120_remove,
};
module_i2c_driver(aw9120_driver);

MODULE_DESCRIPTION("Awinic AW9120 12-Channel LED Ring Driver");
MODULE_LICENSE("GPL");
