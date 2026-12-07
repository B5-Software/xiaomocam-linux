#!/usr/bin/env python3
"""
/usr/local/sbin/xiaomo-keysd.py
1-Button Hardware Key Gesture Daemon for XiaomoCamera (MT6737T).
Reads Linux evdev /dev/input/event* (mtk-kpd: KEY_POWER=116, KEY_VOLUMEDOWN=114).

Default 1-Button Gestures (with Vibrator + AW9120 LED feedback):
  - Single short press (<0.6s):
      * Idle      -> Take Photo (auto-wakes Camera HAL if sleeping)
      * Recording -> Stop Video Recording & save MP4
  - Double press (2x within 0.55s):
      * Idle      -> Start Hardware H.264+AAC Video Recording
      * Recording -> Stop Video Recording
  - Triple press (3x within 0.70s):
      * Toggle Concurrent Hotspot Xiaomo-AP (for quick outdoor phone pairing)
  - Long press (2.0s - 5.2s):
      * Toggle Camera HAL wake / sleep (reclaim ~450 MiB RAM)
  - Extra-long press (>= 5.5s):
      * Safe Shutdown (LED shrink animation + 400ms buzz + sync + poweroff)
"""
import os
import sys
import glob
import time
import fcntl
import struct
import signal
import threading
import subprocess

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc

PID_FILE = "/run/xiaomo-keysd.pid"
VIB_PATH = "/sys/class/timed_output/vibrator/enable"
EV_KEY = 0x01
KEY_VOLUMEDOWN = 114
KEY_POWER = 116
WATCH_KEYS = {KEY_POWER, KEY_VOLUMEDOWN}
# 32-bit Linux struct input_event: timeval (2x uint32), type (u16), code (u16), value (i32)
EV_FMT = "<IIHHi"
EV_SIZE = struct.calcsize(EV_FMT)


def find_kpd_event():
    for name_file in sorted(glob.glob("/sys/class/input/event*/device/name")):
        try:
            name = open(name_file).read().strip()
            if "kpd" in name.lower():
                ev = os.path.basename(os.path.dirname(os.path.dirname(name_file)))
                path = f"/dev/input/{ev}"
                if os.path.exists(path):
                    return path
        except Exception:
            pass
    return "/dev/input/event1"


def buzz(ms=60, count=1, gap=0.11):
    cfg = xc.load_settings()
    if not cfg.get("keys", {}).get("vibrate", True):
        return
    if not os.path.exists(VIB_PATH):
        return

    def _do():
        for i in range(count):
            try:
                with open(VIB_PATH, "w") as f:
                    f.write(str(int(ms)))
            except Exception:
                pass
            if i + 1 < count:
                time.sleep(ms / 1000.0 + gap)

    threading.Thread(target=_do, daemon=True).start()


