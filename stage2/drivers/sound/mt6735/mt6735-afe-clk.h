/* SPDX-License-Identifier: GPL-2.0 */
/*
 * mt6735-afe-clk.h  --  Mediatek 6797 afe clock ctrl definition
 *
 * Copyright (c) 2018 MediaTek Inc.
 * Author: KaiChieh Chuang <kaichieh.chuang@mediatek.com>
 */

#ifndef _MT6735_AFE_CLK_H_
#define _MT6735_AFE_CLK_H_

struct mtk_base_afe;

int mt6735_init_clock(struct mtk_base_afe *afe);
int mt6735_afe_enable_clock(struct mtk_base_afe *afe);
int mt6735_afe_disable_clock(struct mtk_base_afe *afe);
#endif
