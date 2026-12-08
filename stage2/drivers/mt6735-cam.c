// SPDX-License-Identifier: GPL-2.0-only
/*
 * Mainline Linux 7.x V4L2 Camera Capture Driver for MediaTek MT6735 / MT6737T
 * (MIPI_RX_ANA_CSI0 + SENINF1 4-lane CSI-2 + ISP 3.0 Pass-1 TG1 -> PAK -> IMGO DMA)
 *
 * Register sequence informed by MediaTek MT6735/MT8163 ISP 3.0 SeninfDrvImp/IspDrvImp
 * and HuskerMinion/techo5 camera research (4-lane S5K3L8 adaptation for XiaomoCamera).
 */

#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/dma-mapping.h>
#include <linux/io.h>
#include <linux/kthread.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_graph.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/spinlock.h>
#include <media/v4l2-async.h>
#include <media/v4l2-ctrls.h>
#include <media/v4l2-device.h>
#include <media/v4l2-fwnode.h>
#include <media/v4l2-ioctl.h>
#include <media/videobuf2-dma-contig.h>
#include <media/videobuf2-v4l2.h>

/* ISP 3.0 Pass-1 CAM registers (MT6735/MT6737T D1, offset from 0x15004000) */
#define CAM_CTL_START          0x0000
#define CAM_CTL_EN_P1          0x0004
#define CAM_CTL_EN_P1_DMA      0x0008
#define CAM_CTL_SCENARIO       0x0024
#define CAM_CTL_FMT_SEL_P1     0x0028
#define CAM_CTL_SEL_P1         0x0034
#define CAM_CTL_SEL_GLOBAL     0x0040
#define CAM_CTL_INT_P1_EN      0x0048
#define CAM_CTL_INT_P1_STATUS  0x004c
#define CAM_CTL_SW_CTL         0x008c
#define CAM_CTL_DB_LOAD        0x00e0
#define CAM_CTL_IMGO_FBC       0x00f0
#define CAM_CTL_CLK_EN         0x0170
#define CAM_TG_SEN_MODE        0x0410
#define CAM_TG_VF_CON          0x0414
#define CAM_TG_SEN_GRAB_PXL    0x0418
#define CAM_TG_SEN_GRAB_LIN    0x041c
#define CAM_TG_PATH_CFG        0x0420
#define CAM_TG_INTER_ST        0x044c
#define CAM_IMGO_BASE_ADDR     0x3300
#define CAM_IMGO_OFST_ADDR     0x3304
#define CAM_IMGO_XSIZE         0x3308
#define CAM_IMGO_YSIZE         0x330c
#define CAM_IMGO_STRIDE        0x3310
#define CAM_IMGO_CON           0x3314
#define CAM_IMGO_CON2          0x3318
#define CAM_IMGO_CROP          0x331c
#define CAM_IMGO_ERR_STAT      0x358c

/* SENINF1 registers (offset from 0x15008000) */
#define SENINF_TOP_CTRL        0x0000
#define SENINF_TOP_MUX_CTRL    0x0008
#define SENINF1_CTRL           0x0100
#define SENINF1_MUX_CTRL       0x0120
#define SENINF1_MUX_INTSTA     0x0128
#define SENINF_TG1_PH_CNT      0x0200
#define SENINF_TG1_SEN_CK      0x0204
#define SENINF_TG1_TM_CTL      0x0208
#define SENINF_TG1_TM_SIZE     0x020c
#define SENINF_TG1_TM_CLK      0x0210
#define SENINF_MIPIRX_CON38    0x0338
#define SENINF_MIPIRX_CON3C    0x033c
#define SENINF_MIPIRX_CON44    0x0344
#define SENINF_MIPIRX_CON48    0x0348
#define SENINF1_CSI2_CTRL      0x0360
#define SENINF1_NCSI2_CTL      0x03a0
#define SENINF1_NCSI2_LNRD_TIM 0x03a8
#define SENINF1_NCSI2_DPCM     0x03ac
#define SENINF1_NCSI2_INT_EN   0x03b0
#define SENINF1_NCSI2_INT_STA  0x03b4
#define SENINF1_NCSI2_HSRX_DBG 0x03d8

struct mt6735_cam_buf {
	struct vb2_v4l2_buffer vb;
	struct list_head list;
	dma_addr_t dma_addr;
};

struct mt6735_cam {
	struct device *dev;
	void __iomem *cam;
	void __iomem *seninf;
	void __iomem *mipi;

	struct clk_bulk_data *clks;
	int num_clks;

	struct v4l2_device v4l2_dev;
	struct video_device vdev;
	struct vb2_queue queue;
	struct v4l2_async_notifier notifier;
	struct v4l2_subdev *sensor;

	struct mutex lock;
	spinlock_t buf_lock;
	struct list_head buf_queue;
	struct mt6735_cam_buf *active_buf;
	struct task_struct *poll_thread;

