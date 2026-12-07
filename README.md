# XiaomoCamera Linux (MT6737T · Pure-Linux Camera Engine + Self-Healing Debian 11)

将小默相机（MediaTek MT6737T / Samsung S5K3L8 13MP / AW3648 双灯闪光 / AW9120 12 颗环形跑马灯）彻底改造为**超低内存纯 Linux 开源相机系统**：

- **零 Android Java / Zygote 开销**：开机禁用 Android Framework，原生 Debian 11 (`bullseye armhf`) + 纯 C 相机引擎 `/sbin/xiaomo-camd` 仅占用极低内存，并支持 512 MiB ZRAM。
- **重置不丢系统（自愈分区架构）**：将 1.5 GiB 冗余 `system` 精简为 **384 MiB**（含精简 MTK HAL/编解码器 + 极限 XZ `-9e` 压缩的 146 MiB Debian 自愈备份 `/system/etc/xiaomo/debian.tar.xz`），`userdata` 扩容至 **6.74 GiB**（可用 ~6.0 GiB）；即便按物理 `RESET` 清盘，开机自动 ~48 秒解压恢复完整 Debian。
- **纯 C 原生相机守护进程 (`native/xiaomo-camd.c`)**：
  - 直连 MTK Camera HAL1 + ION 零拷贝 + 硬件 `OMX.MTK.VIDEO.ENCODER.AVC` H.264（最高 1080p 30 Mbps）+ 硬件双声道 AAC 录音 + 13MP 10-bit RAW (`.dng`) + Flat/类Log 风格；
  - 全局修复传感器 90° 安装偏转（JPEG / MP4 `rotate=90` / RAW DNG `Orientation=6` / 实时预览全部正向）；
  - 修复闪光灯拍照测光（`flash=on|auto` 时自动关闭 ZSD 并触发预闪 3A 对焦测光，等待 `CAMERA_MSG_FOCUS` 后再触发快门）；
  - 内置 `-O3` AAN 快速 8×8 FDCT 纯 C 4:2:0 JPEG 编码器 + Unix Socket 二进制零磁盘 IO 推流；
  - 实时三区测光（平均 `Matrix` / 中央重点 `Center` / 10% 中心点测 `Spot`）+ 16 段亮度直方图。
- **离线工作室级 WebApp (`:8080`) + USB 摄像头服务 (`:8081`)**：
  - 全套离线内置 Font Awesome 6.7.2，支持 **自动/浅色/深色主题** 与 **自定义强调色**；
  - **无码率上限按分辨率最大帧率实时预览**（`160p / 240p / 352p / 480p`）+ 独立预览流开关；
  - **专业外接相机硬件测光表**：后台直读 `/dev/kmsg` 获取 S5K3L8 实时硬件快门行与增益（实测标定精度 ±0.01 EV），输出真实 **`EV100` / `Lux`**，支持平均/中央/点测（带取景器十字框）、**HOLD 锁定**、**Av 光圈优先 / Tv 快门优先**、目标 ISO (`25–6400`)、ND 滤镜 (`0–ND1000`)、±2.0 EV 校准与互易律对照表；
  - **真 Linux PTY 终端**：原生 RFC 6455 WebSocket (`/ws/pty`) 驱动交互式 bash，内置 `Ctrl`/`Alt`/方向键/`^C`/`^D`/`^Z`/`^X` 组合键栏；
  - **可操作实时远程桌面**：基于无缓冲 `x11grab` MJPEG 流 + `xdotool`（左键/右键/双击/滚轮/键盘输入），支持 JWM 轻量桌面与 VNC (`:5901`)；
  - **完整存储与硬件控制**：有外置 MicroSD 卡自动录卡（支持 FAT32/exFAT/ext4）、无卡自动回退本机；支持 HTTP Range 206 视频流式播放、文件上传下载；4 核 CPU 调度模式切换（智能 1–4 核 / 双核 / 四核常驻 / 四核满血 1.3 GHz）；并发热点 (`Xiaomo-AP` `192.168.50.1`) + NAT 共享上网；USB MTP / USB 摄像头 (`:8081`) / RNDIS / ADB 切换。

---

## 物理单键手势（`xiaomo-keysd.py`）

| 按键操作 | 功能 |
| :--- | :--- |
| 单击 (`1×`) | 拍照（录像中则为停止录像） |
| 双击 (`2×`) | 开始 / 停止硬件 H.264 录像（录像时环形灯柔和常亮不频闪） |
| 三击 (`3×`) | 切换并发热点 (`Xiaomo-AP`) |
| 五击 (`5×`) | 开关 AW3648 主闪光灯 / 手电筒常亮 |
| 长按 `2s` | 休眠 / 唤醒原生相机引擎 |
| 长按 `5.5s` | 安全同步并关机 |

