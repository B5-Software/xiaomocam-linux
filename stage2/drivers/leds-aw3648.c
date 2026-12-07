// SPDX-License-Identifier: GPL-2.0-only
/*
 * Mainline Linux 7.x I2C driver for Awinic AW3648 Dual-LED Flash / Torch & 5V Boost
 * (XiaomoCamera MT6737T — also provides shared 5V boost standby for AW9120 ring LED)
 */

#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/leds.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>

#define AW3648_REG_ENABLE        0x01
#define AW3648_REG_IVFM          0x02
#define AW3648_REG_LED1_FLASH    0x03
#define AW3648_REG_LED2_FLASH    0x04
#define AW3648_REG_LED1_TORCH    0x05
#define AW3648_REG_LED2_TORCH    0x06
#define AW3648_REG_BOOST_CONF    0x07
#define AW3648_REG_TIMING        0x08
#define AW3648_REG_FLAGS1        0x0A
#define AW3648_REG_FLAGS2        0x0B
#define AW3648_REG_DEVICE_ID     0x0C

#define AW3648_MODE_STANDBY      0x00
#define AW3648_MODE_TORCH_BOTH   0x0B /* Mode=Torch(0x08) | LED1(0x01) | LED2(0x02) */
#define AW3648_MODE_FLASH_BOTH   0x0F /* Mode=Flash(0x0C) | LED1(0x01) | LED2(0x02) */
#define AW3648_MODE_BOOST_5V     0x13 /* 5V Boost Standby for AW9120 ring, 0mA on flash */

struct aw3648_dev {
	struct i2c_client *client;
	struct gpio_desc *hwen_gpio;
	struct gpio_desc *strobe_gpio;
	struct mutex lock;
	struct led_classdev torch_cdev;
	bool boost_5v_hold;
	u8 torch_level;
};

static int aw3648_apply_state(struct aw3648_dev *aw)
{
	int ret;

	if (aw->torch_level > 0) {
		gpiod_set_value_cansleep(aw->hwen_gpio, 1);
		usleep_range(500, 1000);
		i2c_smbus_write_byte_data(aw->client, AW3648_REG_LED1_TORCH, aw->torch_level);
		i2c_smbus_write_byte_data(aw->client, AW3648_REG_LED2_TORCH, aw->torch_level);
		ret = i2c_smbus_write_byte_data(aw->client, AW3648_REG_ENABLE, AW3648_MODE_TORCH_BOTH);
	} else if (aw->boost_5v_hold) {
		gpiod_set_value_cansleep(aw->hwen_gpio, 1);
		usleep_range(500, 1000);
		i2c_smbus_write_byte_data(aw->client, AW3648_REG_LED1_TORCH, 0x00);
		i2c_smbus_write_byte_data(aw->client, AW3648_REG_LED2_TORCH, 0x00);
		ret = i2c_smbus_write_byte_data(aw->client, AW3648_REG_ENABLE, AW3648_MODE_BOOST_5V);
	} else {
		i2c_smbus_write_byte_data(aw->client, AW3648_REG_LED1_TORCH, 0x00);
		i2c_smbus_write_byte_data(aw->client, AW3648_REG_LED2_TORCH, 0x00);
		ret = i2c_smbus_write_byte_data(aw->client, AW3648_REG_ENABLE, AW3648_MODE_STANDBY);
	}
	return ret;
}

static int aw3648_torch_set(struct led_classdev *cdev, enum led_brightness br)
{
	struct aw3648_dev *aw = container_of(cdev, struct aw3648_dev, torch_cdev);
	int ret;

	mutex_lock(&aw->lock);
	aw->torch_level = (u8)min_t(unsigned int, br, 0x3F);
	ret = aw3648_apply_state(aw);
	mutex_unlock(&aw->lock);
	return ret;
}

static ssize_t boost_5v_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct aw3648_dev *aw = dev_get_drvdata(dev);
	return sysfs_emit(buf, "%d\n", aw->boost_5v_hold ? 1 : 0);
}

