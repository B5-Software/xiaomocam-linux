#!/usr/bin/env python3
"""
/usr/local/lib/xiaomo_cfg.py
Unified System Settings core for XiaomoCamera (MT6737T) Debian 11.
Shared by:
  - /usr/local/bin/xiaomo-setup    (Interactive CLI & ADB one-liner tool)
  - /usr/local/bin/xiaomo-settings (JWM Desktop Tkinter GUI Settings App)
  - /usr/local/sbin/xiaomo-web.py  (Web Portal Settings & Provisioning)
  - /usr/local/sbin/debian-start.sh (Boot-time service orchestrator)
"""
import os
import sys
import json
import copy
import time
import glob
import shlex
import socket
import secrets
import subprocess
import urllib.request

SETTINGS_PATH = "/sdcard/xiaomo_settings.json"
WIFI_CONF = "/sdcard/wifi.conf"
AP_CONF = "/sdcard/ap.conf"
WPA_CONF = "/etc/wpa_supplicant/xiaomo.conf"
LEASES_FILE = "/var/lib/misc/xiaomo-ap.leases"
LED_BASE = "/sys/devices/soc/11008000.i2c/i2c-1/1-0058/leds/aw9120"
FLASH_BASE = "/sys/devices/soc/11009000.i2c/i2c-2/2-0063"
TORCH_FLAG = "/run/xiaomo-torch.on"
CAMD_SOCK = "/run/xiaomo-camd.sock"
PREVIEW_BMP = "/run/xiaomo-preview.bmp"
PREVIEW_PPM = "/run/xiaomo-preview.ppm"
PREVIEW_JPG = "/run/xiaomo-preview.jpg"
MEOW_BIN = "/usr/local/bin/meowmicroagent"
MEOW_TOKEN_FILE = "/sdcard/meow_token.txt"
MEOW_CONFIG_FILE = "/sdcard/meowmicroagent_settings.json"

APT_MIRRORS = {
    "tuna": ("清华源 (TUNA)", "http://mirrors.tuna.tsinghua.edu.cn/debian/"),
    "aliyun": ("阿里云 (Aliyun)", "http://mirrors.aliyun.com/debian/"),
    "ustc": ("中科大 (USTC)", "http://mirrors.ustc.edu.cn/debian/"),
    "tencent": ("腾讯云 (Tencent)", "http://mirrors.cloud.tencent.com/debian/"),
    "huawei": ("华为云 (Huawei)", "http://repo.huaweicloud.com/debian/"),
    "official": ("Debian 官方", "http://deb.debian.org/debian/"),
}