---

## 仓库目录结构（无 Git LFS）

本仓库仅包含源码、脚本与 MIT/SIL-OFL 离线图标资源（总大小 < 1 MB，**无需 Git LFS**）。大体积固件镜像（`boot.img`、`system.img`）与厂家专有二进制请通过 Release 或按下方步骤由你自己的原厂备份构建：

```text
xiaomocam-linux/
├── native/                     # 纯 C ARMv7 原生守护进程 (xiaomo-camd.c, mox_repart.c, Makefile)
├── rootfs/                     # Boot ramdisk 初始化脚本与自愈恢复逻辑 (init.mox_debian.rc, mox_debian_init.sh)
├── debian-overlay/             # Debian 11 用户态软件 (/usr/local/lib, sbin, bin, 离线 FA 6.7.2)
│   └── usr/local/
│       ├── lib/xiaomo_cfg.py   # 统一硬件/网络/CPU/灯光/存储控制库
│       ├── sbin/xiaomo-web.py  # WebApp (:8080) + USB Webcam (:8081) + PTY WS + 专业测光表
│       ├── sbin/xiaomo-ledd.py # AW9120 12颗环形跑马灯守护进程
│       ├── sbin/xiaomo-keysd.py# 物理单键多击/长按手势守护进程
│       ├── sbin/xiaomo-mtpd.py # 纯 Python USB FunctionFS MTP 服务
│       └── bin/                # xiaomo-setup / xiaomo-settings / xiaomo-store / xiaomo-apps / xiaomo-led
├── tools/                      # 固件打包、分区重排、纯 Python ext4 注入与刷机脚本
└── docs/                       # 硬件逆向架构文档与刷机教程
```

---

## 分区表改造对比（8 GB eMMC）

| 分区 | 原厂大小 | 改造后大小 | 说明 |
| :--- | :---: | :---: | :--- |
| `p01..p18` (`proinfo..nvdata`) | 不变 | **100% 保留原厂** | 完整保留校准、基带、Wi-Fi MAC 与唯一标识 |
| `p19 metadata` | 37 MiB | **1 MiB** | 释放冗余空间 |
| `p20 system` | 1536 MiB | **384 MiB** | 205 MiB MTK HAL/编解码 + 146 MiB 自愈 Debian XZ 备份 |
| `p21 cache` | 400 MiB | **16 MiB** | 释放冗余空间 |
| `p22 userdata` | 5.20 GiB | **6.74 GiB (+1.54 GiB)** | 存放解压后的 Debian 11 及照片/录像，可用约 6.0 GiB |

---

## 快速构建与刷机

1. **直接使用成品刷机包**：参阅 [docs/FLASH_GUIDE.md](docs/FLASH_GUIDE.md)，在 BROM 模式下运行 `flash_mtkclient.bat`（一键自动备份唯一分区 → 解锁 → 刷写重分区 GPT + `boot.img` + `system.img` → 重启自愈装机）。
2. **从源码自行构建**：
   ```bash
   # 1. 下载 Debian 11 armhf 软件包到 build/deb_cache/
   python3 tools/fetch_debian.py

   # 2. 打包极限 XZ 压缩的自愈 Debian 归档 build/debian-armhf.tar.xz
   python3 tools/build_debian_tar.py

   # 3. 编译 native/xiaomo-camd 与 native/mox_repart (在设备 Debian 或 NDK 下执行)
   make -C native

   # 4. 将你自己的原厂备份 boot.img / preloader.bin / gpt 放入 stock_readback/ 后组装镜像
   python3 tools/gen_repart_gpt.py
   python3 tools/update_system_tarxz.py release_firmware/system.img build/debian-armhf.tar.xz
   python3 tools/build_debian_firmware.py
   ```

详细硬件架构、S5K3L8 测光标定数学模型与 I2C 寄存器说明请参阅 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 开源协议

- 本项目原创代码采用 **MIT License**（见 [LICENSE](LICENSE)）。
- 离线图标资源来自 Font Awesome Free 6.7.2（CC BY 4.0 / SIL OFL 1.1 / MIT）。
- 本仓库**不包含**任何联发科或设备厂商的专有闭源固件镜像（`preloader.bin`、`boot.img`、`system.img` 等）；使用构建脚本时请使用你自有设备备份的原厂镜像。