class KeyController:
    def __init__(self):
        self.lock = threading.RLock()
        self.down_ts = None
        self.shutdown_fired = False
        self.long_buzz_fired = False
        self.click_count = 0
        self.click_timer = None
        self.last_cam_activity = time.monotonic()
        self.busy = False
        self.pending_fn = None

    def _run_action(self, fn):
        with self.lock:
            if self.busy:
                # Queue the latest action instead of silently dropping the user's button press!
                self.pending_fn = fn
                buzz(20, 1)
                return
            self.busy = True

        def _w():
            cur = fn
            while cur is not None:
                try:
                    cur()
                except Exception as e:
                    print(f"[keysd] action error: {e}", flush=True)
                with self.lock:
                    cur = self.pending_fn
                    self.pending_fn = None
                    if cur is None:
                        self.busy = False
                        break

        threading.Thread(target=_w, daemon=True).start()

    def on_key_down(self):
        with self.lock:
            if self.down_ts is not None:
                return
            # CRITICAL: cancel pending multi-click timer on key-down so holding click #2/#3
            # NEVER lets click #1 expire prematurely and split a double/triple click into x1+x1!
            if self.click_timer:
                self.click_timer.cancel()
                self.click_timer = None
            self.down_ts = time.monotonic()
            self.shutdown_fired = False
            self.long_buzz_fired = False

        # Immediate crisp haptic tick so every press is physically felt instantly!
        buzz(25, 1)

        # Watchdog thread for 2.0s tactile cue and >= 5.5s safe shutdown while still held
        down_mark = self.down_ts

        def _hold_watch():
            while True:
                time.sleep(0.12)
                with self.lock:
                    if self.down_ts != down_mark or self.shutdown_fired:
                        return
                    held = time.monotonic() - down_mark
                    if held >= 2.0 and not self.long_buzz_fired:
                        self.long_buzz_fired = True
                        buzz(100, 1)
                    if held >= 5.5:
                        self.shutdown_fired = True
                        break
            self.action_shutdown()

        threading.Thread(target=_hold_watch, daemon=True).start()

    def on_key_up(self):
        with self.lock:
            if self.down_ts is None:
                return
            held = time.monotonic() - self.down_ts
            self.down_ts = None
            if self.shutdown_fired:
                return

            if held >= 2.0:
                # Long press (2.0s - 5.5s): toggle Camera sleep/wake
                if self.click_timer:
                    self.click_timer.cancel()
                    self.click_timer = None
                self.click_count = 0
                self._run_action(self.action_toggle_camera_hal)
                return

            if held < 0.010:
                return  # minimal hardware bounce filter (10ms)

            # While recording, stop immediately on the very first press (zero multi-click wait!)
            if xc.is_recording():
                if self.click_timer:
                    self.click_timer.cancel()
                    self.click_timer = None
                self.click_count = 0
                self._dispatch_clicks(1)
                return

            # Short press: accumulate multi-click (1x=photo, 2x=video, 3x=AP, 5x=AW3648 Torch!)
            self.click_count += 1
            if self.click_timer:
                self.click_timer.cancel()
            if self.click_count >= 5:
                cnt = self.click_count
                self.click_count = 0
                self.click_timer = None
                self._dispatch_clicks(cnt)
            else:
                self.click_timer = threading.Timer(0.48, self._flush_clicks)
                self.click_timer.daemon = True
                self.click_timer.start()

    def _flush_clicks(self):
        with self.lock:
            cnt = self.click_count
            self.click_count = 0
            self.click_timer = None
        if cnt > 0:
            self._dispatch_clicks(cnt)

    def _dispatch_clicks(self, cnt):
        print(f"[keysd] short press x{cnt}", flush=True)
        if cnt == 1:
            self._run_action(self.action_single_click)
        elif cnt == 2:
            self._run_action(self.action_double_click)
        elif cnt == 3:
            self._run_action(self.action_triple_click)
        elif cnt >= 5:
            self._run_action(self.action_toggle_torch)
        else:
            # 4x accidental press: gentle double tick, no unintended action
            buzz(30, 1)

    # -------- Actions --------
    def action_single_click(self):
        if xc.is_recording():
            buzz(150, 1)
            print("[keysd] Stopping video recording...", flush=True)
            res = xc.video_stop()
            print("[keysd] video_stop ->", res, flush=True)
            xc.trigger_led_event("ok", 0.8)
            self.last_cam_activity = time.monotonic()
            return

        buzz(60, 1)
        if not xc.is_camera_hal_running():
            print("[keysd] Auto-waking Camera HAL for photo...", flush=True)
            xc.trigger_led_event("comet", 4.0)
            xc.set_camera_hal(True)
        xc.trigger_led_event("photo", 0.5)
        res = xc.take_photo()
        print("[keysd] take_photo ->", res, flush=True)
        self.last_cam_activity = time.monotonic()

    def action_double_click(self):
        if xc.is_recording():
            buzz(150, 1)
            res = xc.video_stop()
            print("[keysd] video_stop ->", res, flush=True)
            xc.trigger_led_event("ok", 0.8)
            self.last_cam_activity = time.monotonic()
            return

        buzz(60, 2)
        if not xc.is_camera_hal_running():
            print("[keysd] Auto-waking Camera HAL for video...", flush=True)
            xc.trigger_led_event("comet", 4.0)
            xc.set_camera_hal(True)
        res = xc.video_start()
        print("[keysd] video_start ->", res, flush=True)
        self.last_cam_activity = time.monotonic()

    def action_triple_click(self):
        buzz(50, 3)
        cfg = xc.load_settings()
        cfg["ap"]["enabled"] = not cfg["ap"].get("enabled", True)
        res = xc.apply_key(cfg, "ap.enabled")
        print("[keysd] toggle AP ->", res, flush=True)
        xc.trigger_led_event("ok", 0.8)

    def action_toggle_torch(self):
        res = xc.toggle_torch()
        print("[keysd] 5x Quick Torch (AW3648) ->", res, flush=True)
        buzz(70, 2 if xc.is_torch_on() else 1)

    def action_toggle_camera_hal(self):
        buzz(180, 1)
        if xc.is_camera_hal_running():
            if xc.is_recording():
                xc.video_stop()
            res = xc.set_camera_hal(False)
            print("[keysd] Camera HAL OFF ->", res, flush=True)
        else:
            xc.trigger_led_event("comet", 4.0)
            res = xc.set_camera_hal(True)
            print("[keysd] Camera HAL ON ->", res, flush=True)
            self.last_cam_activity = time.monotonic()
        xc.trigger_led_event("ok", 0.7)

    def action_shutdown(self):
        print("[keysd] Extra-long press (>=5.5s): SAFE SHUTDOWN!", flush=True)
        buzz(400, 1)
        xc.trigger_led_event("shutdown", 1.3)
        if xc.is_recording():
            try:
                xc.video_stop()
            except Exception:
                pass
        time.sleep(1.3)
        subprocess.call(["sync"])
        subprocess.call(["/system/bin/setprop", "sys.powerctl", "shutdown"], stderr=subprocess.DEVNULL)
        time.sleep(1.0)
        try:
            open("/proc/sys/kernel/sysrq", "w").write("1")
            open("/proc/sysrq-trigger", "w").write("o")
        except Exception:
            pass

    def sd_hotplug_loop(self):
        """Auto-mount inserted MicroSD card to /mnt/extsd and cleanly unmount when removed."""
        last_dev = None
        while True:
            try:
                dev = xc.find_extsd_dev()
                mounted = os.path.ismount(xc.EXTSD_MOUNT)
                if dev and not mounted:
                    ok, msg = xc.mount_extsd()
                    if ok:
                        print(f"[keysd] {msg}", flush=True)
                        buzz(35, 1)
                elif not dev and last_dev is not None and mounted:
                    xc.umount_extsd(force=True)
                    print("[keysd] External SD card removed, unmounted /mnt/extsd", flush=True)
                last_dev = dev
            except Exception:
                pass
            time.sleep(2.0)

    def auto_sleep_loop(self):
        was_running = False
        while True:
            time.sleep(15)
            try:
                cfg = xc.load_settings()
                timeout = int(cfg.get("keys", {}).get("auto_sleep_sec", 180))
                running_now = xc.is_camera_hal_running()
                if running_now and not was_running:
                    self.last_cam_activity = time.monotonic()
                was_running = running_now
                if timeout > 0 and not cfg["system"].get("camera_hal_autostart", False):
                    if running_now and not xc.is_recording():
                        if time.monotonic() - self.last_cam_activity >= timeout:
                            print(f"[keysd] Camera idle >{timeout}s, auto-sleeping HAL to save RAM", flush=True)
                            xc.set_camera_hal(False)
                            was_running = False
            except Exception:
                pass