	struct v4l2_pix_format fmt;
	u32 mipi_lanes;
	u32 sequence;
	bool streaming;
	bool test_model;
};

static inline void reg_mask(void __iomem *base, u32 off, u32 clear, u32 set)
{
	u32 v = readl(base + off);
	writel((v & ~clear) | set, base + off);
}

static void mt6735_cam_fill_fmt(struct v4l2_pix_format *f)
{
	if (f->width > 3000 || f->height > 2000) {
		f->width = 4208;
		f->height = 3120;
	} else {
		f->width = 2104;
		f->height = 1560;
	}

	if (f->pixelformat != V4L2_PIX_FMT_SGRBG10P &&
	    f->pixelformat != V4L2_PIX_FMT_SGRBG8)
		f->pixelformat = V4L2_PIX_FMT_SGRBG8;

	if (f->pixelformat == V4L2_PIX_FMT_SGRBG10P)
		f->bytesperline = (f->width * 10) / 8;
	else
		f->bytesperline = f->width;

	f->sizeimage = f->bytesperline * f->height;
	f->field = V4L2_FIELD_NONE;
	f->colorspace = V4L2_COLORSPACE_RAW;
}

static void mt6735_cam_isp_reset(struct mt6735_cam *c)
{
	writel(0, c->cam + CAM_TG_VF_CON);
	/* ISP 3.0 Pass-1 soft reset (CAM_CTL_SW_CTL = 0x408C) */
	writel(BIT(0), c->cam + CAM_CTL_SW_CTL);
	usleep_range(500, 1000);
	writel(BIT(2), c->cam + CAM_CTL_SW_CTL);
	usleep_range(500, 1000);
	writel(0, c->cam + CAM_CTL_SW_CTL);
}

static void mt6735_cam_setup_isp(struct mt6735_cam *c, dma_addr_t dma_addr)
{
	u32 w = c->fmt.width;
	u32 h = c->fmt.height;
	u32 bpl = c->fmt.bytesperline;
	u32 out_fmt = (c->fmt.pixelformat == V4L2_PIX_FMT_SGRBG10P) ? 1 : 0;
	bool two_pix = (w > 2500);

	mt6735_cam_isp_reset(c);

	writel(0, c->cam + CAM_CTL_INT_P1_EN);
	writel(0, c->cam + CAM_TG_VF_CON);
	writel(0x0000000f, c->cam + CAM_CTL_CLK_EN);           /* Enable Pass-1 ISP internal clocks! */
	writel(0, c->cam + CAM_CTL_SEL_GLOBAL);                /* PASS1_DB_EN=0 (direct reg load) */
	writel(0, c->cam + CAM_CTL_SCENARIO);
	writel(BIT(0) | BIT(12), c->cam + CAM_CTL_EN_P1);      /* TG1_EN | PAK_EN */
	writel(BIT(0), c->cam + CAM_CTL_EN_P1_DMA);            /* IMGO_EN */
	/* PIX_ID=1 (GRBG) | OUT_FMT (0=8b, 1=10b MTK-LE packed) | TG1_FMT=1 (RAW10) | TWO_PIX (13MP 30fps) */
	writel(1U | (out_fmt << 12) | (1U << 16) | (two_pix ? BIT(24) : 0),
	       c->cam + CAM_CTL_FMT_SEL_P1);
	writel(BIT(6), c->cam + CAM_CTL_SEL_P1);               /* IMG_SEL=1: direct TG1 -> PAK -> IMGO */
	writel(0, c->cam + CAM_CTL_IMGO_FBC);

	/* IMGO Pass-1 DMA @ 0x15007300 */
	writel((u32)dma_addr, c->cam + CAM_IMGO_BASE_ADDR);
	writel(0, c->cam + CAM_IMGO_OFST_ADDR);
	writel(bpl - 1, c->cam + CAM_IMGO_XSIZE);
	writel(h - 1, c->cam + CAM_IMGO_YSIZE);
	writel(bpl, c->cam + CAM_IMGO_STRIDE);
	writel(0, c->cam + CAM_IMGO_CROP);
	if (!readl(c->cam + CAM_IMGO_CON)) {
		writel(0x80000040, c->cam + CAM_IMGO_CON);
		writel(0x00200020, c->cam + CAM_IMGO_CON2);
	}

	/* TG1 Timing Generator @ 0x15004410 (DBL_DATA_BUS for 2-pixel 13MP capture) */
	writel(BIT(0) | (two_pix ? BIT(1) : 0) | BIT(2), c->cam + CAM_TG_SEN_MODE);
	writel(BIT(12), c->cam + CAM_TG_VF_CON);               /* SPDELAY_MODE */
	writel(w << 16, c->cam + CAM_TG_SEN_GRAB_PXL);
	writel(h << 16, c->cam + CAM_TG_SEN_GRAB_LIN);
	writel(0, c->cam + CAM_TG_PATH_CFG);
}

