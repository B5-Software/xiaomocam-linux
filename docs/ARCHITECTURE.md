# 架构与硬件逆向说明 (Architecture & Hardware Notes)

## 1. 硬件平台概览

| 组件 | 型号 / 规格 | Linux 接口 / 节点 |
| :--- | :--- | :--- |
| SoC | MediaTek MT6737T (4× Cortex-A53 @ 1.3 GHz) | `/proc/hps/enabled`, `/sys/devices/system/cpu/cpu*/online`, `cpufreq` |
| 主摄传感器 | Samsung S5K3L8 (13MP, f/2.2, 逆时针 90° 安装) | MTK Camera HAL1 + ION + `/dev/kmsg` `AESenThd` |
| 主闪光灯 / 5V 升压 | Awinic AW3648 双路 LED 驱动 | `/sys/bus/i2c/.../aw3648/{hwen,reg}` |
| 镜头环形灯 | Awinic AW9120 12 颗 LED 呼吸/跑马灯 | `/sys/devices/soc/11008000.i2c/i2c-1/1-0058/leds/aw9120` |
| Wi-Fi / 并发热点 | MTK Combo `wmtWifi` (`wlan0` + `p2p0`) | `/dev/wmtWifi`, `wpa_supplicant`, `hostapd`, `dnsmasq` |
| 外置存储 | MicroSD 卡槽 | `/dev/block/mmcblk1p1` → `/mnt/extsd` (FAT32 / exFAT / ext4) |

---

## 2. AW3648 与 AW9120 硬件共享 5V 升压的防冲突设计

小默相机的镜头 12 颗环形灯（AW9120）与主闪光灯（AW3648）共用 AW3648 内部 5V 升压电路：

- **待机 5V 升压模式**：AW3648 写入 `reg 05 = 0x00`, `reg 06 = 0x00`, `reg 01 = 0x13`（仅开启 5V Boost 供电给 AW9120，主闪光灯电流为 0 mA）。
- **主手电筒常亮模式**：写入 `/run/xiaomo-torch.on` 标志，`xiaomo-ledd.py` 立即让出 AW3648 寄存器控制权；`xiaomo_cfg.py` 将亮度 `10–100%` 映射为 `0x04–0x3F` 写入 `reg 05`/`reg 06` 并置 `reg 01 = 0x0B`。
- **录像防频闪**：录像期间 `xiaomo-ledd.py` 将 12 颗环形灯切换为柔和常亮（`[0.28]*12`），彻底避免跑马灯闪烁干扰自动测光与画面亮度。

---

## 3. 纯 C 原生相机守护进程 (`native/xiaomo-camd.c`)

完全绕过 Android Java / CameraService / Zygote，通过 `dlopen()` 直接加载精简 `/system/lib` 下的 MTK Camera HAL1 与 MediaCodec：

1. **方向修正**：S5K3L8 传感器物理逆时针偏转 90°，统一应用 `eff_rotation() = (90 + user_rotation) % 360`：
   - 13MP JPEG 拍照：直接输出正向 `3120×4160`；
   - H.264 1080p MP4：写入标准 `tkhd` 旋转矩阵 `TAG:rotate=90`；
   - RAW10 `.dng`：写入 EXIF `Orientation = 6`；
   - 实时预览帧：在内存 YUV 采样阶段直接完成旋转 + 降采样。
2. **闪光灯预闪测光**：MTK HAL1 在 `zsd-mode=on` 时会跳过闪光灯预闪 AE/AWB。当 `flash=on|auto` 时自动关闭 ZSD，调用 `auto_focus()` 等待 `CAMERA_MSG_FOCUS (0x04)` 完成预闪测光，再触发 `take_picture()` 与 `cancel_auto_focus()`。
3. **零磁盘 IO 实时预览**：内置 `-O3` AAN 快速 8×8 FDCT 纯 C 4:2:0 JPEG 编码器，通过 `/run/xiaomo-camd.sock` 二进制指令 `get_jpg w=<W> q=<Q>` 直接回传内存字节流，单帧耗时 ~1–2 ms。

---

## 4. S5K3L8 硬件测光表标定模型

MTK 内核 `AESenThd` 在每次曝光参数变化时都会通过内核环形缓冲区 (`/dev/kmsg`) 输出传感器实时寄存器值：

```text
S5K3L8_camera_sensor[set_shutter] Exit! shutter =5110, framelength =5118
S5K3L8_camera_sensor[set_gain] gain = 1024 , reg_gain = 0x200
```

对照实拍无闪光 13MP 照片 EXIF（`ExposureTime = 120005/1000000 s`, `FNumber = 2.2`, `ISO = 1144`, 真值 `EV100 = 1.82`）标定得到常数（实测误差 ≤ 0.01 EV）：

- 行周期：$t = \text{shutter} \times 19.567 \times 10^{-6}\text{ s}$
- 等效感光度：$\text{ISO}_{\text{live}} = \text{gain} \times 1.125$（`BASEGAIN = 64` 对应 `ISO 72`）
- 镜头光圈：$N = 2.2$（$N^2 = 4.84$）
- 基准照度：
  $$\text{EV}_{100,\text{base}} = \log_2\left(\frac{4.84}{t}\right) - \log_2\left(\frac{\text{ISO}_{\text{live}}}{100}\right)$$
- 三区测光修正（平均 / 中央重点 / 10% 点测，目标中灰 $Y = 118$）：
  $$\text{EV}_{100,\text{zone}} = \text{EV}_{100,\text{base}} + \log_2\left(\frac{\max(2,\,Y_{\text{zone}})}{118}\right),\quad \text{Lux} = 2.5 \times 2^{\text{EV}_{100,\text{zone}}}$$

---

## 5. CPU 4 核心调度 (`system.cpu_mode`)

MT6737T 默认启用 MTK HPS（Hotplug Service，`/proc/hps/enabled = 1`），空闲时自动关闭 `cpu2`/`cpu3`。`xiaomo_cfg.py` 提供 4 种即时生效模式：

- `auto`：开启 HPS，智能 1–4 核动态热插拔省电；
- `dual`：锁定 2 核在线；
- `quad`：关闭 HPS，强行拉起 `cpu0..cpu3` 四核常驻在线；
- `perf`：四核常驻 + `performance` 调频策略锁定 1.3 GHz 满血频率。

---

## 6. 自愈恢复机制 (`rootfs/mox_debian_init.sh`)

- 开机挂载 `/system`（只读）与 `/data` 后，检测 `/data/debian/usr/bin/bash`、`/usr/bin/python3` 及 `chroot /data/debian /usr/bin/bash -c "exit 0"`；
- 若用户按下物理 `RESET` 清空了 `userdata` 或文件系统受损，立即调用 `boot.img` 内置的静态 ARM `/sbin/busybox xzcat /system/etc/xiaomo/debian.tar.xz | tar -xf -`，约 48 秒自动完整重建 Debian 11。
