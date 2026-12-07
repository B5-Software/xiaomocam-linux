# 刷机与恢复指南 (Flashing & Recovery Guide)

## 1. 成品刷机包文件清单

完整刷机包（如 `release_firmware/`）包含以下文件：

| 文件 | 大小 | 说明 |
| :--- | :---: | :--- |
| `boot.img` | 16 MiB | 超低内存 Debian 引导内核 + Ramdisk（内置 `xiaomo-camd`、`busybox`、`mox_repart`） |
| `system.img` | 384 MiB | 精简 MTK HAL/编解码器 + `/system/etc/xiaomo/debian.tar.xz` 自愈备份 |
| `pgpt.bin` | 17 KiB | 重排后的主 GPT 分区表（LBA `0..33`） |
| `gpt_backup.bin` | 16.5 KiB | 重排后的备份 GPT 分区表（LBA `15269855..15269887`） |
| `preloader.bin` | 256 KiB | 原厂 EMI DRAM 校准引导（用于 mtkclient 握手） |
| `MT6737T_xiaomocam_debian_scatter.txt` | 10 KiB | SP Flash Tool 专用分区表描述文件 |
| `flash_mtkclient.bat` | 3 KiB | Windows BROM 一键备份、解锁与刷机脚本 |
| `flash_adb_upgrade.ps1` | 1 KiB | 已解锁设备的 ADB 快速升级脚本 |
| `SHA256SUMS.txt` | — | 所有镜像文件的 SHA-256 校验值 |

---

## 2. 方式一：Windows 一键 BROM 刷机（推荐，适用于原厂未解锁设备）

1. 安装 [UsbDk](https://github.com/daynix/UsbDk/releases) 驱动与 `mtkclient`（Python 3）。
2. 将相机**彻底关机**（长按按键直至所有指示灯熄灭）。
3. 双击运行刷机包内的 `flash_mtkclient.bat`，按回车让 `mtkclient` 进入等待状态。
4. 用数据线将关机状态的相机插入电脑 USB 口（自动进入 MTK BROM 模式），脚本会在一次连接中自动完成：
   - 备份本机唯一校准分区至 `backup_unique/`（请妥善保存！）；
   - 解锁 Bootloader（`da seccfg unlock`）；
   - 刷写 `boot.img` 与 384 MiB 自愈 `system.img`；
   - 写入重排后的主/备 GPT（`userdata` 扩容至 6.74 GiB）；
   - 清理 `metadata`/`cache`/`userdata` 分区头并自动重启。
5. **首次开机等待约 60–90 秒**，系统将自动格式化 `userdata` 并从 `/system/etc/xiaomo/debian.tar.xz` 解压配置完整 Debian 11。

---

## 3. 方式二：SP Flash Tool 线刷

1. 打开 SP Flash Tool，选择 `MT6737T_xiaomocam_debian_scatter.txt`。
2. 确认仅勾选 `pgpt`、`boot`、`system`（若需清空数据可同时勾选格式化 `cache`/`userdata`，**切勿选择 Format All + Download，以免抹除 `nvram`/`proinfo`**）。
3. 点击 Download 后插入关机状态的相机。

---

## 4. 方式三：已刷入系统的 ADB 增量升级

如果设备已经解锁并完成 384 MiB 分区重排，开机状态下插上 USB 直接运行：

```powershell
.\flash_adb_upgrade.ps1 -FirmwareDir .
```

---

## 5. 开机后连接与默认凭据

- **离线热点直连**：连接 Wi-Fi **`Xiaomo-AP`**，浏览器打开 `http://192.168.50.1:8080/`（可在「设置」页配网连接家庭 Wi-Fi）。
- **USB 摄像头模式**：在 WebUI「桌面」页切至 USB 摄像头模式，访问 `http://192.168.42.129:8081/video`（或通过 `adb forward tcp:8081 tcp:8081` 访问 `http://127.0.0.1:8081/video`）。
- **SSH / VNC 默认账号密码**：`root` / `xiaomo`（VNC 端口 `:5901`）。
- **USB 调试终端**：`adb shell debian`。
- **硬件 RESET 自愈**：如系统被误操作损坏，清空 `userdata` 后重开机，约 48 秒自动从 `/system/etc/xiaomo/debian.tar.xz` 完整自愈。