static void mt6735_cam_setup_csi2(struct mt6735_cam *c)
{
	static const u32 lane_offs[] = { 0x00, 0x04, 0x08, 0x0c, 0x10 };
	u32 lane_mask = BIT(4) | GENMASK(c->mipi_lanes - 1, 0); /* CLK + N data lanes (0x1f for 4-lane) */
	u32 mux, c44, c48;
	int i;

	/* 1. MIPI_RX_ANA_CSI0 analog D-PHY enable (clock + 4 data lanes) */
	reg_mask(c->mipi, 0x4c, ~0xfefbefbeU, 0);
	reg_mask(c->mipi, 0x50, ~0xfefbefbeU, 0);
	for (i = 0; i < ARRAY_SIZE(lane_offs); i++)
		reg_mask(c->mipi, lane_offs[i], 0, BIT(3));
	reg_mask(c->mipi, 0x24, 0, BIT(0));
	udelay(30);
	reg_mask(c->mipi, 0x20, 0, 0x3);
	udelay(5);
	for (i = 0; i < ARRAY_SIZE(lane_offs); i++)
		reg_mask(c->mipi, lane_offs[i], 0, BIT(0));

	/* 2. HSRX calibration */
	writel(0x1f, c->seninf + SENINF1_NCSI2_HSRX_DBG);
	reg_mask(c->seninf, SENINF_MIPIRX_CON38, 0, BIT(0));
	writel(0x1541, c->seninf + SENINF_MIPIRX_CON3C);
	reg_mask(c->seninf, SENINF_MIPIRX_CON38, 0, BIT(2));
	usleep_range(500, 800);
	c44 = readl(c->seninf + SENINF_MIPIRX_CON44);
	c48 = readl(c->seninf + SENINF_MIPIRX_CON48);
	if (!(c44 & 0x10001) || !(c48 & 0x101))
		dev_warn(c->dev, "HSRX cal status: con44=0x%08x con48=0x%08x\n", c44, c48);
	reg_mask(c->seninf, SENINF_MIPIRX_CON38, BIT(0), 0);
	writel(0, c->seninf + SENINF1_NCSI2_HSRX_DBG);

	/* 3. SENINF1 MUX + NCSI2 4-lane receiver (or built-in SENINF Test Model) -> TG1 */
	if (c->test_model) {
		u32 w = c->fmt.width;
		u32 h = c->fmt.height;

		/* Route SENINF1_MUX from Test Model (src=1) and enable TG1 color-bar generator */
		mux = readl(c->seninf + SENINF1_MUX_CTRL);
		mux &= ~((0xfU << 12) | BIT(8) | (0x3U << 28) | (0x3fU << 22) | (0x3fU << 16) | BIT(10) | BIT(9));
		mux |= BIT(31) | (1U << 12) | BIT(28) | (0x3bU << 22) | (0x3fU << 16);
		writel(mux, c->seninf + SENINF1_MUX_CTRL);
		reg_mask(c->seninf, SENINF1_CTRL, (0x7U << 28) | (0xfU << 12), BIT(0) | (1U << 12));
		writel(((h + 16) << 16) | (w + 16), c->seninf + SENINF_TG1_TM_SIZE);
		writel(0x00000004, c->seninf + SENINF_TG1_TM_CLK);
		/* TM_EN=1, TM_PAT=0x0c (color bars), TM_VSYNC=8, TM_DUMMYPXL=16 */
		writel(0x001008c1, c->seninf + SENINF_TG1_TM_CTL);
		reg_mask(c->seninf, SENINF1_MUX_CTRL, 0, 0x3);
		reg_mask(c->seninf, SENINF1_MUX_CTRL, 0x3, 0);
		reg_mask(c->seninf, SENINF_TOP_MUX_CTRL, 0xf, 0);
		return;
	}

	writel(0, c->seninf + SENINF_TG1_TM_CTL);
	mux = readl(c->seninf + SENINF1_MUX_CTRL);
	mux &= ~((0xfU << 12) | BIT(8) | (0x3U << 28) | (0x3fU << 22) | (0x3fU << 16) | BIT(10) | BIT(9));
	mux |= BIT(31) | (8U << 12) | BIT(28) | (0x3bU << 22) | (0x3fU << 16) |
	       (c->fmt.width > 2500 ? BIT(8) : 0);
	writel(mux, c->seninf + SENINF1_MUX_CTRL);

	reg_mask(c->seninf, SENINF1_CTRL, (0x7U << 28) | (0xfU << 12), BIT(0) | (8U << 12));
	writel(0, c->seninf + SENINF1_NCSI2_DPCM);
	writel((readl(c->seninf + SENINF1_CTRL) & 0xffff0fffU) | 0x8000U,
	       c->seninf + SENINF1_CTRL);
	reg_mask(c->seninf, SENINF1_NCSI2_CTL, 0, BIT(7));
	/* HS settle ~85 ns at ~300 MHz ISP clock -> 25 << 8 */
	writel(25U << 8, c->seninf + SENINF1_NCSI2_LNRD_TIM);
	reg_mask(c->seninf, SENINF1_NCSI2_CTL, 0x1fU, BIT(26) | BIT(16) | lane_mask);
	writel(0, c->seninf + SENINF1_NCSI2_INT_EN);
	/* Soft-reset MUX FIFO and route SENINF1 -> TG1 */
	reg_mask(c->seninf, SENINF1_MUX_CTRL, 0, 0x3);
	reg_mask(c->seninf, SENINF1_MUX_CTRL, 0x3, 0);
	reg_mask(c->seninf, SENINF_TOP_MUX_CTRL, 0xf, 0);
}