VNC_GEOMETRIES = ["800x480", "1024x600", "1280x720", "1366x768", "1920x1080"]
TIMEZONES = ["Asia/Shanghai", "UTC", "Asia/Tokyo", "Asia/Hong_Kong", "America/New_York", "Europe/London"]
USB_MODES = ["mtp", "adb", "rndis", "webcam"]
CPU_MODES = ["auto", "dual", "quad", "perf"]
AP_CHANNELS = ["auto", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11"]
LED_MODES = ["auto", "comet", "dual", "radar", "wave", "breathe", "battery", "record", "camera", "solid", "off"]
SCRCPY_FPS_CHOICES = [10, 15, 18, 24, 30]
SCRCPY_BITRATE_CHOICES = [1000000, 2000000, 4000000]
CAM_VIDEO_BITRATES = [8000000, 12000000, 16000000, 20000000, 25000000, 30000000]
CAM_VIDEO_RES = ["1920x1080", "1280x720"]
CAM_PHOTO_RES = ["4160x3120", "4608x2592", "3264x2448"]
CAM_ISOS = ["auto", "100", "200", "400", "800", "1600"]
CAM_EVS = [-3, -2, -1, 0, 1, 2, 3]
CAM_WBS = ["auto", "daylight", "cloudy-daylight", "incandescent", "fluorescent"]
CAM_FLASHES = ["off", "auto", "on", "torch"]
CAM_STORAGES = ["auto", "extsd", "internal"]
CAM_ROTATIONS = [0, 90, 180, 270]
EXTSD_MOUNT = "/mnt/extsd"
KEYS_LONG_ACTIONS = ["torch", "camera"]
RECORDING_FLAG = "/run/xiaomo-recording"

DEFAULT_SETTINGS = {
    "wifi": {
        "enabled": True,
        "ssid": "",
        "psk": "",
    },
    "ap": {
        "enabled": True,
        "nat_enabled": True,
        "ssid": "Xiaomo-AP",
        "psk": "xiaomo1234",
        "channel": "auto",
    },
    "vnc": {
        "enabled": True,
        "geometry": "1024x600",
        "depth": 16,
    },
    "scrcpy": {
        "enabled": True,
        "fps": 18,
        "bitrate": 2000000,
    },
    "mtp": {
        "enabled": True,
    },
    "keys": {
        "enabled": True,
        "vibrate": True,
        "auto_sleep_sec": 180,
        "long_press": "torch",
    },
    "web": {
        "enabled": True,
        "port": 8080,
    },
    "ssh": {
        "enabled": True,
    },
    "meow": {
        "enabled": True,
        "bind": "0.0.0.0:8787",
        "workdir": "/root",
        "token": "",
        "api_key": "",
    },
    "usb": {
        "mode": "mtp",
    },
    "led": {
        "enabled": True,
        "mode": "auto",
        "brightness": 140,
        "idle_off": False,
    },
    "camera": {
        "raw_dng": False,
        "video_flat": False,
        "video_bitrate": 20000000,
        "video_res": "1920x1080",
        "video_audio": True,
        "photo_res": "4160x3120",
        "iso": "auto",
        "ev": 0,
        "wb": "auto",
        "flash": "auto",
        "torch_brightness": 60,
        "storage": "auto",
        "rotation": 0,
    },
    "system": {
        "auto_time_sync": True,
        "timezone": "Asia/Shanghai",
        "apt_mirror": "tuna",
        "zram_enabled": True,
        "camera_hal_autostart": True,
        "cpu_mode": "auto",
    },
}

# Schema: (key, type, choices_or_None, label_zh)
SCHEMA = [
    ("wifi.enabled", "bool", None, "Wi-Fi 客户端 (STA) 开关"),
    ("wifi.ssid", "str", None, "Wi-Fi 名称 (SSID)"),
    ("wifi.psk", "str", None, "Wi-Fi 密码"),
    ("ap.enabled", "bool", None, "并发热点 (AP on p2p0) 开关"),
    ("ap.nat_enabled", "bool", None, "热点 NAT 转发 STA 网络开关"),
    ("ap.ssid", "str", None, "热点名称 (SSID)"),
    ("ap.psk", "str", None, "热点密码 (>=8位或留空开放)"),
    ("ap.channel", "choice", AP_CHANNELS, "热点信道 (auto 跟随 wlan0)"),
    ("vnc.enabled", "bool", None, "桌面环境与 VNC (JWM+TigerVNC) 开关"),
    ("vnc.geometry", "choice", VNC_GEOMETRIES, "VNC / scrcpy 桌面分辨率"),
    ("vnc.depth", "int_choice", [16, 24], "VNC 色深 (bit)"),
    ("scrcpy.enabled", "bool", None, "scrcpy 直连 Debian 桌面桥接开关"),
    ("scrcpy.fps", "int_choice", SCRCPY_FPS_CHOICES, "scrcpy 推流帧率 (FPS)"),
    ("scrcpy.bitrate", "int_choice", SCRCPY_BITRATE_CHOICES, "scrcpy 推流码率 (bps)"),
    ("mtp.enabled", "bool", None, "纯 Linux 原生 USB MTP 传图/传视频开关"),
    ("keys.enabled", "bool", None, "单实体按键拍照/录像/热点/关机手势开关"),
    ("keys.vibrate", "bool", None, "实体按键震动马达反馈开关"),
    ("keys.auto_sleep_sec", "int", None, "相机空闲自动休眠秒数 (0=不休眠)"),
    ("keys.long_press", "choice", KEYS_LONG_ACTIONS, "长按机身按键(1.2s)快捷动作 (torch=手电筒 / camera=休眠相机)"),
    ("web.enabled", "bool", None, "Web 配网与控制台门户开关"),
    ("web.port", "int", None, "Web 门户监听端口 (1024-65535)"),
    ("ssh.enabled", "bool", None, "OpenSSH 远程登录 (:22) 开关"),
    ("meow.enabled", "bool", None, "Meow Micro Agent AI 服务 (:8787) 开机自启开关"),
    ("meow.bind", "str", None, "Meow Agent 监听地址 (默认 0.0.0.0:8787)"),
    ("meow.workdir", "str", None, "Meow Agent 默认工作目录 (默认 /root)"),
    ("meow.token", "str", None, "Meow Agent 登录令牌 (MEOW_TOKEN，>=24位或留空自动生成)"),
    ("meow.api_key", "str", None, "Meow Agent OpenCode Go API Key (可选)"),
    ("usb.mode", "choice", USB_MODES, "USB 工作模式 (mtp=MTP+ADB / adb / rndis / webcam=USB摄像头)"),
    ("led.enabled", "bool", None, "AW9120 跑马灯状态指示动画总开关"),
    ("led.mode", "choice", LED_MODES, "跑马灯模式 (auto=自动状态指示)"),
    ("led.brightness", "int", None, "跑马灯亮度上限 (10-255)"),
    ("led.idle_off", "bool", None, "待机无操作时自动熄灭跑马灯省电"),
    ("camera.raw_dng", "bool", None, "拍照同时保存 13MP 10-bit 硬件 RAW (.dng)"),
    ("camera.video_flat", "bool", None, "录像启用硬件 Flat/类Log 低反差风格（便于套LUT调色）"),
    ("camera.video_bitrate", "int_choice", CAM_VIDEO_BITRATES, "录像硬件 H.264 码率 (bps)"),
    ("camera.video_res", "choice", CAM_VIDEO_RES, "录像分辨率 (硬件 H.264)"),
    ("camera.video_audio", "bool", None, "录像启用硬件麦克风立体声 AAC 录音"),
    ("camera.photo_res", "choice", CAM_PHOTO_RES, "拍照分辨率"),
    ("camera.iso", "choice", CAM_ISOS, "相机感光度 (ISO)"),
    ("camera.ev", "int_choice", CAM_EVS, "曝光补偿 (EV)"),
    ("camera.wb", "choice", CAM_WBS, "白平衡 (WB)"),
    ("camera.flash", "choice", CAM_FLASHES, "主闪光灯模式 (AW3648: off=关闭 / auto=自动 / on=强制 / torch=常亮)"),
    ("camera.torch_brightness", "int", None, "主闪光灯/手电筒亮度 (AW3648: 10-100%)"),
    ("camera.storage", "choice", CAM_STORAGES, "照片/录像存储位置 (auto=有SD卡优先录卡 / extsd=外置SD卡 / internal=本机)"),
    ("camera.rotation", "int_choice", CAM_ROTATIONS, "照片/录像方向旋转角度"),
    ("system.auto_time_sync", "bool", None, "联网自动同步系统时间"),
    ("system.timezone", "choice", TIMEZONES, "系统时区"),
    ("system.apt_mirror", "choice", list(APT_MIRRORS.keys()), "APT 软件镜像源"),
    ("system.zram_enabled", "bool", None, "512 MiB ZRAM 压缩内存交换开关"),
    ("system.cpu_mode", "choice", CPU_MODES, "CPU 核数与调度模式 (auto=智能1-4核 / dual=双核 / quad=四核常驻 / perf=四核满血1.3G)"),
    ("system.camera_hal_autostart", "bool", None, "开机自动启动纯 Linux 原生相机引擎 (xiaomo-camd, ~35M)"),
]
SCHEMA_MAP = {row[0]: row for row in SCHEMA}


def ensure_android_groups():
    """Ensure Android paranoid-network & hardware GIDs so ADB chroot calls have full network access."""
    os.environ["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    os.environ.setdefault("HOME", "/root")
    os.environ.setdefault("LANG", "C.UTF-8")
    os.environ.setdefault("LC_ALL", "C.UTF-8")
    if os.geteuid() == 0:
        try:
            cur = set(os.getgroups())
            need = {0, 27, 29, 44, 46, 1004, 1005, 1006, 1015, 1023, 3003, 3004, 3005}
            if not need.issubset(cur):
                os.setgroups(sorted(cur | need))
        except Exception:
            pass


def read_kv(path):
    out = {}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    except Exception:
        pass
    return out


def read_sys(path, default="N/A"):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except Exception:
        return default


def write_sys(path, val):
    with open(path, "w", encoding="utf-8") as f:
        f.write(str(val))


def deep_merge(base, override):
    res = copy.deepcopy(base)
    if not isinstance(override, dict):
        return res
    for k, v in override.items():
        if k in res and isinstance(res[k], dict) and isinstance(v, dict):
            res[k] = deep_merge(res[k], v)
        else:
            res[k] = v
    return res


def load_settings():
    cfg = copy.deepcopy(DEFAULT_SETTINGS)
    existed = os.path.exists(SETTINGS_PATH)
    if existed:
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8", errors="ignore") as f:
                data = json.load(f)
            cfg = deep_merge(cfg, data)
        except Exception:
            existed = False

    # First-time migration from legacy wifi.conf / ap.conf
    if not existed:
        w = read_kv(WIFI_CONF)
        if w.get("SSID") and w["SSID"] != "CHANGE_ME_WIFI_SSID":
            cfg["wifi"]["ssid"] = w["SSID"]
            cfg["wifi"]["psk"] = w.get("PSK", "")
        ap = read_kv(AP_CONF)
        if ap:
            cfg["ap"]["enabled"] = ap.get("AP_ENABLED", "1") != "0"
            cfg["ap"]["nat_enabled"] = ap.get("NAT_ENABLED", "1") != "0"
            if ap.get("AP_SSID"):
                cfg["ap"]["ssid"] = ap["AP_SSID"]
            if "AP_PSK" in ap:
                cfg["ap"]["psk"] = ap["AP_PSK"]
            if ap.get("AP_CHANNEL"):
                cfg["ap"]["channel"] = ap["AP_CHANNEL"]
        try:
            save_settings(cfg)
        except Exception:
            pass
    return cfg


def save_settings(cfg):
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, SETTINGS_PATH)

    # Keep legacy /sdcard/wifi.conf and /sdcard/ap.conf synchronized
    try:
        with open(WIFI_CONF, "w", encoding="utf-8") as f:
            f.write("# Synchronized by xiaomo_cfg (Unified System Settings)\n")
            f.write(f"SSID={cfg['wifi'].get('ssid', '')}\n")
            f.write(f"PSK={cfg['wifi'].get('psk', '')}\n")
    except Exception:
        pass
    try:
        with open(AP_CONF, "w", encoding="utf-8") as f:
            f.write("# Synchronized by xiaomo_cfg (Unified System Settings)\n")
            f.write(f"AP_ENABLED={'1' if cfg['ap'].get('enabled', True) else '0'}\n")
            f.write(f"AP_SSID={cfg['ap'].get('ssid', 'Xiaomo-AP')}\n")
            f.write(f"AP_PSK={cfg['ap'].get('psk', 'xiaomo1234')}\n")
            f.write(f"AP_CHANNEL={cfg['ap'].get('channel', 'auto')}\n")
            f.write(f"NAT_ENABLED={'1' if cfg['ap'].get('nat_enabled', True) else '0'}\n")
    except Exception:
        pass


def get_val(cfg, key):
    parts = key.split(".")
    cur = cfg
    for p in parts:
        cur = cur[p]
    return cur


def parse_bool(val):
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("1", "true", "on", "yes", "y", "enable", "enabled"):
        return True
    if s in ("0", "false", "off", "no", "n", "disable", "disabled"):
        return False
    raise ValueError(f"无效布尔值: {val} (请使用 1/0 或 on/off)")


def set_val(cfg, key, raw_val):
    if key not in SCHEMA_MAP:
        raise KeyError(f"未知设置项: {key}")
    _, typ, choices, _ = SCHEMA_MAP[key]
    if typ == "bool":
        v = parse_bool(raw_val)
    elif typ == "int":
        v = int(str(raw_val).strip())
        if key == "web.port" and not (1024 <= v <= 65535):
            raise ValueError("Web 端口必须在 1024-65535 之间")
        if key == "led.brightness" and not (10 <= v <= 255):
            raise ValueError("LED 亮度必须在 10-255 之间")
        if key == "camera.torch_brightness" and not (10 <= v <= 100):
            raise ValueError("手电筒亮度必须在 10-100 之间")
        if key == "keys.auto_sleep_sec" and v < 0:
            raise ValueError("自动休眠秒数不能小于 0")
    elif typ == "int_choice":
        v = int(str(raw_val).strip())
        if v not in choices:
            raise ValueError(f"{key} 可选值: {choices}")
    elif typ == "choice":
        v = str(raw_val).strip()
        if v not in choices:
            raise ValueError(f"{key} 可选值: {', '.join(choices)}")
    else:
        v = str(raw_val)
        if key == "ap.psk" and 0 < len(v) < 8:
            raise ValueError("WPA2 热点密码长度至少 8 位（或留空设为开放热点）")

    sec, field = key.split(".", 1)
    cfg[sec][field] = v
    return v


def android_prop(key, val=None):
    cmd = ["/system/bin/setprop", key, str(val)] if val is not None else ["/system/bin/getprop", key]
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode("utf-8", "ignore").strip()
    except Exception as e:
        return f"ERR: {e}"


def is_proc_running(pattern):
    return subprocess.call(["pgrep", "-f", pattern], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


# ---------------- Hardware & Service Actions ----------------

def ensure_wlan0():
    if not os.path.exists("/sys/class/net/wlan0") and os.path.exists("/dev/wmtWifi"):
        try:
            write_sys("/dev/wmtWifi", "1")
            time.sleep(2)
        except Exception:
            pass
    subprocess.call(["ip", "link", "set", "wlan0", "up"], stderr=subprocess.DEVNULL)


def scan_wifi():
    ensure_android_groups()
    ensure_wlan0()
    out = subprocess.getoutput("iw dev wlan0 scan 2>/dev/null")
    nets = {}
    cur_sig, cur_sec = -99, "OPEN"
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("BSS "):
            cur_sig, cur_sec = -99, "OPEN"
        elif s.startswith("signal:"):
            try:
                cur_sig = int(float(s.split()[1]))
            except Exception:
                pass
        elif "RSN:" in s or "WPA:" in s:
            cur_sec = "WPA2"
        elif s.startswith("SSID:"):
            ssid = s[5:].strip()
            if ssid and not ssid.startswith("\\x00"):
                if ssid not in nets or cur_sig > nets[ssid]["signal"]:
                    nets[ssid] = {"ssid": ssid, "signal": cur_sig, "sec": cur_sec}
    return sorted(nets.values(), key=lambda x: -x["signal"])


def disconnect_wifi():
    subprocess.call("pkill -f 'wpa_supplicant.*wlan0'; pkill -f 'dhclient.*wlan0'", shell=True, stderr=subprocess.DEVNULL)
    subprocess.call(["ip", "addr", "flush", "dev", "wlan0"], stderr=subprocess.DEVNULL)
    return "Wi-Fi (STA) 已断开"


def apply_wifi(cfg):
    ensure_android_groups()
    w = cfg["wifi"]
    if not w.get("enabled", True):
        return disconnect_wifi()
    ssid = w.get("ssid", "").strip()
    psk = w.get("psk", "")
    if not ssid or ssid == "CHANGE_ME_WIFI_SSID":
        return "Wi-Fi 已启用但未设置 SSID，请先扫描或输入 SSID"
    os.makedirs("/etc/wpa_supplicant", exist_ok=True)
    os.makedirs("/run/wpa_supplicant", exist_ok=True)
    with open(WPA_CONF, "w", encoding="utf-8") as f:
        f.write("ctrl_interface=/run/wpa_supplicant\nupdate_config=1\nnetwork={\n")
        f.write(f'    ssid="{ssid}"\n')
        if psk:
            f.write(f'    psk="{psk}"\n    key_mgmt=WPA-PSK\n')
        else:
            f.write("    key_mgmt=NONE\n")
        f.write("}\n")
    os.chmod(WPA_CONF, 0o600)
    ensure_wlan0()
    subprocess.call("pkill -f 'wpa_supplicant.*wlan0'; pkill -f 'dhclient.*wlan0'", shell=True, stderr=subprocess.DEVNULL)
    subprocess.call(["wpa_supplicant", "-B", "-Dnl80211", "-iwlan0", "-c", WPA_CONF], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(2)
    subprocess.call(["dhclient", "-1", "wlan0"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ip = subprocess.getoutput("ip -4 addr show wlan0 2>/dev/null | awk '/inet /{print $2}' | head -n1").strip()
    if cfg["ap"].get("enabled", True) and is_proc_running("hostapd.*xiaomo-ap.conf"):
        subprocess.call(["/usr/local/sbin/xiaomo-ap.sh", "nat"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if ip and cfg["system"].get("auto_time_sync", True):
        sync_time()
    return f"Wi-Fi '{ssid}' 已连接: {ip or 'DHCP等待中'}"


def apply_ap(cfg):
    ensure_android_groups()
    save_settings(cfg)
    if cfg["ap"].get("enabled", True):
        out = subprocess.getoutput("/usr/local/sbin/xiaomo-ap.sh restart 2>&1")
    else:
        out = subprocess.getoutput("/usr/local/sbin/xiaomo-ap.sh stop 2>&1")
    lines = [l for l in out.splitlines() if l.strip()]
    return lines[-1] if lines else "AP 设置已应用"


def apply_nat_only(cfg):
    ensure_android_groups()
    save_settings(cfg)
    return subprocess.getoutput("/usr/local/sbin/xiaomo-ap.sh nat 2>&1").strip()


def apply_vnc(cfg):
    ensure_android_groups()
    v = cfg["vnc"]
    subprocess.call(["vncserver", "-kill", ":1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.call("rm -f /tmp/.X1-lock /tmp/.X11-unix/X1", shell=True, stderr=subprocess.DEVNULL)
    if not v.get("enabled", True):
        return "VNC + JWM 桌面已关闭（已释放图形内存）"
    geom = v.get("geometry", "1024x600")
    depth = str(v.get("depth", 16))
    env = os.environ.copy()
    env["HOME"] = "/root"
    env["USER"] = "root"
    subprocess.call(["vncserver", ":1", "-geometry", geom, "-depth", depth, "-localhost", "no"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return f"VNC + JWM 已启动 (:1 / 5901, {geom}x{depth})"


def set_vnc_password(pw):
    if len(pw) < 6:
        raise ValueError("VNC 密码至少需要 6 位")
    os.makedirs("/root/.vnc", exist_ok=True)
    p = subprocess.Popen(["vncpasswd", "-f"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    out, _ = p.communicate((pw + "\n").encode("utf-8"))
    with open("/root/.vnc/passwd", "wb") as f:
        f.write(out)
    os.chmod("/root/.vnc/passwd", 0o600)
    return "VNC 密码已更新（下次 VNC 连接生效）"


def apply_web(cfg):
    ensure_android_groups()
    w = cfg["web"]
    subprocess.call("pkill -f '/usr/local/sbin/xiaomo-web.py'", shell=True, stderr=subprocess.DEVNULL)
    time.sleep(0.3)
    if not w.get("enabled", True):
        return "Web 配网门户已停止"
    port = int(w.get("port", 8080))
    with open("/var/log/xiaomo-web.log", "a", encoding="utf-8") as lf:
        subprocess.Popen(
            ["/usr/local/sbin/xiaomo-web.py", str(port)],
            stdin=subprocess.DEVNULL,
            stdout=lf,
            stderr=lf,
            start_new_session=True,
            close_fds=True,
        )
    return f"Web 配网门户已启动 (端口 {port})"


def apply_ssh(cfg):
    ensure_android_groups()
    if cfg["ssh"].get("enabled", True):
        os.makedirs("/run/sshd", exist_ok=True)
        if not is_proc_running("/usr/sbin/sshd"):
            subprocess.call(["/usr/sbin/sshd"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "OpenSSH 服务已启动 (端口 22)"
    else:
        subprocess.call("pkill -x sshd", shell=True, stderr=subprocess.DEVNULL)
        return "OpenSSH 服务已停止"


def set_root_password(pw):
    if not pw:
        raise ValueError("root 密码不能为空")
    p = subprocess.Popen(["chpasswd"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    _, err = p.communicate(f"root:{pw}\n".encode("utf-8"))
    if p.returncode != 0:
        raise RuntimeError(err.decode("utf-8", "ignore"))
    return "root 登录密码已更新"


def apply_usb(cfg):
    ensure_android_groups()
    mode = cfg["usb"].get("mode", "mtp")
    # Stop rndis DHCP helper when switching away from rndis/webcam
    if mode not in ("rndis", "webcam") and os.path.exists("/run/xiaomo-rndis-dnsmasq.pid"):
        try:
            pid = int(open("/run/xiaomo-rndis-dnsmasq.pid").read().strip())
            os.kill(pid, 15)
        except Exception:
            pass
        try:
            os.unlink("/run/xiaomo-rndis-dnsmasq.pid")
        except Exception:
            pass
    m = {"adb": "adb", "rndis": "rndis,adb", "webcam": "rndis,adb", "mtp": "mtp,adb"}.get(mode, "mtp,adb")
    android_prop("persist.sys.usb.config", m)
    android_prop("sys.usb.config", m)
    if mode in ("rndis", "webcam"):
        time.sleep(1.2)
        subprocess.call(["ip", "addr", "flush", "dev", "rndis0"], stderr=subprocess.DEVNULL)
        subprocess.call(["ip", "addr", "add", "192.168.42.129/24", "dev", "rndis0"], stderr=subprocess.DEVNULL)
        subprocess.call(["ip", "link", "set", "rndis0", "up"], stderr=subprocess.DEVNULL)
        # Auto-DHCP on rndis0 so PC gets IP immediately upon USB plug-in (zero manual IP setup!)
        if not os.path.exists("/run/xiaomo-rndis-dnsmasq.pid"):
            subprocess.call([
                "dnsmasq", "--interface=rndis0", "--bind-interfaces", "--port=0",
                "--listen-address=192.168.42.129",
                "--dhcp-range=192.168.42.10,192.168.42.50,12h",
                "--pid-file=/run/xiaomo-rndis-dnsmasq.pid",
                "--dhcp-leasefile=/var/lib/misc/xiaomo-rndis.leases",
                "--no-hosts",
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if mode == "webcam":
            if not is_camera_hal_running():
                set_camera_hal(True)
            return "USB 摄像头模式已开启！(USB RNDIS: http://192.168.42.129:8081/video | ADB直连: adb forward tcp:8081 tcp:8081)"
        return "USB 已切换为 RNDIS 网卡 + ADB (192.168.42.129/24, 自动DHCP)"
    return f"USB 已切换为 {m}"


def apply_mtp(cfg):
    ensure_android_groups()
    en = cfg.get("mtp", {}).get("enabled", True)
    if not en:
        subprocess.call("pkill -f '/usr/local/sbin/xiaomo-mtpd.py'", shell=True, stderr=subprocess.DEVNULL)
        if cfg["usb"].get("mode") == "mtp":
            cfg["usb"]["mode"] = "adb"
            save_settings(cfg)
            apply_usb(cfg)
        return "原生 USB MTP 守护已关闭"
    if cfg["usb"].get("mode") == "adb":
        cfg["usb"]["mode"] = "mtp"
        save_settings(cfg)
    if not is_proc_running("/usr/local/sbin/xiaomo-mtpd.py"):
        with open("/var/log/xiaomo-mtpd.log", "a", encoding="utf-8") as lf:
            subprocess.Popen(
                ["/usr/local/sbin/xiaomo-mtpd.py"],
                stdin=subprocess.DEVNULL, stdout=lf, stderr=lf,
                start_new_session=True, close_fds=True,
            )
        time.sleep(0.4)
    if cfg["usb"].get("mode") == "mtp":
        apply_usb(cfg)
    return "原生 Linux USB MTP 已启用 (mtp,adb 共存，直连 /sdcard)"


def apply_keys(cfg):
    ensure_android_groups()
    en = cfg.get("keys", {}).get("enabled", True)
    if not en:
        subprocess.call("pkill -f '/usr/local/sbin/xiaomo-keysd.py'", shell=True, stderr=subprocess.DEVNULL)
        return "实体按键守护已关闭"
    if not is_proc_running("/usr/local/sbin/xiaomo-keysd.py"):
        with open("/var/log/xiaomo-keysd.log", "a", encoding="utf-8") as lf:
            subprocess.Popen(
                ["/usr/local/sbin/xiaomo-keysd.py"],
                stdin=subprocess.DEVNULL, stdout=lf, stderr=lf,
                start_new_session=True, close_fds=True,
            )
    return f"单键手势守护运行中 (震动={'开' if cfg['keys'].get('vibrate', True) else '关'}, 相机自动休眠={cfg['keys'].get('auto_sleep_sec', 180)}s)"


def apply_scrcpy(cfg):
    en = cfg.get("scrcpy", {}).get("enabled", True)
    dis_flag = "/run/xiaomo-scrcpy.disabled"
    if en:
        try:
            if os.path.exists(dis_flag):
                os.unlink(dis_flag)
        except Exception:
            pass
        return f"scrcpy 直连 Debian 桌面已启用 ({cfg['scrcpy'].get('fps', 18)}fps, {cfg['scrcpy'].get('bitrate', 2000000)//1000}kbps)"
    else:
        open(dis_flag, "w").close()
        subprocess.call("pkill -f '/usr/local/sbin/xiaomo-scrcpy-server.py'", shell=True, stderr=subprocess.DEVNULL)
        return "scrcpy 直连 Debian 桌面已禁用"


def apply_timezone(cfg):
    tz = cfg["system"].get("timezone", "Asia/Shanghai")
    zpath = f"/usr/share/zoneinfo/{tz}"
    if os.path.exists(zpath):
        try:
            if os.path.lexists("/etc/localtime"):
                os.unlink("/etc/localtime")
            os.symlink(zpath, "/etc/localtime")
        except Exception:
            pass
    with open("/etc/timezone", "w", encoding="utf-8") as f:
        f.write(tz + "\n")
    return f"时区已设为 {tz} ({subprocess.getoutput('date')})"


def sync_time():
    ensure_android_groups()
    for url in ("http://mirrors.tuna.tsinghua.edu.cn", "http://deb.debian.org", "http://www.baidu.com"):
        d = subprocess.getoutput(f"curl -sI --max-time 6 {url} 2>/dev/null | grep -i '^Date:' | head -n 1 | sed 's/^[Dd]ate: //;s/\\r//'").strip()
        if d:
            subprocess.call(["date", "-s", d], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"系统时间已同步: {subprocess.getoutput('date')}"
    return "同步时间失败（请检查网络连接）"


def apply_apt_mirror(cfg):
    mk = cfg["system"].get("apt_mirror", "tuna")
    label, url = APT_MIRRORS.get(mk, APT_MIRRORS["tuna"])
    with open("/etc/apt/sources.list", "w", encoding="utf-8") as f:
        f.write(f"deb {url} bullseye main contrib non-free\n")
        f.write(f"deb {url} bullseye-updates main contrib non-free\n")
    return f"APT 镜像源已切换为 {label} ({url})"


def apply_cpu_mode(cfg):
    """Control MTK HPS (Hotplug Service) + cpufreq governor for 1-4 Cortex-A53 cores."""
    mode = cfg.get("system", {}).get("cpu_mode", "auto")
    hps = "/proc/hps"
    try:
        if mode == "perf":
            if os.path.exists(hps + "/enabled"):
                write_sys(hps + "/enabled", "0")
            for i in (1, 2, 3):
                p = f"/sys/devices/system/cpu/cpu{i}/online"
                if os.path.exists(p):
                    try:
                        write_sys(p, "1")
                    except Exception:
                        pass
            for i in (0, 1, 2, 3):
                gp = f"/sys/devices/system/cpu/cpu{i}/cpufreq/scaling_governor"
                if os.path.exists(gp):
                    try:
                        write_sys(gp, "performance")
                    except Exception:
                        pass
            return f"CPU 已切换为四核满血性能 (1.30 GHz, 在线: {read_sys('/sys/devices/system/cpu/online')})"
        elif mode == "quad":
            if os.path.exists(hps + "/enabled"):
                write_sys(hps + "/enabled", "1")
                write_sys(hps + "/num_limit_power_serv", "4")
                write_sys(hps + "/num_base_perf_serv", "4")
            for i in (0, 1, 2, 3):
                gp = f"/sys/devices/system/cpu/cpu{i}/cpufreq/scaling_governor"
                if os.path.exists(gp):
                    try:
                        write_sys(gp, "interactive")
                    except Exception:
                        pass
            time.sleep(0.25)
            return f"CPU 已切换为四核常驻均衡 (动态调频, 在线: {read_sys('/sys/devices/system/cpu/online')})"
        elif mode == "dual":
            if os.path.exists(hps + "/enabled"):
                write_sys(hps + "/enabled", "1")
                write_sys(hps + "/num_limit_power_serv", "2")
                write_sys(hps + "/num_base_perf_serv", "2")
            gp = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
            if os.path.exists(gp):
                try:
                    write_sys(gp, "interactive")
                except Exception:
                    pass
            time.sleep(0.25)
            return f"CPU 已切换为双核省电模式 (上限2核, 在线: {read_sys('/sys/devices/system/cpu/online')})"
        else:
            if os.path.exists(hps + "/enabled"):
                write_sys(hps + "/enabled", "1")
                write_sys(hps + "/num_limit_power_serv", "4")
                write_sys(hps + "/num_base_perf_serv", "1")
            gp = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
            if os.path.exists(gp):
                try:
                    write_sys(gp, "interactive")
                except Exception:
                    pass
            time.sleep(0.2)
            return f"CPU 已切换为 MTK HPS 智能调度 (1-4核动态启停, 当前在线: {read_sys('/sys/devices/system/cpu/online')})"
    except Exception as e:
        return f"CPU 调度设置失败: {e}"


def apply_zram(cfg):
    en = cfg["system"].get("zram_enabled", True)
    if not os.path.exists("/dev/block/zram0"):
        return "未检测到 /dev/block/zram0"
    if en:
        if "zram0" not in read_sys("/proc/swaps", ""):
            subprocess.call("swapoff /dev/block/zram0 2>/dev/null; echo 1 > /sys/block/zram0/reset 2>/dev/null; echo 536870912 > /sys/block/zram0/disksize 2>/dev/null; mkswap /dev/block/zram0 >/dev/null 2>&1; swapon /dev/block/zram0 >/dev/null 2>&1", shell=True)
        return "512 MiB ZRAM 压缩交换分区已开启"
    else:
        subprocess.call(["swapoff", "/dev/block/zram0"], stderr=subprocess.DEVNULL)
        return "ZRAM 交换分区已关闭"


def trigger_led_event(event_name, duration=0.8):
    try:
        with open("/run/xiaomo-led.event", "w", encoding="utf-8") as f:
            json.dump({"event": event_name, "duration": float(duration)}, f)
    except Exception:
        pass


def set_led_live(brightness=0, effect=None):
    if not os.path.exists(LED_BASE):
        return "未检测到 AW9120 LED 节点"
    b = max(0, min(255, int(brightness)))
    if b == 0 and effect is None:
        write_sys(LED_BASE + "/hwen", "0")
        return "AW9120 跑马灯已关闭"
    write_sys(LED_BASE + "/hwen", "1")
    if effect is not None:
        write_sys(LED_BASE + "/effect", str(effect))
        return f"AW9120 灯效已设为 {effect}"
    write_sys(LED_BASE + "/mybrightness", str(b))
    return f"AW9120 亮度已设为 {b}"


def apply_led(cfg):
    ensure_android_groups()
    lc = cfg.get("led", {})
    en = lc.get("enabled", True) and lc.get("mode", "auto") != "off"
    if not en:
        subprocess.call("pkill -f '/usr/local/sbin/xiaomo-ledd.py'", shell=True, stderr=subprocess.DEVNULL)
        time.sleep(0.15)
        set_led_live(0)
        return "AW9120 跑马灯动画服务已关闭"
    if not is_proc_running("/usr/local/sbin/xiaomo-ledd.py"):
        with open("/var/log/xiaomo-ledd.log", "a", encoding="utf-8") as lf:
            subprocess.Popen(
                ["/usr/local/sbin/xiaomo-ledd.py"],
                stdin=subprocess.DEVNULL,
                stdout=lf,
                stderr=lf,
                start_new_session=True,
                close_fds=True,
            )
    return f"AW9120 跑马灯动画运行中 (模式={lc.get('mode', 'auto')}, 亮度={lc.get('brightness', 80)})"


def is_camera_hal_running():
    return os.path.exists(CAMD_SOCK) and is_proc_running("xiaomo-camd")


def is_recording():
    return os.path.exists(RECORDING_FLAG)


# Minimal pure-native hardware daemons for xiaomo-camd (ZERO zygote / ZERO system_server / ZERO cameraserver!)
CAMERA_SERVICES = [
    "servicemanager", "nvram_daemon", "NvRAMAgent",
    "MtkCodecService", "mediacodec", "media",
]


def camd_cmd(cmd_str, timeout=25.0):
    """Send a line command to pure-Linux /sbin/xiaomo-camd over /run/xiaomo-camd.sock."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(CAMD_SOCK)
        s.sendall((cmd_str.strip() + "\n").encode("utf-8"))
        chunks = []
        while True:
            b = s.recv(4096)
            if not b:
                break
            chunks.append(b)
            if b"\n" in b:
                break
        raw = b"".join(chunks).decode("utf-8", "ignore").strip()
        return json.loads(raw) if raw else {"ok": False, "error": "empty_response"}
    finally:
        try:
            s.close()
        except Exception:
            pass


def ensure_media_shortcuts():
    """Ensure internal & external SD DCIM dirs are effortless to find from Debian, WebApp, and Android."""
    try:
        os.makedirs("/sdcard/DCIM/Camera", exist_ok=True)
        os.makedirs("/storage/emulated", exist_ok=True)
        os.makedirs(EXTSD_MOUNT, exist_ok=True)
        for link, target in (
            ("/storage/emulated/0", "/sdcard"),
            ("/root/照片与录像", "/sdcard/DCIM/Camera"),
            ("/root/本机存储", "/sdcard"),
            ("/root/外置SD卡", EXTSD_MOUNT),
        ):
            if not os.path.lexists(link):
                os.symlink(target, link)
    except Exception:
        pass


def find_extsd_dev():
    """Find inserted MicroSD block device (MTK msdc1 -> /dev/block/mmcblk1*)."""
    for cand in (
        "/dev/block/mmcblk1p1",
        "/dev/block/mmcblk1p2",
        "/dev/block/mmcblk1",
        "/dev/mmcblk1p1",
        "/dev/mmcblk1",
    ):
        if os.path.exists(cand):
            return cand
    return None


def is_extsd_mounted():
    try:
        return os.path.ismount(EXTSD_MOUNT) and os.access(EXTSD_MOUNT, os.W_OK)
    except Exception:
        return False


def mount_extsd():
    """Auto-mount inserted MicroSD card to /mnt/extsd (shared across chroot & xiaomo-camd!)."""
    ensure_android_groups()
    os.makedirs(EXTSD_MOUNT, exist_ok=True)
    if is_extsd_mounted():
        os.makedirs(EXTSD_MOUNT + "/DCIM/Camera", exist_ok=True)
        return True, f"外置 SD 卡已挂载 ({EXTSD_MOUNT})"
    dev = find_extsd_dev()
    if not dev:
        return False, "未检测到外置 MicroSD 卡"
    attempts = [
        ["mount", "-t", "vfat", "-o", "rw,utf8,umask=000,noatime", dev, EXTSD_MOUNT],
        ["mount.exfat-fuse", "-o", "rw,umask=000,noatime", dev, EXTSD_MOUNT],
        ["mount", "-t", "ext4", "-o", "rw,noatime", dev, EXTSD_MOUNT],
        ["mount", "-o", "rw", dev, EXTSD_MOUNT],
    ]
    for cmd in attempts:
        try:
            rc = subprocess.call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if rc == 0 and os.path.ismount(EXTSD_MOUNT):
                try:
                    os.makedirs(EXTSD_MOUNT + "/DCIM/Camera", exist_ok=True)
                except Exception:
                    pass
                return True, f"外置 SD 卡已自动挂载 ({dev} -> {EXTSD_MOUNT})"
        except Exception:
            pass
    return False, f"外置 SD 卡挂载失败 ({dev}，请格式化为 FAT32 / exFAT / ext4)"


def umount_extsd(force=False):
    if not os.path.ismount(EXTSD_MOUNT):
        return True, "外置 SD 卡当前未挂载"
    subprocess.call(["sync"], stderr=subprocess.DEVNULL)
    cmd = ["umount", "-l", EXTSD_MOUNT] if force else ["umount", EXTSD_MOUNT]
    rc = subprocess.call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if rc != 0 and not force:
        rc = subprocess.call(["umount", "-l", EXTSD_MOUNT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.ismount(EXTSD_MOUNT):
        return True, "外置 SD 卡已安全弹出，现在可拔卡"
    return False, "外置 SD 卡正被占用，请先停止录像再弹出"


def get_active_dcim_dir(cfg=None):
    cfg = cfg or load_settings()
    mode = cfg.get("camera", {}).get("storage", "auto")
    if mode != "internal" and is_extsd_mounted():
        d = EXTSD_MOUNT + "/DCIM/Camera"
        try:
            os.makedirs(d, exist_ok=True)
            if os.access(d, os.W_OK):
                return d, "extsd"
        except Exception:
            pass
    os.makedirs("/sdcard/DCIM/Camera", exist_ok=True)
    return "/sdcard/DCIM/Camera", "internal"


def _statvfs_info(path):
    try:
        st = os.statvfs(path)
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = max(0, total - free)
        pct = round((used / total) * 100.0, 1) if total > 0 else 0.0
        return {"total": total, "used": used, "free": free, "pct": pct}
    except Exception:
        return {"total": 0, "used": 0, "free": 0, "pct": 0.0}


def get_storage_info(cfg=None):
    cfg = cfg or load_settings()
    internal = _statvfs_info("/sdcard")
    internal["mount"] = "/sdcard"
    internal["dcim"] = "/sdcard/DCIM/Camera"
    sd_dev = find_extsd_dev()
    sd_mounted = is_extsd_mounted()
    extsd = _statvfs_info(EXTSD_MOUNT) if sd_mounted else {"total": 0, "used": 0, "free": 0, "pct": 0.0}
    extsd["present"] = bool(sd_dev or sd_mounted)
    extsd["mounted"] = sd_mounted
    extsd["dev"] = sd_dev or ""
    extsd["mount"] = EXTSD_MOUNT
    extsd["dcim"] = EXTSD_MOUNT + "/DCIM/Camera"
    active_dir, active_tag = get_active_dcim_dir(cfg)
    return {
        "mode": cfg.get("camera", {}).get("storage", "auto"),
        "active": active_tag,
        "active_dir": active_dir,
        "internal": internal,
        "extsd": extsd,
    }


def is_torch_on():
    if os.path.exists(TORCH_FLAG):
        return True
    try:
        reg = read_sys(FLASH_BASE + "/reg", "")
        # Note: reg 1 = 0x13 is AW9120 5V boost standby (0mA on flash), NOT torch ON!
        if any(k in reg for k in ("reg 1 = 0x B", "reg 1 = 0x0B", "reg 1 = 0x1B", "reg 1 = 0x 9", "reg 1 = 0x A")):
            return True
    except Exception:
        pass
    return False


def set_torch(on, brightness_pct=None):
    """Direct AW3648 dual-LED main flash/torch control (never stomped by xiaomo-ledd AW9120!)."""
    cfg = load_settings()
    cc = cfg.get("camera", {})
    pct = int(cc.get("torch_brightness", 60) if brightness_pct is None else brightness_pct)
    pct = max(10, min(100, pct))
    # Map 10..100% -> AW3648 torch current register 0x04..0x3F (6..63)
    reg_val = max(4, min(0x3F, int(round(pct * 0.63))))
    hex_val = f"{reg_val:02x}"
    try:
        if on:
            # 1. Mark TORCH_FLAG FIRST so xiaomo-ledd.py immediately yields AW3648 registers!
            try:
                open(TORCH_FLAG, "w").write(f"{pct}\n")
            except Exception:
                pass
            # 2. Coordinate with xiaomo-camd so MTK 3ATHREAD keeps flash in torch mode!
            if is_camera_hal_running() and not is_recording():
                try:
                    camd_cmd("set flash=torch", timeout=3.0)
                except Exception:
                    pass
            # 3. Apply exact user brightness & enable AW3648 Torch mode (0x0B)
            write_sys(FLASH_BASE + "/hwen", "1")
            write_sys(FLASH_BASE + "/reg", f"05 {hex_val}")
            write_sys(FLASH_BASE + "/reg", f"06 {hex_val}")
            write_sys(FLASH_BASE + "/reg", "01 0b")
            return f"主闪光灯/手电筒已常亮 (AW3648 亮度 {pct}%)"
        else:
            # 1. Clear TORCH_FLAG first
            try:
                if os.path.exists(TORCH_FLAG):
                    os.unlink(TORCH_FLAG)
            except Exception:
                pass
            # 2. If saved camera.flash was "torch", revert to "off" so apply_camera won't re-enable it
            saved_flash = cc.get("flash", "auto")
            if saved_flash == "torch":
                cc["flash"] = "off"
                saved_flash = "off"
                try:
                    save_settings(cfg)
                except Exception:
                    pass
            # 3. Notify xiaomo-camd to leave torch mode
            if is_camera_hal_running() and not is_recording():
                try:
                    camd_cmd(f"set flash={saved_flash}", timeout=3.0)
                except Exception:
                    pass
            # 4. Turn main flash LEDs completely OFF (keep 5V boost standby 0x13 if AW9120 ring is running!)
            if os.path.exists(FLASH_BASE + "/reg"):
                write_sys(FLASH_BASE + "/reg", "05 00")
                write_sys(FLASH_BASE + "/reg", "06 00")
                if is_proc_running("xiaomo-ledd.py"):
                    write_sys(FLASH_BASE + "/reg", "01 13")
                else:
                    write_sys(FLASH_BASE + "/reg", "01 00")
            return "主闪光灯/手电筒已关闭"
    except Exception as e:
        return f"手电筒控制失败: {e}"


def toggle_torch():
    return set_torch(not is_torch_on())


def apply_camera(cfg):
    """Push current camera Pro settings live into running xiaomo-camd."""
    cc = cfg.get("camera", {})
    flash_mode = cc.get("flash", "auto")
    storage_mode = cc.get("storage", "auto")
    if flash_mode == "torch":
        set_torch(True, cc.get("torch_brightness", 60))
    elif is_torch_on():
        # Update live torch brightness if user dragged the torch slider while torch is ON
        set_torch(True, cc.get("torch_brightness", 60))
    if not is_camera_hal_running():
        return f"相机/闪光灯设置已保存 (闪光灯={flash_mode}, 存储={storage_mode}, 手电筒亮度={cc.get('torch_brightness', 60)}%)"
    eff_flash = "torch" if is_torch_on() else flash_mode
    cmd = (
        f"set raw_dng={1 if cc.get('raw_dng') else 0} "
        f"flat={1 if cc.get('video_flat') else 0} "
        f"bitrate={int(cc.get('video_bitrate', 20000000))} "
        f"video_res={cc.get('video_res', '1920x1080')} "
        f"audio={1 if cc.get('video_audio', True) else 0} "
        f"photo_res={cc.get('photo_res', '4160x3120')} "
        f"iso={cc.get('iso', 'auto')} "
        f"ev={int(cc.get('ev', 0))} "
        f"wb={cc.get('wb', 'auto')} "
        f"flash={eff_flash} "
        f"storage={storage_mode} "
        f"rotation={int(cc.get('rotation', 0))}"
    )
    try:
        r = camd_cmd(cmd, timeout=8.0)
        if is_torch_on():
            # Re-assert user torch brightness after HAL set_parameters
            pct = max(10, min(100, int(cc.get("torch_brightness", 60))))
            hv = f"{max(4, min(0x3F, int(round(pct * 0.63)))):02x}"
            write_sys(FLASH_BASE + "/reg", f"05 {hv}")
            write_sys(FLASH_BASE + "/reg", f"06 {hv}")
            write_sys(FLASH_BASE + "/reg", "01 0b")
        if r.get("ok"):
            return (
                f"相机参数已实时应用 (闪光灯={flash_mode}, 存储={storage_mode}, RAW={'ON' if cc.get('raw_dng') else 'OFF'}, "
                f"Flat={'ON' if cc.get('video_flat') else 'OFF'}, "
                f"{cc.get('video_res','1920x1080')}@{int(cc.get('video_bitrate',20000000))//1000000}Mbps)"
            )
        return f"相机参数应用失败: {r.get('error', r)}"
    except Exception as e:
        return f"相机参数同步异常: {e}"


def set_camera_hal(on):
    cfg = load_settings()
    ensure_media_shortcuts()
    if on:
        try:
            open("/run/xiaomo-cam-hal.on", "w").write("1\n")
        except Exception:
            pass
        # Start minimal native hardware services (ZERO zygote / ZERO system_server / ZERO Java!)
        for svc in CAMERA_SERVICES:
            android_prop("ctl.start", svc)
        time.sleep(0.5)
        if not is_camera_hal_running():
            android_prop("ctl.start", "xiaomo_camd")
        for _ in range(30):
            if is_camera_hal_running():
                try:
                    st = camd_cmd("status", timeout=2.0)
                    if st.get("ok"):
                        apply_camera(cfg)
                        return "纯 Linux 原生相机引擎 (xiaomo-camd) 已就绪（零 Android/Java，极速响应！）"
                except Exception:
                    pass
            time.sleep(0.3)
        return "正在启动原生相机引擎 (xiaomo-camd)，请稍候重试"
    else:
        if is_recording():
            video_stop()
        try:
            if os.path.exists("/run/xiaomo-cam-hal.on"):
                os.unlink("/run/xiaomo-cam-hal.on")
        except Exception:
            pass
        if is_camera_hal_running():
            try:
                camd_cmd("quit", timeout=3.0)
            except Exception:
                pass
        android_prop("ctl.stop", "xiaomo_camd")
        for svc in ("mediacodec", "media", "MtkCodecService"):
            android_prop("ctl.stop", svc)
        time.sleep(0.4)
        return "原生相机引擎已休眠关闭（已释放内存）"


def capture_preview():
    if not is_camera_hal_running():
        return {"ok": False, "error": "camera_off"}
    try:
        return camd_cmd("preview", timeout=5.0)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def capture_preview_jpg(width=192, quality=22):
    if not is_camera_hal_running():
        return {"ok": False, "error": "camera_off"}
    try:
        return camd_cmd(f"preview_jpg w={int(width)} q={int(quality)}", timeout=5.0)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def grab_preview_jpg_bytes(width=144, quality=20):
    """Zero-disk-IO binary JPEG frame fetch directly from /run/xiaomo-camd.sock (~1ms!)."""
    if not is_camera_hal_running():
        return None, 0, 0
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(3.0)
    try:
        s.connect(CAMD_SOCK)
        s.sendall(f"get_jpg w={int(width)} q={int(quality)}\n".encode("ascii"))
        hdr = bytearray()
        while len(hdr) < 8:
            c = s.recv(8 - len(hdr))
            if not c:
                return None, 0, 0
            hdr.extend(c)
        sz = int.from_bytes(hdr[0:4], "little")
        ow = int.from_bytes(hdr[4:6], "little")
        oh = int.from_bytes(hdr[6:8], "little")
        if sz <= 0 or sz > 2 * 1024 * 1024:
            return None, 0, 0
        buf = bytearray()
        while len(buf) < sz:
            c = s.recv(min(65536, sz - len(buf)))
            if not c:
                break
            buf.extend(c)
        if len(buf) != sz:
            return None, 0, 0
        return bytes(buf), ow, oh
    except Exception:
        return None, 0, 0
    finally:
        try:
            s.close()
        except Exception:
            pass


def get_light_meter():
    if not is_camera_hal_running():
        return {"ok": False, "error": "camera_off"}
    try:
        return camd_cmd("meter", timeout=2.5)
    except Exception as e:
        return {"ok": False, "error": str(e)}


def take_photo(raw=None):
    cfg = load_settings()
    if not is_camera_hal_running():
        return "相机引擎未启动，请先开启相机引擎"
    ensure_media_shortcuts()
    want_raw = cfg.get("camera", {}).get("raw_dng", False) if raw is None else bool(raw)
    trigger_led_event("photo", 0.5)
    try:
        r = camd_cmd(f"photo raw={1 if want_raw else 0}", timeout=25.0)
    except Exception as e:
        return f"拍照失败: {e}"
    if not r.get("ok"):
        return f"拍照失败: {r.get('error', r)}"
    fp = r.get("file", "")
    sz = int(r.get("bytes", 0) or 0)
    ms = int(r.get("ms", 0) or 0)
    msg = f"拍照成功！{fp} ({sz/1024/1024:.2f} MB, {ms}ms)"
    if r.get("dng"):
        dsz = int(r.get("dng_bytes", 0) or 0)
        msg += f" + RAW: {r['dng']} ({dsz/1024/1024:.1f} MB)"
    return msg


def video_start(flat=None):
    cfg = load_settings()
    if not is_camera_hal_running():
        return "相机引擎未启动，请先开启相机引擎"
    ensure_media_shortcuts()
    cc = cfg.get("camera", {})
    use_flat = cc.get("video_flat", False) if flat is None else bool(flat)
    br = int(cc.get("video_bitrate", 20000000))
    aud = 1 if cc.get("video_audio", True) else 0
    try:
        r = camd_cmd(f"video_start flat={1 if use_flat else 0} bitrate={br} audio={aud}", timeout=15.0)
    except Exception as e:
        return f"录像启动失败: {e}"
    if not r.get("ok"):
        return f"录像启动失败: {r.get('error', r)}"
    if r.get("already_recording"):
        return f"已经在录像中: {r.get('file', '')}"
    mode_s = "Flat/类Log" if use_flat else "标准色彩"
    aud_s = "+AAC音频" if r.get("audio") else "(无音频)"
    return f"硬件 H.264 录像已开始 ({r.get('res','1920x1080')} {br//1000000}Mbps {mode_s}{aud_s}，环灯柔和常亮指示中)"


def video_stop():
    if not is_camera_hal_running():
        try:
            if os.path.exists(RECORDING_FLAG):
                os.unlink(RECORDING_FLAG)
        except Exception:
            pass
        return "相机引擎未运行"
    try:
        r = camd_cmd("video_stop", timeout=15.0)
    except Exception as e:
        return f"停止录像异常: {e}"
    trigger_led_event("ok", 0.8)
    if not r.get("ok"):
        return f"停止录像失败: {r.get('error', r)}"
    if r.get("was_recording") is False:
        return "当前未在录像"
    fp = r.get("file", "")
    sz = int(r.get("bytes", 0) or 0)
    dur = int(r.get("duration_ms", 0) or 0) / 1000.0
    stop_ms = int(r.get("stop_ms", 0) or 0)
    return f"录像已保存！{fp} ({sz/1024/1024:.2f} MB, {dur:.1f}s, 停录耗时 {stop_ms}ms)"


def ensure_meow_token(cfg):
    mc = cfg.setdefault("meow", {})
    tok = str(mc.get("token", "")).strip()
    if len(tok) < 24 or not all(33 <= ord(c) <= 126 for c in tok):
        tok = secrets.token_hex(24)
        mc["token"] = tok
        try:
            save_settings(cfg)
        except Exception:
            pass
    try:
        with open(MEOW_TOKEN_FILE, "w", encoding="utf-8") as f:
            f.write(f"MEOW_TOKEN={tok}\n")
            f.write(f"MEOW_BIND={mc.get('bind', '0.0.0.0:8787')}\n")
            f.write(f"MEOW_WORKDIR={mc.get('workdir', '/root')}\n")
            f.write("# Fill MEOW_TOKEN into the Meow Micro Agent Android App\n")
    except Exception:
        pass
    return tok


def apply_meow(cfg):
    ensure_android_groups()
    mc = cfg.get("meow", {})
    subprocess.call("pkill -f '/usr/local/bin/meowmicroagent'", shell=True, stderr=subprocess.DEVNULL)
    time.sleep(0.25)
    if not mc.get("enabled", True):
        return "Meow Micro Agent (:8787) 已关闭"
    if not os.path.exists(MEOW_BIN):
        return "未找到 /usr/local/bin/meowmicroagent"
    tok = ensure_meow_token(cfg)
    bind = (mc.get("bind") or "0.0.0.0:8787").strip()
    workdir = (mc.get("workdir") or "/root").strip()
    if not os.path.isdir(workdir):
        workdir = "/root"
    env = os.environ.copy()
    env["MEOW_TOKEN"] = tok
    env["MEOW_BIND"] = bind
    env["MEOW_WORKDIR"] = workdir
    env["MEOW_CONFIG"] = MEOW_CONFIG_FILE
    if os.path.exists("/etc/ssl/certs/ca-certificates.crt"):
        env["SSL_CERT_FILE"] = "/etc/ssl/certs/ca-certificates.crt"
    api_key = str(mc.get("api_key", "")).strip()
    if api_key:
        env["OPENCODE_API_KEY"] = api_key
    with open("/var/log/meowmicroagent.log", "a", encoding="utf-8") as lf:
        subprocess.Popen(
            [MEOW_BIN],
            cwd=workdir,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=lf,
            stderr=lf,
            start_new_session=True,
            close_fds=True,
        )
    time.sleep(0.6)
    if is_proc_running("/usr/local/bin/meowmicroagent"):
        return f"Meow Micro Agent 已启动 ({bind} | Token已保存至 /sdcard/meow_token.txt)"
    return "Meow Micro Agent 启动异常，请查看 /var/log/meowmicroagent.log"


def apply_key(cfg, key):
    """Apply only the subsystem affected by `key`."""
    save_settings(cfg)
    if key.startswith("wifi."):
        return apply_wifi(cfg)
    if key == "ap.nat_enabled":
        return apply_nat_only(cfg)
    if key.startswith("ap."):
        return apply_ap(cfg)
    if key.startswith("vnc."):
        return apply_vnc(cfg)
    if key.startswith("scrcpy."):
        return apply_scrcpy(cfg)
    if key.startswith("mtp."):
        return apply_mtp(cfg)
    if key.startswith("keys."):
        return apply_keys(cfg)
    if key.startswith("web."):
        return apply_web(cfg)
    if key.startswith("ssh."):
        return apply_ssh(cfg)
    if key.startswith("meow."):
        return apply_meow(cfg)
    if key.startswith("usb."):
        return apply_usb(cfg)
    if key == "system.timezone":
        return apply_timezone(cfg)
    if key == "system.apt_mirror":
        return apply_apt_mirror(cfg)
    if key == "system.zram_enabled":
        return apply_zram(cfg)
    if key == "system.cpu_mode":
        return apply_cpu_mode(cfg)
    if key == "system.auto_time_sync":
        return sync_time() if cfg["system"]["auto_time_sync"] else "已关闭开机自动网络校时"
    if key == "system.camera_hal_autostart":
        return f"开机自启相机 HAL 已设为 {'开启' if cfg['system']['camera_hal_autostart'] else '关闭'}（如需立即启停请使用相机实时开关）"
    if key.startswith("led."):
        return apply_led(cfg)
    if key.startswith("camera."):
        return apply_camera(cfg)
    return f"{key} 已保存"


def apply_all(cfg, boot_mode=False):
    ensure_android_groups()
    ensure_media_shortcuts()
    mount_extsd()
    save_settings(cfg)
    msgs = []
    if boot_mode:
        try:
            open("/run/xiaomo-booting", "w").close()
        except Exception:
            pass
    msgs.append(apply_led(cfg))
    msgs.append(apply_timezone(cfg))
    msgs.append(apply_apt_mirror(cfg))
    msgs.append(apply_zram(cfg))
    msgs.append(apply_cpu_mode(cfg))
    msgs.append(apply_ssh(cfg))
    msgs.append(apply_usb(cfg))
    msgs.append(apply_mtp(cfg))
    msgs.append(apply_keys(cfg))
    msgs.append(apply_scrcpy(cfg))
    msgs.append(apply_wifi(cfg))
    msgs.append(apply_ap(cfg))
    msgs.append(apply_web(cfg))
    msgs.append(apply_meow(cfg))
    msgs.append(apply_vnc(cfg))
    if cfg["system"].get("camera_hal_autostart", False):
        msgs.append(set_camera_hal(True))
    elif not boot_mode and is_camera_hal_running():
        msgs.append("相机 HAL 当前正在运行（保持不变）")
    if boot_mode:
        try:
            os.unlink("/run/xiaomo-booting")
        except Exception:
            pass
        trigger_led_event("ok", 0.8)
    return msgs


def get_live_status():
    cfg = load_settings()
    wlan_ip = subprocess.getoutput("ip -4 addr show wlan0 2>/dev/null | awk '/inet /{print $2}' | head -n1").strip()
    wlan_ssid = subprocess.getoutput("iw dev wlan0 link 2>/dev/null | awk '/SSID:/{$1=\"\"; print substr($0,2)}'").strip()
    ap_up = is_proc_running("hostapd.*xiaomo-ap.conf")
    vnc_up = is_proc_running("Xtigervnc :1")
    ssh_up = is_proc_running("/usr/sbin/sshd")
    web_up = is_proc_running("xiaomo-web.py")
    meow_up = is_proc_running("/usr/local/bin/meowmicroagent")
    meow_tok = ensure_meow_token(cfg)
    mtp_up = is_proc_running("xiaomo-mtpd.py")
    keys_up = is_proc_running("xiaomo-keysd.py")
    cam_up = is_camera_hal_running()
    rec_up = is_recording()
    scrcpy_en = not os.path.exists("/run/xiaomo-scrcpy.disabled")
    zram_up = "zram0" in read_sys("/proc/swaps", "")

    mem_lines = subprocess.getoutput("free -m").splitlines()
    mem_used, mem_tot, mem_avail, swap_tot = "?", "?", "?", "?"
    for ml in mem_lines:
        p = ml.split()
        if p and p[0] == "Mem:" and len(p) >= 7:
            mem_tot, mem_used, mem_avail = p[1], p[2], p[6]
        elif p and p[0] == "Swap:" and len(p) >= 2:
            swap_tot = p[1]

    cap = read_sys("/sys/class/power_supply/battery/capacity")
    volt = read_sys("/sys/class/power_supply/battery/batt_vol")
    btemp = read_sys("/sys/class/power_supply/battery/batt_temp")
    bstat = read_sys("/sys/class/power_supply/battery/status")
    t0 = read_sys("/sys/class/thermal/thermal_zone0/temp")
    btemp_s = f"{int(btemp)/10:.1f}C" if btemp.isdigit() else btemp
    t0_s = f"{int(t0)/1000:.1f}C" if t0.lstrip("-").isdigit() else t0
    hwen = read_sys(LED_BASE + "/hwen").replace("hwen=", "")
    led_state = {"pattern": "off", "desc": "已关闭"}
    if is_proc_running("xiaomo-ledd.py") and os.path.exists("/run/xiaomo-led.state"):
        try:
            led_state = json.loads(open("/run/xiaomo-led.state", "r", encoding="utf-8").read())
        except Exception:
            led_state = {"pattern": cfg["led"]["mode"], "desc": "运行中"}
    leases = open(LEASES_FILE, "r", encoding="utf-8", errors="ignore").read().strip() if os.path.exists(LEASES_FILE) else ""
    usb_now = android_prop("sys.usb.config")
    if not usb_now or usb_now.startswith("ERR:"):
        usb_now = read_sys("/sys/class/android_usb/android0/functions", "") or cfg["usb"].get("mode", "adb")
    ip_fwd = read_sys("/proc/sys/net/ipv4/ip_forward", "0")

    return {
        "cfg": cfg,
        "wlan_ip": wlan_ip,
        "wlan_ssid": wlan_ssid or cfg["wifi"].get("ssid", ""),
        "ap_up": ap_up,
        "nat_active": (ip_fwd == "1"),
        "vnc_up": vnc_up,
        "ssh_up": ssh_up,
        "web_up": web_up,
        "meow_up": meow_up,
        "meow_token": meow_tok,
        "mtp_up": mtp_up,
        "keys_up": keys_up,
        "scrcpy_en": scrcpy_en,
        "cam_up": cam_up,
        "rec_up": rec_up,
        "torch_on": is_torch_on(),
        "zram_up": zram_up,
        "mem": {"used": mem_used, "total": mem_tot, "avail": mem_avail, "swap": swap_tot},
        "battery": {"cap": cap, "volt": volt, "temp": btemp_s, "status": bstat},
        "cpu_temp": t0_s,
        "cpu_online": read_sys("/sys/devices/system/cpu/online", "0"),
        "cpu_freq": read_sys("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq", "0"),
        "led_on": hwen == "1" or is_proc_running("xiaomo-ledd.py"),
        "led_state": led_state,
        "usb_now": usb_now,
        "leases": leases,
        "clock": subprocess.getoutput("date"),
        "storage": subprocess.getoutput("df -h / /sdcard /mnt/extsd 2>/dev/null"),
        "storage_info": get_storage_info(cfg),
    }


def format_status_text(st=None):
    st = st or get_live_status()
    cfg = st["cfg"]
    b = st["battery"]
    m = st["mem"]
    lines = [
        "================ 小默相机 Debian 11 系统状态 ================",
        f"内存/ZRAM : 已用 {m['used']} MiB / 共 {m['total']} MiB (可用 {m['avail']} MiB) | ZRAM {m['swap']} MiB ({'ON' if st['zram_up'] else 'OFF'})",
        f"电池/温度 : {b['cap']}% ({b['status']}), {b['volt']} mV, 电池 {b['temp']}, CPU {st['cpu_temp']}",
        f"系统时间  : {st['clock']} (时区: {cfg['system']['timezone']}, 镜像: {cfg['system']['apt_mirror']})",
        f"Wi-Fi STA : {'启用' if cfg['wifi']['enabled'] else '禁用'} | SSID={st['wlan_ssid'] or '未设置'} | IP={st['wlan_ip'] or '未连接'}",
        f"热点 AP   : {'运行中' if st['ap_up'] else '已停止'} | SSID={cfg['ap']['ssid']} | 192.168.50.1/24 | NAT={'ON' if st['nat_active'] else 'OFF'}",
        f"VNC/scrcpy: VNC={'运行中' if st['vnc_up'] else '已停止'} ({cfg['vnc']['geometry']}) | scrcpy桥接={'启用' if st['scrcpy_en'] else '禁用'} ({cfg['scrcpy']['fps']}fps)",
        f"Web / SSH : Web={'运行中' if st['web_up'] else '已停止'} (:{cfg['web']['port']}) | SSH={'运行中' if st['ssh_up'] else '已停止'} (:22)",
        f"MeowAgent : {'运行中' if st.get('meow_up') else '已停止'} ({cfg.get('meow',{}).get('bind','0.0.0.0:8787')}) | Token={st.get('meow_token','')[:16]}... (/sdcard/meow_token.txt)",
        f"USB / MTP : USB={st['usb_now']} | 原生MTP={'运行中' if st['mtp_up'] else '已停止'} | 实体按键={'运行中' if st['keys_up'] else '已停止'}",
        f"相机/跑马灯: 原生相机引擎={'运行中' if st['cam_up'] else '休眠'}{' [录像中!]' if st['rec_up'] else ''} | 闪光灯={cfg.get('camera',{}).get('flash','auto')} 手电筒={'ON' if st.get('torch_on') else 'OFF'}({cfg.get('camera',{}).get('torch_brightness',60)}%) | RAW={'ON' if cfg.get('camera',{}).get('raw_dng') else 'OFF'} Flat={'ON' if cfg.get('camera',{}).get('video_flat') else 'OFF'} | 跑马灯={st['led_state'].get('pattern','off')}",
        "-------------------------------------------------------------",
        st["storage"],
    ]
    if st["leases"]:
        lines.append("-------------------------------------------------------------")
        lines.append("已连接热点客户端:")
        lines.append(st["leases"])
    return "\n".join(lines)
