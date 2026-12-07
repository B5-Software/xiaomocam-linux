#!/usr/bin/env python3
"""
/usr/local/bin/xiaomo-led
CLI controller for AW9120 Marquee Ring LED animations & live demo.
Works directly over ADB (`adb shell xiaomo-led demo`), SSH, or inside scripts!
"""
import os
import sys
import json
import time

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc

EVENT_FILE = "/run/xiaomo-led.event"
STATE_FILE = "/run/xiaomo-led.state"

PATTERNS = {
    "auto": "自动随系统状态切换（Wi-Fi/热点/充电电量环/VNC/相机/录像/待机）",
    "comet": "单彗星拖尾跑马灯",
    "dual": "双彗星对角对称旋转",
    "radar": "雷达光弧往复扫描",
    "wave": "波浪流水环",
    "breathe": "柔和全环呼吸灯",
    "battery": "20 颗灯珠实时电量进度环",
    "record": "录像心跳脉冲指示",
    "camera": "相机就绪扫描微光环",
    "solid": "常亮环形补光",
    "off": "关闭跑马灯",
}

EVENTS = {
    "photo": (0.45, "拍照快门双闪"),
    "ok": (0.75, "双弧汇合确认"),
    "error": (1.6, "异常/低电三连急闪"),
    "boot": (2.5, "开机高速彗星跑马灯"),
    "shutdown": (1.1, "关机收拢熄灭"),
}


def trigger_event(name, duration=None):
    dur = duration if duration is not None else EVENTS.get(name, (1.2, ""))[0]
    with open(EVENT_FILE, "w", encoding="utf-8") as f:
        json.dump({"event": name, "duration": float(dur)}, f)


def print_help():
    print("xiaomo-led - 小默相机 AW9120 20通道跑马灯动画控制\n")
    print("用法:")
    print("  xiaomo-led status                查看当前跑马灯状态与正在播放的指示灯效")
    print("  xiaomo-led auto                  切回自动状态指示模式")
    print("  xiaomo-led off                   关闭跑马灯")
    print("  xiaomo-led mode <灯效名>         切换常驻灯效:")
    for k, v in PATTERNS.items():
        print(f"      {k:<10s} - {v}")
    print("  xiaomo-led brightness <10-255>   设置全局亮度上限")
    print("  xiaomo-led flash <事件名> [秒]   触发一次性事件动画 (photo/ok/error/boot/shutdown)")
    print("  xiaomo-led demo                  依次在机身上演示全套跑马灯状态动画 (~18秒)")


def main():
    xc.ensure_android_groups()
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print_help()
        return

    cmd = args[0].lower()
    cfg = xc.load_settings()

    if cmd == "status":
        st_txt = "未运行"
        if xc.is_proc_running("xiaomo-ledd.py"):
            try:
                d = json.loads(open(STATE_FILE, "r", encoding="utf-8").read())
                st_txt = f"运行中 | 当前动画: {d.get('pattern')} ({d.get('desc')})"
            except Exception:
                st_txt = "运行中"
        lc = cfg["led"]
        print(f"跑马灯守护: {st_txt}")
        print(f"配置选项  : enabled={lc['enabled']}, mode={lc['mode']}, brightness={lc['brightness']}, idle_off={lc['idle_off']}")
    elif cmd == "auto":
        cfg["led"]["enabled"] = True
        cfg["led"]["mode"] = "auto"
        print(xc.apply_key(cfg, "led.mode"))
    elif cmd == "off":
        cfg["led"]["enabled"] = False
        print(xc.apply_key(cfg, "led.enabled"))
    elif cmd == "mode" and len(args) >= 2:
        m = args[1].lower()
        if m not in PATTERNS:
            print(f"未知灯效: {m}，可选: {', '.join(PATTERNS.keys())}")
            sys.exit(1)
        cfg["led"]["enabled"] = (m != "off")
        cfg["led"]["mode"] = m
        print(xc.apply_key(cfg, "led.mode"))
    elif cmd == "brightness" and len(args) >= 2:
        xc.set_val(cfg, "led.brightness", args[1])
        print(xc.apply_key(cfg, "led.brightness"))
    elif cmd == "flash" and len(args) >= 2:
        ev = args[1].lower()
        dur = float(args[2]) if len(args) >= 3 else None
        if not xc.is_proc_running("xiaomo-ledd.py"):
            cfg["led"]["enabled"] = True
            xc.apply_led(cfg)
            time.sleep(0.3)
        trigger_event(ev, dur)
        print(f"已触发事件灯效: {ev}")
    elif cmd == "demo":
        was_en = cfg["led"]["enabled"]
        if not xc.is_proc_running("xiaomo-ledd.py"):
            cfg["led"]["enabled"] = True
            xc.apply_led(cfg)
            time.sleep(0.4)
        seq = [
            ("boot", 2.2, "1/8 开机启动中 — 高速彗星跑马灯"),
            ("comet", 2.2, "2/8 正在连 Wi-Fi — 单彗星旋转扫描"),
            ("radar", 2.2, "3/8 热点配网待连 — 雷达光弧往复扫描"),
            ("dual", 2.2, "4/8 VNC/桌面活跃 — 双彗星对称旋转"),
            ("battery", 2.4, "5/8 充电电量环 — 20颗灯珠按电量百分比显示"),
            ("record", 2.4, "6/8 正在录像 — 对角心跳脉冲灯"),
            ("photo", 0.9, "7/8 快门拍照 — 全环白闪双拍"),
            ("ok", 1.2, "8/8 操作成功 — 双弧向顶汇合"),
        ]
        print("开始在真机 AW9120 环形跑马灯上演播 8 种状态指示动画：")
        for pat, dur, title in seq:
            print(f"  ▶ {title}")
            trigger_event(pat, dur)
            time.sleep(dur + 0.15)
        if not was_en:
            cfg["led"]["enabled"] = False
            xc.apply_led(cfg)
        print("演示结束，已恢复原有状态指示模式！")
    else:
        print_help()


if __name__ == "__main__":
    main()