static void mt6735_cam_teardown_csi2(struct mt6735_cam *c)
{
	static const u32 lane_offs[] = { 0x00, 0x04, 0x08, 0x0c, 0x10 };
	int i;

	reg_mask(c->seninf, SENINF1_NCSI2_CTL, 0x1f, 0);
	reg_mask(c->seninf, SENINF1_CSI2_CTRL, 0x1f, 0);
	reg_mask(c->mipi, 0x24, BIT(0), 0);
	reg_mask(c->mipi, 0x20, BIT(0), 0);
	for (i = 0; i < ARRAY_SIZE(lane_offs); i++)
		reg_mask(c->mipi, lane_offs[i], BIT(0), 0);
	reg_mask(c->mipi, 0x4c, 0, 0x01041041);
	reg_mask(c->mipi, 0x50, 0, 0x01041041);
	for (i = 0; i < ARRAY_SIZE(lane_offs); i++)
		reg_mask(c->mipi, lane_offs[i], BIT(3), 0);
}

static int mt6735_cam_poll_fn(void *data)
{
	struct mt6735_cam *c = data;
	u32 last_cnt = (readl(c->cam + CAM_TG_INTER_ST) >> 16) & 0xff;
	bool first_tick = true;

	while (!kthread_should_stop()) {
		u32 cnt = (readl(c->cam + CAM_TG_INTER_ST) >> 16) & 0xff;

		if (cnt == last_cnt) {
			usleep_range(800, 1500);
			continue;
		}
		last_cnt = cnt;

		if (first_tick) {
			/* First tick marks start of first frame; wait for next tick for complete frame */
			first_tick = false;
			continue;
		}

		spin_lock(&c->buf_lock);
		if (c->active_buf && !list_empty(&c->buf_queue)) {
			struct mt6735_cam_buf *done = c->active_buf;
			struct mt6735_cam_buf *next = list_first_entry(&c->buf_queue,
								       struct mt6735_cam_buf, list);
			list_del(&next->list);
			c->active_buf = next;
			writel((u32)next->dma_addr, c->cam + CAM_IMGO_BASE_ADDR);
			spin_unlock(&c->buf_lock);

			done->vb.vb2_buf.timestamp = ktime_get_ns();
			done->vb.sequence = c->sequence++;
			done->vb.field = V4L2_FIELD_NONE;
			vb2_set_plane_payload(&done->vb.vb2_buf, 0, c->fmt.sizeimage);
			vb2_buffer_done(&done->vb.vb2_buf, VB2_BUF_STATE_DONE);
		} else {
			spin_unlock(&c->buf_lock);
		}
	}
	return 0;
}

/* ---- videobuf2 ops ---- */

static int mt6735_cam_queue_setup(struct vb2_queue *q,
				  unsigned int *nbuffers, unsigned int *nplanes,
				  unsigned int sizes[], struct device *alloc_devs[])
{
	struct mt6735_cam *c = vb2_get_drv_priv(q);

	if (*nbuffers < 2)
		*nbuffers = 2;
	if (*nplanes)
		return sizes[0] < c->fmt.sizeimage ? -EINVAL : 0;
	*nplanes = 1;
	sizes[0] = c->fmt.sizeimage;
	return 0;
}

static int mt6735_cam_buf_prepare(struct vb2_buffer *vb)
{
	struct mt6735_cam *c = vb2_get_drv_priv(vb->vb2_queue);
	struct mt6735_cam_buf *buf = container_of(to_vb2_v4l2_buffer(vb),
						  struct mt6735_cam_buf, vb);

	if (vb2_plane_size(vb, 0) < c->fmt.sizeimage)
		return -EINVAL;
	buf->dma_addr = vb2_dma_contig_plane_dma_addr(vb, 0);
	vb2_set_plane_payload(vb, 0, c->fmt.sizeimage);
	return 0;
}

static void mt6735_cam_buf_queue(struct vb2_buffer *vb)
{
	struct mt6735_cam *c = vb2_get_drv_priv(vb->vb2_queue);
	struct mt6735_cam_buf *buf = container_of(to_vb2_v4l2_buffer(vb),
						  struct mt6735_cam_buf, vb);
	unsigned long flags;

	spin_lock_irqsave(&c->buf_lock, flags);
	list_add_tail(&buf->list, &c->buf_queue);
	spin_unlock_irqrestore(&c->buf_lock, flags);
}

