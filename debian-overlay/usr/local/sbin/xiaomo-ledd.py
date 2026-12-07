#!/usr/bin/env python3
"""
/usr/local/sbin/xiaomo-ledd.py
20-channel AW9120 Marquee Ring LED Animation & Status Indicator Engine for XiaomoCamera.
Low-CPU (~1-2%) diff-cached direct I2C PWM controller with gamma correction.
"""
import os
import sys
import math
import time
import json
import signal
import socket
import fcntl
import struct

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc

LED_BASE = "/sys/devices/soc/11008000.i2c/i2c-1/1-0058/leds/aw9120"
AW3648_BASE = "/sys/bus/i2c/devices/2-0063"
HWEN_PATH = LED_BASE + "/hwen"
REG_PATH = LED_BASE + "/reg"
EVENT_FILE = "/run/xiaomo-led.event"
STATE_FILE = "/run/xiaomo-led.state"
PID_FILE = "/run/xiaomo-ledd.pid"
NUM_LEDS = 12  # Physical XiaomoCamera lens ring uses AW9120 OUT1..OUT12 (0xA0..0xAB)


TORCH_FLAG = "/run/xiaomo-torch.on"


class AW9120Ring:
    def __init__(self):
        self.powered = False
        self.last_pwm = [-1] * NUM_LEDS
        self.last_health_ts = 0.0

    def _wreg(self, reg, val):
        try:
            with open(REG_PATH, "w") as f:
                f.write(f"{reg:02x} {val:04x}\n")
        except Exception:
            pass

    def _aw3648_power(self, on):
        if not os.path.exists(AW3648_BASE):
            return
        # CRITICAL: Never overwrite AW3648 registers or shut down HWEN while
        # the Main Camera Flash / Torch (AW3648) is actively ON!
        if os.path.exists(TORCH_FLAG):
            return
        try:
            with open(AW3648_BASE + "/hwen", "w") as f:
                f.write("1\n" if on else "0\n")
            if on:
                time.sleep(0.02)
                if os.path.exists(TORCH_FLAG):
                    return
                with open(AW3648_BASE + "/reg", "w") as f:
                    f.write("05 00\n")
                with open(AW3648_BASE + "/reg", "w") as f:
                    f.write("01 13\n")
        except Exception:
            pass

    def _hw_is_alive(self):
        """Verify AW3648 5V boost & AW9120 GCR are alive without ever killing AW3648 Torch."""
        try:
            if os.path.exists(AW3648_BASE + "/reg"):
                with open(AW3648_BASE + "/reg", "r") as f:
                    r3648 = f.read(64)
                if "0xEA" in r3648:
                    return False
                # If AW3648 Torch/Flash is actively ON (0x B / 0x1B / 0x F / 0x 9) or TORCH_FLAG is set,
                # the 5V boost rail is ALREADY active — NEVER reset AW3648!
                if not os.path.exists(TORCH_FLAG):
                    boost_ok = any(k in r3648 for k in ("reg 1 = 0x13", "reg 1 = 0x B", "reg 1 = 0x1B", "reg 1 = 0x F", "reg 1 = 0x 9"))
                    if not boost_ok:
                        return False
            with open(REG_PATH, "r") as f:
                r9120 = f.read(80)
            if "0x01=0x0001" not in r9120:
                return False
            return True
        except Exception:
            return False

    def ensure_on(self):
        if not os.path.exists(HWEN_PATH):
            return
        now = time.monotonic()
        if self.powered:
            if (now - self.last_health_ts) < 1.0:
                return
            self.last_health_ts = now
            if self._hw_is_alive():
                return
            self.powered = False
        try:
            # 1. Enable AW3648 5V boost power rail (matches kernel aw9120_control_aw3648!)
            self._aw3648_power(True)
            # 2. Power on AW9120 and configure 12-channel direct CMDR PWM mode
            with open(HWEN_PATH, "w") as f:
                f.write("1\n")
            time.sleep(0.03)
            self._wreg(0x01, 0x0000)  # GCR: disable while configuring
            for r in (0x57, 0x58, 0x59, 0x5A, 0x5B):
                self._wreg(r, 0x2222)  # IMAX current (~7mA/ch, crisp visibility)
            self._wreg(0x50, 0x0FFF)  # LER1: OUT1..12 enable
            self._wreg(0x51, 0x00FF)  # LER2: OUT13..20 enable
            self._wreg(0x55, 0x0FFF)  # CTRS1: I2C direct PWM mode OUT1..12
            self._wreg(0x56, 0x00FF)  # CTRS2: I2C direct PWM mode OUT13..20
            self._wreg(0x01, 0x0001)  # GCR: LED enable
            self._wreg(0x61, 0xBF00)  # CMDR: clear all LEDs to 0
            self.last_pwm = [-1] * NUM_LEDS
            self.powered = True
            self.last_health_ts = now
        except Exception:
            pass

    def power_off(self):
        if not os.path.exists(HWEN_PATH):
            return
        if self.powered:
            self._wreg(0x61, 0xBF00)  # CMDR: clear all LEDs
            self.last_pwm = [-1] * NUM_LEDS
        try:
            with open(HWEN_PATH, "w") as f:
                f.write("0\n")
        except Exception:
            pass
        self._aw3648_power(False)
        self.powered = False

    def set_frame(self, vals, max_bright=120):
        self.ensure_on()
        if not self.powered:
            return
        mb = max(12, min(255, int(max_bright)))
        for i in range(NUM_LEDS):
            v = vals[i]
            if v <= 0.001:
                pwm = 0
            else:
                if v > 1.0:
                    v = 1.0
                pwm = int(round((v ** 1.8) * mb))
                if pwm == 0 and v > 0.03:
                    pwm = 1
            if pwm != self.last_pwm[i]:
                # AW9120B REG_CMDR (0x61): high byte 0xA0..0xB3 selects LED 0..19, low byte is PWM 0..255!
                self._wreg(0x61, ((0xA0 + i) << 8) | pwm)
                self.last_pwm[i] = pwm


