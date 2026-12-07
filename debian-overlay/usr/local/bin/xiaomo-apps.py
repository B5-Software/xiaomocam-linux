#!/usr/bin/env python3
"""
/usr/local/bin/xiaomo-apps
Dynamic Application Launcher / App List for XiaomoCamera Debian 11 JWM Desktop.
Automatically scans all /usr/share/applications/*.desktop entries + built-in Xiaomo tools,
so any GUI app installed via `xiaomo-store` (APT) appears immediately with 1-click launch!
"""
import os
import re
import glob
import subprocess
import tkinter as tk
from tkinter import ttk

BUILTIN_APPS = [
    ("小默统一系统设置", "小默工具", "Wi-Fi / 并发热点NAT / 桌面VNC / scrcpy / MTP / 跑马灯 / 相机设置", "xiaomo-settings", False),
    ("小默软件商店 (APT)", "小默工具", "图形化一键安装与卸载 Debian 软件包", "xiaomo-store", False),
    ("跑马灯全套动画演示", "小默工具", "在机身上连续演播 8 种 AW9120 环形状态灯效", "xiaomo-led demo", True),
    ("CLI 系统设置终端", "小默工具", "打开命令行交互式系统设置菜单", "xiaomo-setup", True),
    ("LXTerminal 终端", "系统与附件", "轻量级 Linux 命令行终端", "lxterminal", False),
    ("PCManFM 文件管理器", "系统与附件", "浏览本地文件与 /sdcard/DCIM 照片录像", "pcmanfm", False),
    ("查看相机照片目录", "小默工具", "直接打开 /sdcard/DCIM 目录", "pcmanfm /sdcard/DCIM", False),
    ("htop 系统监视器", "系统与附件", "实时查看 CPU / 内存 / 进程占用", "htop", True),
]

CAT_MAP = [
    ("Network", "网络"), ("WebBrowser", "网络"),
    ("AudioVideo", "影音与图像"), ("Graphics", "影音与图像"), ("Audio", "影音与图像"), ("Video", "影音与图像"),
    ("Development", "办公与开发"), ("Office", "办公与开发"), ("TextEditor", "办公与开发"),
    ("Game", "休闲游戏"),
    ("System", "系统与附件"), ("Utility", "系统与附件"), ("Settings", "系统与附件"),
]


def parse_desktop_file(path):
    in_entry = False
    kv = {}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("["):
                    in_entry = (s == "[Desktop Entry]")
                    continue
                if in_entry and "=" in s:
                    k, v = s.split("=", 1)
                    kv[k.strip()] = v.strip()
    except Exception:
        return None
    if kv.get("Type") != "Application":
        return None
    if kv.get("NoDisplay", "").lower() == "true" or kv.get("Hidden", "").lower() == "true":
        return None
    cmd = kv.get("Exec", "").strip()
    if not cmd:
        return None
    # Strip desktop field codes (%u, %U, %f, %F, %i, %c, %k)
    cmd = re.sub(r"\s+%[a-zA-Z]", "", cmd).strip()
    name = kv.get("Name[zh_CN]") or kv.get("Name[zh]") or kv.get("Name") or os.path.basename(path)
    comment = kv.get("Comment[zh_CN]") or kv.get("Comment[zh]") or kv.get("Comment") or ""
    cats = kv.get("Categories", "")
    cat_zh = "其他应用"
    for eng, zh in CAT_MAP:
        if eng in cats:
            cat_zh = zh
            break
    term = kv.get("Terminal", "").lower() == "true"
    return (name, cat_zh, comment, cmd, term)


def scan_all_apps():
    apps = list(BUILTIN_APPS)
    seen_cmds = {a[3] for a in apps}
    for d in ("/usr/share/applications", "/usr/local/share/applications", "/root/.local/share/applications"):
        for fp in sorted(glob.glob(os.path.join(d, "*.desktop"))):
            item = parse_desktop_file(fp)
            if item and item[3] not in seen_cmds:
                apps.append(item)
                seen_cmds.add(item[3])
    return apps