static void mt6735_cam_return_all_bufs(struct mt6735_cam *c, enum vb2_buffer_state state)
{
	struct mt6735_cam_buf *buf, *tmp;
	unsigned long flags;

	spin_lock_irqsave(&c->buf_lock, flags);
	if (c->active_buf) {
		vb2_buffer_done(&c->active_buf->vb.vb2_buf, state);
		c->active_buf = NULL;
	}
	list_for_each_entry_safe(buf, tmp, &c->buf_queue, list) {
		list_del(&buf->list);
		vb2_buffer_done(&buf->vb.vb2_buf, state);
	}
	spin_unlock_irqrestore(&c->buf_lock, flags);
}

static int mt6735_cam_start_streaming(struct vb2_queue *q, unsigned int count)
{
	struct mt6735_cam *c = vb2_get_drv_priv(q);
	struct v4l2_subdev_format sfmt = {
		.which = V4L2_SUBDEV_FORMAT_ACTIVE,
		.format = {
			.width = c->fmt.width,
			.height = c->fmt.height,
			.code = MEDIA_BUS_FMT_SGRBG10_1X10,
		},
	};
	unsigned long flags;
	int ret;

	if (!c->sensor) {
		dev_err(c->dev, "no bound camera sensor subdev!\n");
		ret = -ENODEV;
		goto err_bufs;
	}

	ret = clk_bulk_prepare_enable(c->num_clks, c->clks);
	if (ret)
		goto err_bufs;

	ret = v4l2_subdev_call(c->sensor, core, s_power, 1);
	if (ret && ret != -ENOIOCTLCMD)
		goto err_clk;

	v4l2_subdev_call(c->sensor, pad, set_fmt, NULL, &sfmt);

	spin_lock_irqsave(&c->buf_lock, flags);
	if (list_empty(&c->buf_queue)) {
		spin_unlock_irqrestore(&c->buf_lock, flags);
		ret = -EINVAL;
		goto err_pwr;
	}
	c->active_buf = list_first_entry(&c->buf_queue, struct mt6735_cam_buf, list);
	list_del(&c->active_buf->list);
	spin_unlock_irqrestore(&c->buf_lock, flags);

	c->sequence = 0;
	mt6735_cam_setup_isp(c, c->active_buf->dma_addr);
	mt6735_cam_setup_csi2(c);

	if (!c->test_model) {
		ret = v4l2_subdev_call(c->sensor, video, s_stream, 1);
		if (ret)
			goto err_csi;
	}

	/* Enable Pass-1 Viewfinder DMA */
	reg_mask(c->cam, CAM_TG_VF_CON, 0, BIT(0));
	c->streaming = true;

	c->poll_thread = kthread_run(mt6735_cam_poll_fn, c, "mt6735-cam-poll");
	if (IS_ERR(c->poll_thread)) {
		ret = PTR_ERR(c->poll_thread);
		c->poll_thread = NULL;
		goto err_stream;
	}

	dev_info(c->dev, "streaming started: %ux%u fmt=0x%08x dma=0x%08llx imgo_rb=0x%08x\n",
		 c->fmt.width, c->fmt.height, c->fmt.pixelformat,
		 (u64)c->active_buf->dma_addr, readl(c->cam + CAM_IMGO_BASE_ADDR));
	return 0;

err_stream:
	c->streaming = false;
	reg_mask(c->cam, CAM_TG_VF_CON, BIT(0), 0);
	v4l2_subdev_call(c->sensor, video, s_stream, 0);
err_csi:
	mt6735_cam_teardown_csi2(c);
err_pwr:
	v4l2_subdev_call(c->sensor, core, s_power, 0);
err_clk:
	clk_bulk_disable_unprepare(c->num_clks, c->clks);
err_bufs:
	mt6735_cam_return_all_bufs(c, VB2_BUF_STATE_QUEUED);
	return ret;
}

static void mt6735_cam_stop_streaming(struct vb2_queue *q)
{
	struct mt6735_cam *c = vb2_get_drv_priv(q);

	c->streaming = false;
	if (c->poll_thread) {
		kthread_stop(c->poll_thread);
		c->poll_thread = NULL;
	}

	reg_mask(c->cam, CAM_TG_VF_CON, BIT(0), 0);
	if (c->sensor) {
		v4l2_subdev_call(c->sensor, video, s_stream, 0);
		mt6735_cam_teardown_csi2(c);
		v4l2_subdev_call(c->sensor, core, s_power, 0);
	}
	clk_bulk_disable_unprepare(c->num_clks, c->clks);
	mt6735_cam_return_all_bufs(c, VB2_BUF_STATE_ERROR);
}