# ---------- Fast Pure-Linux System State Probes (No Subprocess Forks) ----------

def has_ipv4(ifname):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", ifname.encode("ascii")[:15]))
        s.close()
        return True
    except Exception:
        return False


def has_established_port(port_num):
    hex_port = f":{port_num:04X}"
    for p in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(p, "r") as f:
                next(f, None)
                for line in f:
                    cols = line.split()
                    if len(cols) >= 4 and cols[3] == "01" and cols[1].endswith(hex_port):
                        return True
        except Exception:
            pass
    return False


def proc_exists_substr(substr):
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                cmd = open(f"/proc/{pid}/cmdline", "rb").read()
                if substr in cmd:
                    return True
            except Exception:
                pass
    except Exception:
        pass
    return False


def read_battery():
    cap = 100
    status = "Unknown"
    try:
        cap = int(open("/sys/class/power_supply/battery/capacity").read().strip())
    except Exception:
        pass
    try:
        status = open("/sys/class/power_supply/battery/status").read().strip()
    except Exception:
        pass
    return cap, status


def detect_auto_state(cfg):
    cap, bstat = read_battery()
    if cap <= 15 and bstat != "Charging":
        return "error", f"低电量警告 ({cap}%)"
    if os.path.exists("/run/xiaomo-recording"):
        return "record", "正在录像"
    if os.path.exists("/run/xiaomo-booting"):
        return "boot", "系统启动中"

    wlan_ok = has_ipv4("wlan0")
    if cfg["wifi"].get("enabled", True) and cfg["wifi"].get("ssid") and not wlan_ok:
        return "comet", "正在连接 Wi-Fi"

    ap_up = proc_exists_substr(b"xiaomo-ap.conf")
    if not wlan_ok and ap_up:
        return "radar", "热点配网待机 (Xiaomo-AP)"

    if proc_exists_substr(b"MoXHttpServer") or proc_exists_substr(b"org.join.ws"):
        return "camera", "相机 HAL 就绪"

    if has_established_port(5901) or os.path.exists("/run/xiaomo-scrcpy.active") or proc_exists_substr(b"xiaomo-scrcpy"):
        return "dual", "远程桌面活跃 (VNC/scrcpy)"

    if bstat == "Charging":
        return "battery", f"充电中 ({cap}%)"

    if cfg.get("led", {}).get("idle_off", False):
        return "off", "待机省电熄灭"
    return "breathe", f"正常运行待机 (电量 {cap}%)"