static ssize_t boost_5v_store(struct device *dev, struct device_attribute *attr,
			      const char *buf, size_t count)
{
	struct aw3648_dev *aw = dev_get_drvdata(dev);
	bool val;
	int ret;

	ret = kstrtobool(buf, &val);
	if (ret)
		return ret;
	mutex_lock(&aw->lock);
	aw->boost_5v_hold = val;
	ret = aw3648_apply_state(aw);
	mutex_unlock(&aw->lock);
	return ret ? ret : count;
}
static DEVICE_ATTR_RW(boost_5v);

static ssize_t reg_store(struct device *dev, struct device_attribute *attr,
			 const char *buf, size_t count)
{
	struct aw3648_dev *aw = dev_get_drvdata(dev);
	unsigned int reg, val;

	if (sscanf(buf, "%x %x", &reg, &val) != 2)
		return -EINVAL;
	mutex_lock(&aw->lock);
	gpiod_set_value_cansleep(aw->hwen_gpio, 1);
	i2c_smbus_write_byte_data(aw->client, (u8)reg, (u8)val);
	mutex_unlock(&aw->lock);
	return count;
}
static DEVICE_ATTR_WO(reg);

static struct attribute *aw3648_attrs[] = {
	&dev_attr_boost_5v.attr,
	&dev_attr_reg.attr,
	NULL,
};
ATTRIBUTE_GROUPS(aw3648);

static int aw3648_probe(struct i2c_client *client)
{
	struct aw3648_dev *aw;
	int id, ret;

	aw = devm_kzalloc(&client->dev, sizeof(*aw), GFP_KERNEL);
	if (!aw)
		return -ENOMEM;

	aw->client = client;
	mutex_init(&aw->lock);
	i2c_set_clientdata(client, aw);

	aw->hwen_gpio = devm_gpiod_get_optional(&client->dev, "hwen", GPIOD_OUT_HIGH);
	if (IS_ERR(aw->hwen_gpio))
		return PTR_ERR(aw->hwen_gpio);

	aw->strobe_gpio = devm_gpiod_get_optional(&client->dev, "strobe", GPIOD_OUT_LOW);
	if (IS_ERR(aw->strobe_gpio))
		return PTR_ERR(aw->strobe_gpio);

	usleep_range(1000, 2000);
	id = i2c_smbus_read_byte_data(client, AW3648_REG_DEVICE_ID);
	dev_info(&client->dev, "AW3648 flash/boost probed (chip_id=0x%02x)\n", id < 0 ? 0 : id);

	aw->torch_cdev.name = "aw3648:torch";
	aw->torch_cdev.max_brightness = 0x3F;
	aw->torch_cdev.brightness_set_blocking = aw3648_torch_set;

	ret = devm_led_classdev_register(&client->dev, &aw->torch_cdev);
	if (ret)
		return ret;

	/* Default to 5V boost standby so AW9120 ring LED has power available */
	aw->boost_5v_hold = true;
	aw3648_apply_state(aw);
	return 0;
}

static void aw3648_remove(struct i2c_client *client)
{
	struct aw3648_dev *aw = i2c_get_clientdata(client);

	mutex_lock(&aw->lock);
	aw->torch_level = 0;
	aw->boost_5v_hold = false;
	aw3648_apply_state(aw);
	mutex_unlock(&aw->lock);
}

static const struct of_device_id aw3648_of_match[] = {
	{ .compatible = "awinic,aw3648" },
	{ }
};
MODULE_DEVICE_TABLE(of, aw3648_of_match);

static struct i2c_driver aw3648_driver = {
	.driver = {
		.name = "leds-aw3648",
		.of_match_table = aw3648_of_match,
		.dev_groups = aw3648_groups,
	},
	.probe = aw3648_probe,
	.remove = aw3648_remove,
};
module_i2c_driver(aw3648_driver);

MODULE_DESCRIPTION("Awinic AW3648 Dual-LED Flash/Torch & 5V Boost Driver");
MODULE_LICENSE("GPL");