static const struct vb2_ops mt6735_cam_vb2_ops = {
	.queue_setup     = mt6735_cam_queue_setup,
	.buf_prepare     = mt6735_cam_buf_prepare,
	.buf_queue       = mt6735_cam_buf_queue,
	.start_streaming = mt6735_cam_start_streaming,
	.stop_streaming  = mt6735_cam_stop_streaming,
};

/* ---- V4L2 ioctl ops ---- */

static int mt6735_cam_querycap(struct file *file, void *priv, struct v4l2_capability *cap)
{
	strscpy(cap->driver, "mt6735-cam", sizeof(cap->driver));
	strscpy(cap->card, "XiaomoCamera MT6737T S5K3L8", sizeof(cap->card));
	strscpy(cap->bus_info, "platform:mt6735-cam", sizeof(cap->bus_info));
	return 0;
}

static int mt6735_cam_enum_fmt(struct file *file, void *priv, struct v4l2_fmtdesc *f)
{
	if (f->index == 0)
		f->pixelformat = V4L2_PIX_FMT_SGRBG8;
	else if (f->index == 1)
		f->pixelformat = V4L2_PIX_FMT_SGRBG10P;
	else
		return -EINVAL;
	return 0;
}

static int mt6735_cam_enum_framesizes(struct file *file, void *priv,
				      struct v4l2_frmsizeenum *fsize)
{
	if (fsize->pixel_format != V4L2_PIX_FMT_SGRBG8 &&
	    fsize->pixel_format != V4L2_PIX_FMT_SGRBG10P)
		return -EINVAL;
	if (fsize->index == 0) {
		fsize->type = V4L2_FRMSIZE_TYPE_DISCRETE;
		fsize->discrete.width = 2104;
		fsize->discrete.height = 1560;
		return 0;
	}
	if (fsize->index == 1) {
		fsize->type = V4L2_FRMSIZE_TYPE_DISCRETE;
		fsize->discrete.width = 4208;
		fsize->discrete.height = 3120;
		return 0;
	}
	return -EINVAL;
}

static int mt6735_cam_g_fmt(struct file *file, void *priv, struct v4l2_format *f)
{
	struct mt6735_cam *c = video_drvdata(file);
	f->fmt.pix = c->fmt;
	return 0;
}

static int mt6735_cam_try_fmt(struct file *file, void *priv, struct v4l2_format *f)
{
	mt6735_cam_fill_fmt(&f->fmt.pix);
	return 0;
}

static int mt6735_cam_s_fmt(struct file *file, void *priv, struct v4l2_format *f)
{
	struct mt6735_cam *c = video_drvdata(file);

	if (vb2_is_busy(&c->queue))
		return -EBUSY;
	mt6735_cam_fill_fmt(&f->fmt.pix);
	c->fmt = f->fmt.pix;
	return 0;
}

static int mt6735_cam_enum_input(struct file *file, void *priv, struct v4l2_input *inp)
{
	if (inp->index != 0)
		return -EINVAL;
	inp->type = V4L2_INPUT_TYPE_CAMERA;
	strscpy(inp->name, "S5K3L8 13MP", sizeof(inp->name));
	return 0;
}

static int mt6735_cam_g_input(struct file *file, void *priv, unsigned int *i)
{
	*i = 0;
	return 0;
}

static int mt6735_cam_s_input(struct file *file, void *priv, unsigned int i)
{
	return i == 0 ? 0 : -EINVAL;
}

static const struct v4l2_ioctl_ops mt6735_cam_ioctl_ops = {
	.vidioc_querycap         = mt6735_cam_querycap,
	.vidioc_enum_fmt_vid_cap = mt6735_cam_enum_fmt,
	.vidioc_enum_framesizes  = mt6735_cam_enum_framesizes,
	.vidioc_g_fmt_vid_cap    = mt6735_cam_g_fmt,
	.vidioc_try_fmt_vid_cap  = mt6735_cam_try_fmt,
	.vidioc_s_fmt_vid_cap    = mt6735_cam_s_fmt,
	.vidioc_enum_input       = mt6735_cam_enum_input,
	.vidioc_g_input          = mt6735_cam_g_input,
	.vidioc_s_input          = mt6735_cam_s_input,
	.vidioc_reqbufs          = vb2_ioctl_reqbufs,
	.vidioc_create_bufs      = vb2_ioctl_create_bufs,
	.vidioc_querybuf         = vb2_ioctl_querybuf,
	.vidioc_qbuf             = vb2_ioctl_qbuf,
	.vidioc_dqbuf            = vb2_ioctl_dqbuf,
	.vidioc_expbuf           = vb2_ioctl_expbuf,
	.vidioc_streamon         = vb2_ioctl_streamon,
	.vidioc_streamoff        = vb2_ioctl_streamoff,
};

static const struct v4l2_file_operations mt6735_cam_fops = {
	.owner          = THIS_MODULE,
	.open           = v4l2_fh_open,
	.release        = vb2_fop_release,
	.read           = vb2_fop_read,
	.poll           = vb2_fop_poll,
	.mmap           = vb2_fop_mmap,
	.unlocked_ioctl = video_ioctl2,
};

