#!/usr/bin/env python3
"""
/usr/local/bin/xiaomo-settings
Unified Floating GUI "System Settings" App for JWM Desktop (Python3 Tkinter).
All features are configurable toggles/options backed by /usr/local/lib/xiaomo_cfg.py.
"""
import sys
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc


class SettingsApp(tk.Tk):
    def __init__(self):
        xc.ensure_android_groups()
        super().__init__()
        self.title("小默统一系统设置 (Xiaomo Settings)")
        self.geometry("680x500")
        self.configure(bg="#22262e")

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background="#22262e")
        style.configure("TLabelframe", background="#22262e", foreground="#9ecbff", font=("WenQuanYi Micro Hei", 10, "bold"))
        style.configure("TLabelframe.Label", background="#22262e", foreground="#9ecbff")
        style.configure("TLabel", background="#22262e", foreground="#e6edf3", font=("WenQuanYi Micro Hei", 10))
        style.configure("TNotebook", background="#22262e")
        style.configure("TNotebook.Tab", padding=[10, 6], font=("WenQuanYi Micro Hei", 10))
        style.configure("TCheckbutton", background="#22262e", foreground="#e6edf3", font=("WenQuanYi Micro Hei", 10))

        self.status_var = tk.StringVar(value="就绪 | 全部选项与 CLI (adb shell xiaomo-setup) 和 Web 实时同步")
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=(8, 2))

        self.tab_wifi = ttk.Frame(nb)
        self.tab_ap = ttk.Frame(nb)
        self.tab_srv = ttk.Frame(nb)
        self.tab_sys = ttk.Frame(nb)
        self.tab_hw = ttk.Frame(nb)

        nb.add(self.tab_wifi, text="Wi-Fi (STA)")
        nb.add(self.tab_ap, text="热点与中继")
        nb.add(self.tab_srv, text="桌面与服务")
        nb.add(self.tab_sys, text="系统与源")
        nb.add(self.tab_hw, text="硬件与状态")

        self._build_wifi_tab()
        self._build_ap_tab()
        self._build_srv_tab()
        self._build_sys_tab()
        self._build_hw_tab()

        bar = tk.Label(self, textvariable=self.status_var, anchor="w", bg="#161a21", fg="#7ee787", padx=8, pady=5, font=("WenQuanYi Micro Hei", 9))
        bar.pack(fill="x", side="bottom")

        self.refresh_all()

    def _run_bg(self, fn, msg="处理中..."):
        self.status_var.set(msg)

        def worker():
            try:
                res = fn()
                self.after(0, lambda: self.status_var.set(str(res or "完成")))
                self.after(0, self.refresh_all)
            except Exception as e:
                self.after(0, lambda: self.status_var.set(f"错误: {e}"))
                self.after(0, lambda: messagebox.showerror("错误", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    # ---------- Tab 1: Wi-Fi STA ----------
    def _build_wifi_tab(self):
        top = ttk.Frame(self.tab_wifi)
        top.pack(fill="x", padx=10, pady=8)
        self.v_wifi_en = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="启用 Wi-Fi (STA)", variable=self.v_wifi_en, command=self.toggle_wifi_en).pack(side="left")
        self.sta_ip_lbl = ttk.Label(top, text="STA: 查询中...")
        self.sta_ip_lbl.pack(side="left", padx=12)
        ttk.Button(top, text="断开", command=lambda: self._run_bg(xc.disconnect_wifi, "断开 Wi-Fi...")).pack(side="right", padx=3)
        ttk.Button(top, text="扫描附近 Wi-Fi", command=self.scan_wifi).pack(side="right", padx=3)

        cols = ("ssid", "signal", "sec")
        self.wifi_tree = ttk.Treeview(self.tab_wifi, columns=cols, show="headings", height=10)
        self.wifi_tree.heading("ssid", text="Wi-Fi 名称 (SSID)")
        self.wifi_tree.heading("signal", text="信号 (dBm)")
        self.wifi_tree.heading("sec", text="加密")
        self.wifi_tree.column("ssid", width=360)
        self.wifi_tree.column("signal", width=100, anchor="center")
        self.wifi_tree.column("sec", width=100, anchor="center")
        self.wifi_tree.pack(fill="both", expand=True, padx=10, pady=4)
        self.wifi_tree.bind("<<TreeviewSelect>>", self.on_select_wifi)

        frm = ttk.Frame(self.tab_wifi)
        frm.pack(fill="x", padx=10, pady=8)
        ttk.Label(frm, text="SSID:").grid(row=0, column=0, sticky="w", padx=4)
        self.e_ssid = ttk.Entry(frm, width=22)
        self.e_ssid.grid(row=0, column=1, padx=4)
        ttk.Label(frm, text="密码:").grid(row=0, column=2, sticky="w", padx=4)
        self.e_psk = ttk.Entry(frm, width=20, show="*")
        self.e_psk.grid(row=0, column=3, padx=4)
        ttk.Button(frm, text="连接并保存", command=self.connect_wifi).grid(row=0, column=4, padx=6)

    def toggle_wifi_en(self):
        en = self.v_wifi_en.get()

        def task():
            cfg = xc.load_settings()
            cfg["wifi"]["enabled"] = en
            return xc.apply_key(cfg, "wifi.enabled")

        self._run_bg(task, "正在更新 Wi-Fi STA 开关...")

    def on_select_wifi(self, _evt):
        sel = self.wifi_tree.selection()
        if sel:
            vals = self.wifi_tree.item(sel[0], "values")
            if vals:
                self.e_ssid.delete(0, "end")
                self.e_ssid.insert(0, vals[0])
                self.e_psk.focus_set()

    def scan_wifi(self):
        def task():
            rows = xc.scan_wifi()

            def upd():
                for i in self.wifi_tree.get_children():
                    self.wifi_tree.delete(i)
                for r in rows:
                    self.wifi_tree.insert("", "end", values=(r["ssid"], r["signal"], r["sec"]))

            self.after(0, upd)
            return f"扫描完成：发现 {len(rows)} 个 Wi-Fi"

        self._run_bg(task, "正在扫描附近 Wi-Fi...")

    def connect_wifi(self):
        ssid = self.e_ssid.get().strip()
        psk = self.e_psk.get()
        if not ssid:
            messagebox.showwarning("提示", "请输入或选择一个 Wi-Fi 名称")
            return

        def task():
            cfg = xc.load_settings()
            cfg["wifi"]["enabled"] = True
            cfg["wifi"]["ssid"] = ssid
            cfg["wifi"]["psk"] = psk
            return xc.apply_key(cfg, "wifi.ssid")

        self._run_bg(task, f"正在连接 Wi-Fi: {ssid} ...")

    # ---------- Tab 2: AP + NAT ----------
    def _build_ap_tab(self):
        frm = ttk.Frame(self.tab_ap)
        frm.pack(fill="x", padx=12, pady=10)
        self.v_ap_en = tk.BooleanVar(value=True)
        self.v_nat_en = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text="启用并发 AP 热点 (p2p0，网关 192.168.50.1/24)", variable=self.v_ap_en).grid(row=0, column=0, columnspan=4, sticky="w", pady=4)
        ttk.Checkbutton(frm, text="启用 NAT 转发（连入热点的设备共享 wlan0 上网）", variable=self.v_nat_en).grid(row=1, column=0, columnspan=4, sticky="w", pady=4)

        ttk.Label(frm, text="热点名称:").grid(row=2, column=0, sticky="w", pady=6)
        self.e_ap_ssid = ttk.Entry(frm, width=22)
        self.e_ap_ssid.grid(row=2, column=1, padx=6, pady=6)
        ttk.Label(frm, text="密码(>=8位/空):").grid(row=2, column=2, sticky="w", pady=6)
        self.e_ap_psk = ttk.Entry(frm, width=18)
        self.e_ap_psk.grid(row=2, column=3, padx=6, pady=6)

        ttk.Label(frm, text="信道:").grid(row=3, column=0, sticky="w", pady=4)
        self.cb_ap_ch = ttk.Combobox(frm, values=xc.AP_CHANNELS, width=10, state="readonly")
        self.cb_ap_ch.grid(row=3, column=1, sticky="w", padx=6, pady=4)
        ttk.Button(frm, text="保存并应用热点/NAT", command=self.save_ap).grid(row=3, column=2, columnspan=2, sticky="e", padx=6)

        ttk.Label(self.tab_ap, text="AP 状态与已连接客户端:").pack(anchor="w", padx=12, pady=(8, 2))
        self.ap_txt = tk.Text(self.tab_ap, height=11, bg="#12161c", fg="#d0d7de", font=("Monospace", 9))
        self.ap_txt.pack(fill="both", expand=True, padx=12, pady=(0, 8))

    def save_ap(self):
        def task():
            cfg = xc.load_settings()
            cfg["ap"]["enabled"] = self.v_ap_en.get()
            cfg["ap"]["nat_enabled"] = self.v_nat_en.get()
            xc.set_val(cfg, "ap.ssid", self.e_ap_ssid.get().strip() or "Xiaomo-AP")
            xc.set_val(cfg, "ap.psk", self.e_ap_psk.get().strip())
            xc.set_val(cfg, "ap.channel", self.cb_ap_ch.get() or "auto")
            return xc.apply_ap(cfg)

        self._run_bg(task, "正在应用 AP/NAT 设置...")

    # ---------- Tab 3: Desktop & Remote Services ----------
    def _build_srv_tab(self):
        box1 = ttk.LabelFrame(self.tab_srv, text="浮动窗口桌面 (VNC :5901) 与 scrcpy 直连桥接")
        box1.pack(fill="x", padx=12, pady=8)
        self.v_vnc_en = tk.BooleanVar(value=True)
        self.v_scrcpy_en = tk.BooleanVar(value=True)
        ttk.Checkbutton(box1, text="启用 VNC 桌面", variable=self.v_vnc_en).grid(row=0, column=0, columnspan=2, sticky="w", padx=8, pady=4)
        ttk.Checkbutton(box1, text="启用 scrcpy 直连 Debian 桌面", variable=self.v_scrcpy_en).grid(row=0, column=2, columnspan=3, sticky="w", padx=8, pady=4)
        ttk.Label(box1, text="分辨率:").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        self.cb_vnc_geom = ttk.Combobox(box1, values=xc.VNC_GEOMETRIES, width=12, state="readonly")
        self.cb_vnc_geom.grid(row=1, column=1, padx=4, pady=6)
        ttk.Label(box1, text="色深:").grid(row=1, column=2, sticky="w", padx=4, pady=6)
        self.cb_vnc_depth = ttk.Combobox(box1, values=["16", "24"], width=5, state="readonly")
        self.cb_vnc_depth.grid(row=1, column=3, padx=4, pady=6)
        ttk.Label(box1, text="scrcpy FPS:").grid(row=1, column=4, sticky="w", padx=4, pady=6)
        self.cb_scrcpy_fps = ttk.Combobox(box1, values=[str(x) for x in xc.SCRCPY_FPS_CHOICES], width=5, state="readonly")
        self.cb_scrcpy_fps.grid(row=1, column=5, padx=4, pady=6)
        ttk.Button(box1, text="改 VNC 密码", command=self.change_vnc_pw).grid(row=2, column=0, columnspan=2, padx=8, pady=4, sticky="w")
        ttk.Button(box1, text="应用桌面/scrcpy 设置", command=self.save_vnc).grid(row=2, column=3, columnspan=3, padx=8, pady=4, sticky="e")

        box2 = ttk.LabelFrame(self.tab_srv, text="原生 USB MTP / Web 配网门户 / SSH / USB 模式")
        box2.pack(fill="x", padx=12, pady=8)
        self.v_mtp_en = tk.BooleanVar(value=True)
        ttk.Checkbutton(box2, text="启用纯 Linux 原生 USB MTP (插线直接传照片/录像)", variable=self.v_mtp_en, command=self.toggle_mtp).grid(row=0, column=0, columnspan=4, sticky="w", padx=8, pady=4)
        self.v_web_en = tk.BooleanVar(value=True)
        ttk.Checkbutton(box2, text="启用 Web 配网门户", variable=self.v_web_en).grid(row=1, column=0, columnspan=2, sticky="w", padx=8, pady=4)
        ttk.Label(box2, text="端口:").grid(row=1, column=2, sticky="e", padx=4)
        self.e_web_port = ttk.Entry(box2, width=8)
        self.e_web_port.grid(row=1, column=3, sticky="w", padx=4)
        ttk.Button(box2, text="应用 Web", command=self.save_web).grid(row=1, column=4, padx=8)

        self.v_ssh_en = tk.BooleanVar(value=True)
        ttk.Checkbutton(box2, text="启用 OpenSSH (:22)", variable=self.v_ssh_en).grid(row=2, column=0, columnspan=2, sticky="w", padx=8, pady=4)
        ttk.Button(box2, text="修改 root 密码", command=self.change_root_pw).grid(row=2, column=2, columnspan=2, padx=4)
        ttk.Button(box2, text="应用 SSH", command=self.save_ssh).grid(row=2, column=4, padx=8)

        ttk.Label(box2, text="USB 模式:").grid(row=3, column=0, sticky="w", padx=8, pady=6)
        self.cb_usb = ttk.Combobox(box2, values=xc.USB_MODES, width=10, state="readonly")
        self.cb_usb.grid(row=3, column=1, sticky="w", padx=4, pady=6)
        ttk.Label(box2, text="(mtp=MTP+ADB | rndis=USB网卡)").grid(row=3, column=2, columnspan=2, sticky="w")
        ttk.Button(box2, text="切换 USB", command=self.save_usb).grid(row=3, column=4, padx=8)

        box3 = ttk.LabelFrame(self.tab_srv, text="Meow Micro Agent AI 服务 (开机自启 :8787)")
        box3.pack(fill="x", padx=12, pady=6)
        self.v_meow_en = tk.BooleanVar(value=True)
        ttk.Checkbutton(box3, text="启用 Meow Micro Agent", variable=self.v_meow_en).grid(row=0, column=0, sticky="w", padx=8, pady=4)
        ttk.Label(box3, text="监听:").grid(row=0, column=1, sticky="e", padx=4)
        self.e_meow_bind = ttk.Entry(box3, width=16)
        self.e_meow_bind.grid(row=0, column=2, sticky="w", padx=4)
        ttk.Button(box3, text="应用 Meow", command=self.save_meow).grid(row=0, column=3, padx=8)
        ttk.Label(box3, text="MEOW_TOKEN:").grid(row=1, column=0, sticky="w", padx=8, pady=4)
        self.e_meow_tok = ttk.Entry(box3, width=48)
        self.e_meow_tok.grid(row=1, column=1, columnspan=3, sticky="we", padx=4, pady=4)

    def save_meow(self):
        def task():
            cfg = xc.load_settings()
            cfg.setdefault("meow", {})["enabled"] = self.v_meow_en.get()
            cfg["meow"]["bind"] = self.e_meow_bind.get().strip() or "0.0.0.0:8787"
            tok = self.e_meow_tok.get().strip()
            if tok:
                cfg["meow"]["token"] = tok
            return xc.apply_key(cfg, "meow.enabled")

        self._run_bg(task, "正在应用 Meow Micro Agent 设置...")

    def toggle_mtp(self):
        en = self.v_mtp_en.get()

        def task():
            cfg = xc.load_settings()
            cfg["mtp"]["enabled"] = en
            return xc.apply_key(cfg, "mtp.enabled")

        self._run_bg(task, "正在更新原生 USB MTP...")

    def save_vnc(self):
        def task():
            cfg = xc.load_settings()
            cfg["vnc"]["enabled"] = self.v_vnc_en.get()
            xc.set_val(cfg, "vnc.geometry", self.cb_vnc_geom.get())
            xc.set_val(cfg, "vnc.depth", self.cb_vnc_depth.get())
            cfg["scrcpy"]["enabled"] = self.v_scrcpy_en.get()
            xc.set_val(cfg, "scrcpy.fps", self.cb_scrcpy_fps.get() or 18)
            xc.save_settings(cfg)
            m1 = xc.apply_vnc(cfg)
            m2 = xc.apply_scrcpy(cfg)
            return f"{m1} | {m2}"

        self._run_bg(task, "正在应用 VNC 与 scrcpy 设置...")

    def change_vnc_pw(self):
        pw = simpledialog.askstring("修改 VNC 密码", "请输入新 VNC 密码 (至少6位):", show="*")
        if pw:
            self._run_bg(lambda: xc.set_vnc_password(pw), "更新 VNC 密码...")

    def save_web(self):
        def task():
            cfg = xc.load_settings()
            cfg["web"]["enabled"] = self.v_web_en.get()
            xc.set_val(cfg, "web.port", self.e_web_port.get())
            xc.save_settings(cfg)
            return xc.apply_web(cfg)

        self._run_bg(task, "正在应用 Web 门户设置...")

    def save_ssh(self):
        def task():
            cfg = xc.load_settings()
            cfg["ssh"]["enabled"] = self.v_ssh_en.get()
            return xc.apply_key(cfg, "ssh.enabled")

        self._run_bg(task, "正在更新 SSH 服务...")

    def change_root_pw(self):
        pw = simpledialog.askstring("修改 root 密码", "请输入新的 root 密码:", show="*")
        if pw:
            self._run_bg(lambda: xc.set_root_password(pw), "更新 root 密码...")

    def save_usb(self):
        def task():
            cfg = xc.load_settings()
            xc.set_val(cfg, "usb.mode", self.cb_usb.get())
            return xc.apply_key(cfg, "usb.mode")

        self._run_bg(task, "正在切换 USB 模式...")

    # ---------- Tab 4: System, Time & China APT Mirrors ----------
    def _build_sys_tab(self):
        box = ttk.LabelFrame(self.tab_sys, text="系统时间、APT 软件源与内存优化")
        box.pack(fill="x", padx=12, pady=10)

        self.v_auto_time = tk.BooleanVar(value=True)
        ttk.Checkbutton(box, text="开机联网自动同步网络时间 (HTTP Date)", variable=self.v_auto_time).grid(row=0, column=0, columnspan=2, sticky="w", padx=8, pady=6)
        ttk.Button(box, text="立即校时", command=lambda: self._run_bg(xc.sync_time, "正在同步网络时间...")).grid(row=0, column=2, padx=8, pady=6)

        ttk.Label(box, text="系统时区:").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        self.cb_tz = ttk.Combobox(box, values=xc.TIMEZONES, width=20, state="readonly")
        self.cb_tz.grid(row=1, column=1, sticky="w", padx=6, pady=6)

        ttk.Label(box, text="APT 软件镜像源:").grid(row=2, column=0, sticky="w", padx=8, pady=6)
        self.mirror_keys = list(xc.APT_MIRRORS.keys())
        self.mirror_labels = [f"{k} - {xc.APT_MIRRORS[k][0]}" for k in self.mirror_keys]
        self.cb_mirror = ttk.Combobox(box, values=self.mirror_labels, width=28, state="readonly")
        self.cb_mirror.grid(row=2, column=1, sticky="w", padx=6, pady=6)

        self.v_zram = tk.BooleanVar(value=True)
        ttk.Checkbutton(box, text="启用 512 MiB ZRAM 压缩内存交换", variable=self.v_zram).grid(row=3, column=0, columnspan=2, sticky="w", padx=8, pady=6)

        ttk.Button(box, text="保存并应用以上系统设置", command=self.save_sys).grid(row=4, column=0, columnspan=3, pady=10)

        ttk.Label(self.tab_sys, text="提示：也可在电脑 CMD/PowerShell 中运行 `adb shell xiaomo-setup` 打开 CLI 版系统设置。", foreground="#9ecbff").pack(anchor="w", padx=14, pady=6)

    def save_sys(self):
        def task():
            cfg = xc.load_settings()
            cfg["system"]["auto_time_sync"] = self.v_auto_time.get()
            xc.set_val(cfg, "system.timezone", self.cb_tz.get())
            m_idx = self.cb_mirror.current()
            if m_idx >= 0:
                xc.set_val(cfg, "system.apt_mirror", self.mirror_keys[m_idx])
            cfg["system"]["zram_enabled"] = self.v_zram.get()
            xc.save_settings(cfg)
            m1 = xc.apply_timezone(cfg)
            m2 = xc.apply_apt_mirror(cfg)
            m3 = xc.apply_zram(cfg)
            return f"{m2} | {m3}"

        self._run_bg(task, "正在应用系统与源设置...")

    # ---------- Tab 5: Hardware, Marquee LED Animations & Status ----------
    def _build_hw_tab(self):
        led_box = ttk.LabelFrame(self.tab_hw, text="AW9120 12灯珠环形跑马灯状态指示动画")
        led_box.pack(fill="x", padx=10, pady=6)
        r1 = ttk.Frame(led_box)
        r1.pack(fill="x", padx=6, pady=4)
        self.v_led_en = tk.BooleanVar(value=True)
        self.v_led_idle_off = tk.BooleanVar(value=False)
        ttk.Checkbutton(r1, text="启用跑马灯动画", variable=self.v_led_en).pack(side="left", padx=4)
        ttk.Checkbutton(r1, text="待机熄灭省电", variable=self.v_led_idle_off).pack(side="left", padx=8)
        ttk.Label(r1, text="模式:").pack(side="left", padx=(8, 2))
        self.cb_led_mode = ttk.Combobox(r1, values=xc.LED_MODES, width=10, state="readonly")
        self.cb_led_mode.pack(side="left", padx=4)
        ttk.Button(r1, text="应用灯效", command=self.save_led).pack(side="left", padx=4)
        ttk.Button(r1, text="演示全套动画", command=lambda: self._run_bg(lambda: subprocess.getoutput("/usr/local/bin/xiaomo-led demo"), "正在机身上演示 8 种跑马灯状态动画...")).pack(side="right", padx=4)

        r2 = ttk.Frame(led_box)
        r2.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Label(r2, text="亮度上限:").pack(side="left")
        self.led_scale = tk.Scale(r2, from_=10, to=255, orient="horizontal", bg="#22262e", fg="#e6edf3", highlightthickness=0)
        self.led_scale.pack(side="left", fill="x", expand=True, padx=8)

        btns = ttk.Frame(self.tab_hw)
        btns.pack(fill="x", padx=10, pady=3)
        self.v_keys_en = tk.BooleanVar(value=True)
        self.v_keys_vib = tk.BooleanVar(value=True)
        self.v_cam_auto = tk.BooleanVar(value=True)
        ttk.Checkbutton(btns, text="单键手势(拍/录/热点/关机)", variable=self.v_keys_en, command=self.toggle_keys).pack(side="left", padx=3)
        ttk.Checkbutton(btns, text="震动反馈", variable=self.v_keys_vib, command=self.toggle_keys).pack(side="left", padx=3)
        ttk.Checkbutton(btns, text="开机自启原生相机", variable=self.v_cam_auto, command=self.toggle_cam_auto).pack(side="left", padx=3)

        pro = ttk.LabelFrame(self.tab_hw, text="纯 Linux 原生相机 Pro 参数 (13MP JPEG+RAW DNG / 硬件 H.264 Flat+AAC)")
        pro.pack(fill="x", padx=10, pady=3)
        pr1 = ttk.Frame(pro)
        pr1.pack(fill="x", padx=6, pady=3)
        self.v_cam_raw = tk.BooleanVar(value=False)
        self.v_cam_flat = tk.BooleanVar(value=False)
        self.v_cam_aud = tk.BooleanVar(value=True)
        ttk.Checkbutton(pr1, text="10-bit RAW (.dng)", variable=self.v_cam_raw, command=self.save_camera_pro).pack(side="left", padx=4)
        ttk.Checkbutton(pr1, text="Flat/类Log 风格", variable=self.v_cam_flat, command=self.save_camera_pro).pack(side="left", padx=4)
        ttk.Checkbutton(pr1, text="立体声AAC录音", variable=self.v_cam_aud, command=self.save_camera_pro).pack(side="left", padx=4)
        ttk.Label(pr1, text="码率:").pack(side="left", padx=(8, 2))
        self.cb_cam_br = ttk.Combobox(pr1, values=[f"{b//1000000}M" for b in xc.CAM_VIDEO_BITRATES], width=5, state="readonly")
        self.cb_cam_br.pack(side="left", padx=2)
        self.cb_cam_br.bind("<<ComboboxSelected>>", lambda _e: self.save_camera_pro())
        ttk.Label(pr1, text="ISO:").pack(side="left", padx=(6, 2))
        self.cb_cam_iso = ttk.Combobox(pr1, values=xc.CAM_ISOS, width=5, state="readonly")
        self.cb_cam_iso.pack(side="left", padx=2)
        self.cb_cam_iso.bind("<<ComboboxSelected>>", lambda _e: self.save_camera_pro())
        ttk.Label(pr1, text="EV:").pack(side="left", padx=(6, 2))
        self.cb_cam_ev = ttk.Combobox(pr1, values=[str(x) for x in xc.CAM_EVS], width=3, state="readonly")
        self.cb_cam_ev.pack(side="left", padx=2)
        self.cb_cam_ev.bind("<<ComboboxSelected>>", lambda _e: self.save_camera_pro())

        pr2 = ttk.Frame(pro)
        pr2.pack(fill="x", padx=6, pady=(0, 3))
        ttk.Label(pr2, text="主闪光灯(AW3648):").pack(side="left", padx=(4, 2))
        self.cb_cam_flash = ttk.Combobox(pr2, values=["auto", "on", "off", "torch"], width=7, state="readonly")
        self.cb_cam_flash.pack(side="left", padx=2)
        self.cb_cam_flash.bind("<<ComboboxSelected>>", lambda _e: self.save_camera_pro())
        ttk.Label(pr2, text="手电筒亮度%:").pack(side="left", padx=(8, 2))
        self.cb_torch_br = ttk.Combobox(pr2, values=["20", "40", "60", "80", "100"], width=4, state="readonly")
        self.cb_torch_br.pack(side="left", padx=2)
        self.cb_torch_br.bind("<<ComboboxSelected>>", lambda _e: self.save_camera_pro())
        ttk.Label(pr2, text="(按键5连击=手电筒 | 与AW9120跑马灯独立)").pack(side="left", padx=(8, 2))
        ttk.Button(pr2, text="手电筒开关", command=lambda: self._run_bg(xc.toggle_torch, "切换 AW3648 主灯手电筒...")).pack(side="right", padx=4)

        btns2 = ttk.Frame(self.tab_hw)
        btns2.pack(fill="x", padx=10, pady=2)
        ttk.Button(btns2, text="刷新状态", command=self.refresh_all).pack(side="left", padx=2)
        ttk.Button(btns2, text="开相机", command=lambda: self._run_bg(lambda: xc.set_camera_hal(True), "正在唤醒原生相机引擎...")).pack(side="left", padx=2)
        ttk.Button(btns2, text="休眠", command=lambda: self._run_bg(lambda: xc.set_camera_hal(False), "正在休眠原生相机引擎...")).pack(side="left", padx=2)
        ttk.Button(btns2, text="实时取景", command=self.open_preview).pack(side="left", padx=2)
        ttk.Button(btns2, text="拍照", command=lambda: self._run_bg(xc.take_photo, "拍照中...")).pack(side="left", padx=2)
        ttk.Button(btns2, text="开始录像", command=lambda: self._run_bg(xc.video_start, "开始硬件 H.264 录像...")).pack(side="left", padx=2)
        ttk.Button(btns2, text="停止录像", command=lambda: self._run_bg(xc.video_stop, "停止录像并保存 MP4...")).pack(side="left", padx=2)
        ttk.Button(btns2, text="相册", command=self.open_gallery).pack(side="left", padx=2)

        self.hw_txt = tk.Text(self.tab_hw, height=8, bg="#12161c", fg="#d0d7de", font=("Monospace", 9))
        self.hw_txt.pack(fill="both", expand=True, padx=10, pady=(4, 8))

    def save_camera_pro(self):
        def task():
            cfg = xc.load_settings()
            cc = cfg.setdefault("camera", {})
            cc["raw_dng"] = self.v_cam_raw.get()
            cc["video_flat"] = self.v_cam_flat.get()
            cc["video_audio"] = self.v_cam_aud.get()
            br_s = self.cb_cam_br.get().replace("M", "")
            if br_s.isdigit():
                cc["video_bitrate"] = int(br_s) * 1000000
            if self.cb_cam_iso.get() in xc.CAM_ISOS:
                cc["iso"] = self.cb_cam_iso.get()
            try:
                cc["ev"] = int(self.cb_cam_ev.get())
            except Exception:
                pass
            if self.cb_cam_flash.get() in xc.CAM_FLASHES:
                cc["flash"] = self.cb_cam_flash.get()
            try:
                cc["torch_brightness"] = int(self.cb_torch_br.get())
            except Exception:
                pass
            xc.save_settings(cfg)
            return xc.apply_camera(cfg)

        self._run_bg(task, "正在实时同步相机 Pro 参数...")

    def open_preview(self):
        win = tk.Toplevel(self)
        win.title("小默实时取景器 (Native HAL1)")
        win.configure(bg="#12161c")
        lbl = tk.Label(win, text="正在获取实时画面...", bg="#12161c", fg="#9ecbff")
        lbl.pack(padx=8, pady=8)
        alive = [True]

        def refresh():
            if not alive[0]:
                return
            r = xc.capture_preview()
            if r.get("ok"):
                try:
                    img = tk.PhotoImage(file=xc.PREVIEW_PPM)
                    lbl.config(image=img, text="")
                    lbl.image = img
                except Exception as e:
                    lbl.config(text=f"预览解码错误: {e}")
            else:
                lbl.config(text=f"预览不可用: {r.get('error')}")
            if alive[0]:
                win.after(600, refresh)

        def on_close():
            alive[0] = False
            win.destroy()

        win.protocol("WM_DELETE_WINDOW", on_close)
        bar = ttk.Frame(win)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="拍照", command=lambda: self._run_bg(xc.take_photo, "拍照中...")).pack(side="left", padx=4)
        ttk.Button(bar, text="开始录像", command=lambda: self._run_bg(xc.video_start, "开始录像...")).pack(side="left", padx=4)
        ttk.Button(bar, text="停止录像", command=lambda: self._run_bg(xc.video_stop, "停止录像...")).pack(side="left", padx=4)
        win.after(100, refresh)

    def open_gallery(self):
        xc.ensure_media_shortcuts()
        subprocess.Popen(["pcmanfm", "/sdcard/DCIM/Camera"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.status_var.set("已打开相册目录: /sdcard/DCIM/Camera（照片与 MP4 录像都在这里）")

    def toggle_keys(self):
        en = self.v_keys_en.get()
        vib = self.v_keys_vib.get()

        def task():
            cfg = xc.load_settings()
            cfg["keys"]["enabled"] = en
            cfg["keys"]["vibrate"] = vib
            return xc.apply_key(cfg, "keys.enabled")

        self._run_bg(task, "更新单实体按键手势设置...")

    def toggle_cam_auto(self):
        val = self.v_cam_auto.get()

        def task():
            cfg = xc.load_settings()
            cfg["system"]["camera_hal_autostart"] = val
            return xc.apply_key(cfg, "system.camera_hal_autostart")

        self._run_bg(task, "更新相机自启设置...")

    def save_led(self):
        def task():
            cfg = xc.load_settings()
            cfg["led"]["enabled"] = self.v_led_en.get()
            cfg["led"]["idle_off"] = self.v_led_idle_off.get()
            xc.set_val(cfg, "led.mode", self.cb_led_mode.get() or "auto")
            xc.set_val(cfg, "led.brightness", int(self.led_scale.get()))
            return xc.apply_key(cfg, "led.mode")

        self._run_bg(task, "正在应用跑马灯动画设置...")

    def refresh_all(self):
        st = xc.get_live_status()
        cfg = st["cfg"]

        self.v_wifi_en.set(cfg["wifi"]["enabled"])
        if not self.e_ssid.get() and cfg["wifi"]["ssid"]:
            self.e_ssid.insert(0, cfg["wifi"]["ssid"])
        self.sta_ip_lbl.config(text=f"STA: {st['wlan_ip'] or '未连接'} ({st['wlan_ssid'] or '-'})")

        self.v_ap_en.set(cfg["ap"]["enabled"])
        self.v_nat_en.set(cfg["ap"]["nat_enabled"])
        self.e_ap_ssid.delete(0, "end")
        self.e_ap_ssid.insert(0, cfg["ap"]["ssid"])
        self.e_ap_psk.delete(0, "end")
        self.e_ap_psk.insert(0, cfg["ap"]["psk"])
        self.cb_ap_ch.set(cfg["ap"]["channel"])
        ap_info = f"AP: {'运行中' if st['ap_up'] else '已停止'} | 192.168.50.1/24 | NAT={'ON' if st['nat_active'] else 'OFF'}\n\n"
        ap_info += st["leases"] or "暂无已连接客户端"
        self.ap_txt.delete("1.0", "end")
        self.ap_txt.insert("1.0", ap_info)

        self.v_vnc_en.set(cfg["vnc"]["enabled"])
        self.cb_vnc_geom.set(cfg["vnc"]["geometry"])
        self.cb_vnc_depth.set(str(cfg["vnc"]["depth"]))
        self.v_scrcpy_en.set(cfg["scrcpy"]["enabled"])
        self.cb_scrcpy_fps.set(str(cfg["scrcpy"]["fps"]))
        self.v_mtp_en.set(cfg["mtp"]["enabled"])
        self.v_web_en.set(cfg["web"]["enabled"])
        self.e_web_port.delete(0, "end")
        self.e_web_port.insert(0, str(cfg["web"]["port"]))
        self.v_ssh_en.set(cfg["ssh"]["enabled"])
        self.cb_usb.set(cfg["usb"]["mode"])
        mc = cfg.get("meow", {})
        self.v_meow_en.set(mc.get("enabled", True))
        self.e_meow_bind.delete(0, "end")
        self.e_meow_bind.insert(0, mc.get("bind", "0.0.0.0:8787"))
        self.e_meow_tok.delete(0, "end")
        self.e_meow_tok.insert(0, st.get("meow_token", mc.get("token", "")))

        self.v_auto_time.set(cfg["system"]["auto_time_sync"])
        self.cb_tz.set(cfg["system"]["timezone"])
        if cfg["system"]["apt_mirror"] in self.mirror_keys:
            self.cb_mirror.current(self.mirror_keys.index(cfg["system"]["apt_mirror"]))
        self.v_zram.set(cfg["system"]["zram_enabled"])

        self.v_keys_en.set(cfg["keys"]["enabled"])
        self.v_keys_vib.set(cfg["keys"]["vibrate"])
        self.v_cam_auto.set(cfg["system"]["camera_hal_autostart"])
        self.v_led_en.set(cfg["led"]["enabled"])
        self.v_led_idle_off.set(cfg["led"]["idle_off"])
        self.cb_led_mode.set(cfg["led"]["mode"])
        self.led_scale.set(cfg["led"]["brightness"])
        cc = cfg.get("camera", {})
        self.v_cam_raw.set(bool(cc.get("raw_dng", False)))
        self.v_cam_flat.set(bool(cc.get("video_flat", False)))
        self.v_cam_aud.set(bool(cc.get("video_audio", True)))
        self.cb_cam_br.set(f"{int(cc.get('video_bitrate', 20000000)) // 1000000}M")
        self.cb_cam_iso.set(cc.get("iso", "auto"))
        self.cb_cam_ev.set(str(cc.get("ev", 0)))
        self.cb_cam_flash.set(cc.get("flash", "auto"))
        self.cb_torch_br.set(str(cc.get("torch_brightness", 60)))

        self.hw_txt.delete("1.0", "end")
        self.hw_txt.insert("1.0", xc.format_status_text(st))


if __name__ == "__main__":
    SettingsApp().mainloop()