# ---------- 20-LED Circular Ring Pattern Generators ----------

def frame_comet(t, speed=14.0, tail=6, scale=1.0):
    head = (t * speed) % NUM_LEDS
    vals = [0.0] * NUM_LEDS
    for i in range(NUM_LEDS):
        d = (head - i) % NUM_LEDS
        if d < tail:
            vals[i] = ((1.0 - d / tail) ** 1.4) * scale
    return vals


def frame_dual(t, speed=8.0, tail=5, scale=0.85):
    h1 = (t * speed) % NUM_LEDS
    h2 = (h1 + NUM_LEDS / 2.0) % NUM_LEDS
    vals = [0.0] * NUM_LEDS
    for i in range(NUM_LEDS):
        d1 = (h1 - i) % NUM_LEDS
        d2 = (h2 - i) % NUM_LEDS
        v = 0.0
        if d1 < tail:
            v = max(v, (1.0 - d1 / tail) ** 1.5)
        if d2 < tail:
            v = max(v, (1.0 - d2 / tail) ** 1.5)
        vals[i] = v * scale
    return vals


def frame_radar(t):
    # Pendulum arc sweeping smoothly left <-> right across the ring
    center = (math.sin(t * 2.6) * 0.5 + 0.5) * (NUM_LEDS - 1)
    vals = [0.0] * NUM_LEDS
    for i in range(NUM_LEDS):
        d = abs(i - center)
        if d < 3.5:
            vals[i] = (1.0 - d / 3.5) ** 1.5
    return vals


def frame_wave(t):
    return [(math.sin(t * 4.5 - i * (2.0 * math.pi / NUM_LEDS) * 2.0) * 0.5 + 0.5) * 0.9 for i in range(NUM_LEDS)]


def frame_breathe(t, scale=0.45):
    v = (0.5 - 0.5 * math.cos(t * 1.6)) * scale
    return [v] * NUM_LEDS


def frame_battery(t):
    cap, bstat = read_battery()
    lit = max(1, min(NUM_LEDS, int(round(cap / 100.0 * NUM_LEDS))))
    pulse = 0.25 + 0.75 * (0.5 - 0.5 * math.cos(t * 4.0))
    vals = [0.0] * NUM_LEDS
    for i in range(lit):
        if i == lit - 1 and bstat == "Charging" and cap < 100:
            vals[i] = pulse
        else:
            vals[i] = 0.55
    return vals


def frame_record(t):
    # Steady soft constant glow during video recording (zero flicker / zero exposure interference!)
    return [0.28] * NUM_LEDS


def frame_camera(t):
    # Subtle halo + crisp single scanning dot every 2s
    vals = [0.16] * NUM_LEDS
    head = (t * 10.0) % NUM_LEDS
    for i in range(NUM_LEDS):
        d = (head - i) % NUM_LEDS
        if d < 2.2:
            vals[i] = max(vals[i], 1.0 - d / 2.2)
    return vals


def frame_photo(t):
    # Crisp double shutter flash within 0.45s
    if t < 0.12 or (0.20 <= t < 0.32):
        return [1.0] * NUM_LEDS
    return [0.0] * NUM_LEDS