/* ---- Debug sysfs ---- */

static ssize_t cam_debug_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mt6735_cam *c = dev_get_drvdata(dev);

	if (!c->streaming)
		return sysfs_emit(buf, "streaming=0 sensor=%s seq=%u\n",
				  c->sensor ? c->sensor->name : "none", c->sequence);
	return sysfs_emit(buf,
			  "streaming=1 sensor=%s seq=%u en_p1=0x%08x dma=0x%08x fmt=0x%08x "
			  "tg_inter_st=0x%08x vf_con=0x%08x int_st=0x%08x "
			  "ncsi2_ctl=0x%08x ncsi2_sta=0x%08x mux_sta=0x%08x "
			  "imgo_base=0x%08x imgo_err=0x%08x\n",
			  c->sensor ? c->sensor->name : "none",
			  c->sequence,
			  readl(c->cam + CAM_CTL_EN_P1),
			  readl(c->cam + CAM_CTL_EN_P1_DMA),
			  readl(c->cam + CAM_CTL_FMT_SEL_P1),
			  readl(c->cam + CAM_TG_INTER_ST),
			  readl(c->cam + CAM_TG_VF_CON),
			  readl(c->cam + CAM_CTL_INT_P1_STATUS),
			  readl(c->seninf + SENINF1_NCSI2_CTL),
			  readl(c->seninf + SENINF1_NCSI2_INT_STA),
			  readl(c->seninf + SENINF1_MUX_INTSTA),
			  readl(c->cam + CAM_IMGO_BASE_ADDR),
			  readl(c->cam + CAM_IMGO_ERR_STAT));
}
static DEVICE_ATTR_RO(cam_debug);

static ssize_t test_model_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct mt6735_cam *c = dev_get_drvdata(dev);
	return sysfs_emit(buf, "%d\n", c->test_model ? 1 : 0);
}

static ssize_t test_model_store(struct device *dev, struct device_attribute *attr,
				const char *buf, size_t count)
{
	struct mt6735_cam *c = dev_get_drvdata(dev);
	bool on;

	if (kstrtobool(buf, &on))
		return -EINVAL;
	c->test_model = on;
	return count;
}
static DEVICE_ATTR_RW(test_model);

static struct attribute *mt6735_cam_attrs[] = {
	&dev_attr_cam_debug.attr,
	&dev_attr_test_model.attr,
	NULL,
};
ATTRIBUTE_GROUPS(mt6735_cam);

/* ---- v4l2_async notifier (binds S5K3L8 subdev) ---- */

static int mt6735_cam_notify_bound(struct v4l2_async_notifier *notifier,
				   struct v4l2_subdev *subdev,
				   struct v4l2_async_connection *asd)
{
	struct mt6735_cam *c = container_of(notifier, struct mt6735_cam, notifier);

	c->sensor = subdev;
	c->v4l2_dev.ctrl_handler = subdev->ctrl_handler;
	c->vdev.ctrl_handler = subdev->ctrl_handler;
	dev_info(c->dev, "bound camera sensor subdev: %s\n", subdev->name);
	return 0;
}

static int mt6735_cam_notify_complete(struct v4l2_async_notifier *notifier)
{
	struct mt6735_cam *c = container_of(notifier, struct mt6735_cam, notifier);
	int ret;

	ret = video_register_device(&c->vdev, VFL_TYPE_VIDEO, -1);
	if (ret) {
		dev_err(c->dev, "video_register_device failed: %d\n", ret);
		return ret;
	}
	dev_info(c->dev, "registered V4L2 capture device /dev/%s (4-lane MIPI CSI-2)\n",
		 video_device_node_name(&c->vdev));
	return 0;
}

static const struct v4l2_async_notifier_operations mt6735_cam_notify_ops = {
	.bound    = mt6735_cam_notify_bound,
	.complete = mt6735_cam_notify_complete,
};