class AppLauncher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("小默应用列表 (Applications)")
        self.geometry("680x460")
        self.configure(bg="#1e222a")

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background="#1e222a")
        style.configure("TLabel", background="#1e222a", foreground="#e6edf3", font=("WenQuanYi Micro Hei", 10))
        style.configure("Treeview", background="#161a21", fieldbackground="#161a21", foreground="#e6edf3", rowheight=26, font=("WenQuanYi Micro Hei", 10))
        style.configure("Treeview.Heading", font=("WenQuanYi Micro Hei", 9, "bold"))

        top = ttk.Frame(self)
        top.pack(fill="x", padx=10, pady=8)
        ttk.Label(top, text="搜索应用:").pack(side="left")
        self.e_q = ttk.Entry(top, width=22)
        self.e_q.pack(side="left", padx=6, fill="x", expand=True)
        self.e_q.bind("<KeyRelease>", lambda _e: self.render_list())

        ttk.Label(top, text="分类:").pack(side="left", padx=(6, 2))
        self.cb_cat = ttk.Combobox(top, values=["全部", "小默工具", "网络", "影音与图像", "办公与开发", "系统与附件", "休闲游戏", "其他应用"], width=11, state="readonly")
        self.cb_cat.set("全部")
        self.cb_cat.pack(side="left", padx=4)
        self.cb_cat.bind("<<ComboboxSelected>>", lambda _e: self.render_list())

        ttk.Button(top, text="刷新列表", command=self.reload_apps).pack(side="left", padx=4)
        ttk.Button(top, text="安装新软件", command=lambda: subprocess.Popen(["/usr/local/bin/xiaomo-store"])).pack(side="right", padx=4)

        cols = ("name", "cat", "desc", "cmd")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=13)
        self.tree.heading("name", text="应用名称（双击即可打开）")
        self.tree.heading("cat", text="分类")
        self.tree.heading("desc", text="说明")
        self.tree.heading("cmd", text="启动命令")
        self.tree.column("name", width=185)
        self.tree.column("cat", width=95, anchor="center")
        self.tree.column("desc", width=265)
        self.tree.column("cmd", width=110)
        self.tree.pack(fill="both", expand=True, padx=10, pady=4)
        self.tree.bind("<Double-1>", lambda _e: self.launch_selected())
        self.tree.bind("<Return>", lambda _e: self.launch_selected())

        bot = ttk.Frame(self)
        bot.pack(fill="x", padx=10, pady=(4, 8))
        self.status_lbl = ttk.Label(bot, text="双击列表项或点击右侧按钮即可启动应用", foreground="#7ee787")
        self.status_lbl.pack(side="left")
        ttk.Button(bot, text="立即启动选中应用", command=self.launch_selected).pack(side="right")

        self.all_apps = []
        self.reload_apps()

    def reload_apps(self):
        self.all_apps = scan_all_apps()
        self.render_list()
        self.status_lbl.config(text=f"共发现 {len(self.all_apps)} 个已安装应用（含通过软件商店新装的软件）")

    def render_list(self):
        q = self.e_q.get().strip().lower()
        cat = self.cb_cat.get()
        for i in self.tree.get_children():
            self.tree.delete(i)
        for idx, (name, c, desc, cmd, _term) in enumerate(self.all_apps):
            if cat != "全部" and c != cat:
                continue
            if q and q not in name.lower() and q not in desc.lower() and q not in cmd.lower():
                continue
            self.tree.insert("", "end", iid=str(idx), values=(name, c, desc, cmd))

    def launch_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        name, _c, _d, cmd, term = self.all_apps[idx]
        if term:
            subprocess.Popen(["lxterminal", "-e", "bash", "-c", f"{cmd}; echo; read -p '按回车关闭...'"])
        else:
            subprocess.Popen(cmd, shell=True)
        self.status_lbl.config(text=f"正在启动: {name} ...")


if __name__ == "__main__":
    AppLauncher().mainloop()