def frame_ok(t):
    # Two symmetrical arcs converging from bottom to top in 0.7s
    p = min(1.0, t / 0.65)
    reach = int(round(p * (NUM_LEDS // 2)))
    vals = [0.0] * NUM_LEDS
    for k in range(reach + 1):
        vals[k % NUM_LEDS] = 0.9 * (1.0 - 0.5 * max(0.0, p - 0.7) / 0.3)
        vals[(NUM_LEDS - 1 - k) % NUM_LEDS] = vals[k % NUM_LEDS]
    return vals


def frame_error(t):
    # Urgent triple flash + pause
    c = t % 1.4
    if c < 0.12 or (0.22 <= c < 0.34) or (0.44 <= c < 0.56):
        return [1.0] * NUM_LEDS
    return [0.0] * NUM_LEDS


def frame_shutdown(t):
    # Shrinking ring extinguishing to 0
    rem = max(0, NUM_LEDS - int(t * 22))
    vals = [0.0] * NUM_LEDS
    for i in range(rem):
        vals[i] = 0.8
    return vals


def render_pattern(name, t):
    if name == "boot":
        return frame_comet(t, speed=22.0, tail=7, scale=1.0)
    if name == "comet":
        return frame_comet(t, speed=13.0, tail=5, scale=0.9)
    if name == "dual":
        return frame_dual(t, speed=7.5, tail=5, scale=0.8)
    if name == "radar":
        return frame_radar(t)
    if name == "wave":
        return frame_wave(t)
    if name == "breathe":
        return frame_breathe(t, scale=0.45)
    if name == "battery":
        return frame_battery(t)
    if name == "record":
        return frame_record(t)
    if name == "camera":
        return frame_camera(t)
    if name == "photo":
        return frame_photo(t)
    if name == "ok":
        return frame_ok(t)
    if name == "error":
        return frame_error(t)
    if name == "shutdown":
        return frame_shutdown(t)
    if name == "solid":
        return [1.0] * NUM_LEDS
    return [0.0] * NUM_LEDS


def main():
    os.makedirs("/run", exist_ok=True)
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()) + "\n")

    ring = AW9120Ring()
    running = [True]

    def on_sig(_sig, _frm):
        running[0] = False

    signal.signal(signal.SIGTERM, on_sig)
    signal.signal(signal.SIGINT, on_sig)

    last_poll = 0.0
    cfg = xc.load_settings()
    cur_pattern = "breathe"
    cur_desc = "初始化"
    event_pattern = None
    event_start = 0.0
    event_end = 0.0
    t0 = time.monotonic()

    try:
        while running[0]:
            now = time.monotonic()

            # Check for instant one-shot event trigger
            if os.path.exists(EVENT_FILE):
                try:
                    ev = json.loads(open(EVENT_FILE, "r", encoding="utf-8").read())
                    os.unlink(EVENT_FILE)
                    ep = ev.get("event")
                    dur = float(ev.get("duration", 0.8))
                    if ep:
                        event_pattern = ep
                        event_start = now
                        event_end = now + dur
                except Exception:
                    try:
                        os.unlink(EVENT_FILE)
                    except Exception:
                        pass

            # Instant check for active video recording (overrides ANY manual mode immediately!)
            rec_now = os.path.exists("/run/xiaomo-recording") or os.path.exists("/sdcard/DCIM/Camera/videorecorder.mp4.tmp")

            # Refresh config + auto state every 1.2s (or immediately on recording start/stop!)
            if now - last_poll >= 1.2 or (rec_now != (cur_pattern == "record")):
                last_poll = now
                cfg = xc.load_settings()
                led_cfg = cfg.get("led", {})
                if rec_now:
                    cur_pattern = "record"
                    cur_desc = "● 正在录像中 (全环双闪指示)"
                elif not led_cfg.get("enabled", True):
                    cur_pattern = "off"
                    cur_desc = "已禁用 (系统设置关闭)"
                else:
                    mode = led_cfg.get("mode", "auto")
                    if mode == "auto":
                        cur_pattern, cur_desc = detect_auto_state(cfg)
                    elif mode == "off":
                        cur_pattern, cur_desc = "off", "手动关闭"
                    else:
                        cur_pattern, cur_desc = mode, f"手动灯效: {mode}"
                try:
                    with open(STATE_FILE, "w", encoding="utf-8") as sf:
                        json.dump({"pattern": cur_pattern, "desc": cur_desc, "ts": int(time.time())}, sf, ensure_ascii=False)
                except Exception:
                    pass

            # Determine active pattern
            if event_pattern and now < event_end:
                active = event_pattern
                pt = now - event_start
                mb = max(200, int(cfg.get("led", {}).get("brightness", 140)))
            else:
                event_pattern = None
                active = cur_pattern
                pt = now - t0
                mb = int(cfg.get("led", {}).get("brightness", 140))
                if active in ("record", "error"):
                    mb = max(220, mb)

            if active == "off":
                ring.power_off()
                time.sleep(0.25)
            else:
                vals = render_pattern(active, pt)
                ring.set_frame(vals, max_bright=mb)
                time.sleep(0.085)  # ~12 FPS smooth ring animation with minimal I2C overhead
    finally:
        ring.power_off()
        try:
            os.unlink(PID_FILE)
        except Exception:
            pass


if __name__ == "__main__":
    main()