static int mt6735_cam_probe(struct platform_device *pdev)
{
	struct mt6735_cam *c;
	struct fwnode_handle *ep, *remote;
	struct v4l2_async_connection *asc;
	int ret;

	c = devm_kzalloc(&pdev->dev, sizeof(*c), GFP_KERNEL);
	if (!c)
		return -ENOMEM;

	c->dev = &pdev->dev;
	c->mipi_lanes = 4;
	mutex_init(&c->lock);
	spin_lock_init(&c->buf_lock);
	INIT_LIST_HEAD(&c->buf_queue);
	platform_set_drvdata(pdev, c);

	dma_set_mask_and_coherent(&pdev->dev, DMA_BIT_MASK(32));

	c->cam = devm_platform_ioremap_resource(pdev, 0);
	if (IS_ERR(c->cam))
		return PTR_ERR(c->cam);
	c->seninf = devm_platform_ioremap_resource(pdev, 1);
	if (IS_ERR(c->seninf))
		return PTR_ERR(c->seninf);
	c->mipi = devm_platform_ioremap_resource(pdev, 2);
	if (IS_ERR(c->mipi))
		return PTR_ERR(c->mipi);
	/* MT6735/MT6737T MIPI_RX_ANA_CSI0 starts at 0x10215800 (offset +0x800 in 0x10215000..0x10217fff) */
	c->mipi += 0x800;

	c->num_clks = devm_clk_bulk_get_all(&pdev->dev, &c->clks);
	if (c->num_clks < 0)
		return dev_err_probe(&pdev->dev, c->num_clks, "failed to get camera clocks\n");

	c->fmt.width = 2104;
	c->fmt.height = 1560;
	c->fmt.pixelformat = V4L2_PIX_FMT_SGRBG8;
	mt6735_cam_fill_fmt(&c->fmt);

	ret = v4l2_device_register(&pdev->dev, &c->v4l2_dev);
	if (ret)
		return ret;

	c->queue.type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
	c->queue.io_modes = VB2_MMAP | VB2_DMABUF | VB2_READ;
	c->queue.drv_priv = c;
	c->queue.buf_struct_size = sizeof(struct mt6735_cam_buf);
	c->queue.ops = &mt6735_cam_vb2_ops;
	c->queue.mem_ops = &vb2_dma_contig_memops;
	c->queue.timestamp_flags = V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC;
	c->queue.lock = &c->lock;
	c->queue.dev = &pdev->dev;
	c->queue.min_queued_buffers = 2;
	ret = vb2_queue_init(&c->queue);
	if (ret)
		goto err_v4l2;

	strscpy(c->vdev.name, "mt6735-cam", sizeof(c->vdev.name));
	c->vdev.v4l2_dev = &c->v4l2_dev;
	c->vdev.fops = &mt6735_cam_fops;
	c->vdev.ioctl_ops = &mt6735_cam_ioctl_ops;
	c->vdev.release = video_device_release_empty;
	c->vdev.lock = &c->lock;
	c->vdev.queue = &c->queue;
	c->vdev.device_caps = V4L2_CAP_VIDEO_CAPTURE | V4L2_CAP_STREAMING | V4L2_CAP_READWRITE;
	video_set_drvdata(&c->vdev, c);

	v4l2_async_nf_init(&c->notifier, &c->v4l2_dev);
	ep = fwnode_graph_get_next_endpoint(dev_fwnode(&pdev->dev), NULL);
	if (!ep) {
		dev_err(&pdev->dev, "missing camera endpoint in DT\n");
		ret = -EINVAL;
		goto err_nf;
	}
	remote = fwnode_graph_get_remote_port_parent(ep);
	fwnode_handle_put(ep);
	if (!remote) {
		dev_err(&pdev->dev, "missing remote sensor node in DT\n");
		ret = -EINVAL;
		goto err_nf;
	}

	asc = v4l2_async_nf_add_fwnode(&c->notifier, remote, struct v4l2_async_connection);
	fwnode_handle_put(remote);
	if (IS_ERR(asc)) {
		ret = PTR_ERR(asc);
		goto err_nf;
	}

	c->notifier.ops = &mt6735_cam_notify_ops;
	ret = v4l2_async_nf_register(&c->notifier);
	if (ret)
		goto err_nf;

	/* Hold ISP power domain awake (MT6735 SCPSYS ISP power-cycling stalls) */
	pm_runtime_enable(&pdev->dev);
	pm_runtime_get_sync(&pdev->dev);
	return 0;

err_nf:
	v4l2_async_nf_cleanup(&c->notifier);
err_v4l2:
	v4l2_device_unregister(&c->v4l2_dev);
	return ret;
}

static void mt6735_cam_remove(struct platform_device *pdev)
{
	struct mt6735_cam *c = platform_get_drvdata(pdev);

	pm_runtime_disable(&pdev->dev);
	video_unregister_device(&c->vdev);
	v4l2_async_nf_unregister(&c->notifier);
	v4l2_async_nf_cleanup(&c->notifier);
	v4l2_device_unregister(&c->v4l2_dev);
}

static const struct of_device_id mt6735_cam_of_match[] = {
	{ .compatible = "mediatek,mt6735-cam" },
	{ }
};
MODULE_DEVICE_TABLE(of, mt6735_cam_of_match);

static struct platform_driver mt6735_cam_driver = {
	.probe = mt6735_cam_probe,
	.remove = mt6735_cam_remove,
	.driver = {
		.name = "mt6735-cam",
		.of_match_table = mt6735_cam_of_match,
		.dev_groups = mt6735_cam_groups,
	},
};
module_platform_driver(mt6735_cam_driver);

MODULE_DESCRIPTION("MediaTek MT6735/MT6737T ISP 3.0 Pass-1 + SENINF V4L2 Capture Driver");
MODULE_LICENSE("GPL");