def main():
    xc.ensure_android_groups()
    os.makedirs("/run", exist_ok=True)
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()) + "\n")

    ev_path = find_kpd_event()
    print(f"[keysd] Listening on {ev_path} (1-button gesture controller)", flush=True)
    ctrl = KeyController()
    threading.Thread(target=ctrl.auto_sleep_loop, daemon=True).start()
    threading.Thread(target=ctrl.sd_hotplug_loop, daemon=True).start()

    running = [True]

    def on_sig(_s, _f):
        running[0] = False

    signal.signal(signal.SIGTERM, on_sig)
    signal.signal(signal.SIGINT, on_sig)

    fd = None
    try:
        fd = os.open(ev_path, os.O_RDONLY)
        # Grab exclusive access (EVIOCGRAB=0x40044590) so Android PowerManager never sees KEY_POWER & sleeps!
        try:
            fcntl.ioctl(fd, 0x40044590, 1)
        except Exception:
            pass
        while running[0]:
            data = os.read(fd, EV_SIZE)
            if len(data) < EV_SIZE:
                time.sleep(0.05)
                continue
            _sec, _usec, ev_type, code, value = struct.unpack(EV_FMT, data)
            if ev_type == EV_KEY and code in WATCH_KEYS:
                if value == 1:
                    ctrl.on_key_down()
                elif value == 0:
                    ctrl.on_key_up()
    finally:
        if fd is not None:
            try:
                fcntl.ioctl(fd, 0x40044590, 0)
            except Exception:
                pass
            try:
                os.close(fd)
            except Exception:
                pass
        try:
            os.unlink(PID_FILE)
        except Exception:
            pass


if __name__ == "__main__":
    main()
