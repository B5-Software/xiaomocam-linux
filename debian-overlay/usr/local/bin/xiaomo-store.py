#!/usr/bin/env python3
"""
/usr/local/bin/xiaomo-store
Beginner-friendly APT Software Center GUI for XiaomoCamera Debian 11 (Python3 Tkinter).
Features:
  1. Curated lightweight apps (1-click install / remove / launch)
  2. Full Debian repository search (`apt-cache search`)
  3. Installed packages viewer & uninstaller
  4. 1-click `apt update` (China TUNA mirror) + live output log
"""
import os
import sys
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc

# (pkg_name, display_name, category, desc, exec_cmd)
FEATURED_APPS = [
    ("netsurf-gtk", "NetSurf 极速浏览器", "网络", "超轻量图形网页浏览器 (~25 MiB 内存)", "netsurf-gtk"),
    ("dillo", "Dillo 迷你浏览器", "网络", "极简极速网页浏览器 (~8 MiB 内存)", "dillo"),
    ("transmission-gtk", "Transmission 下载器", "网络", "轻量 BT / 磁力链接下载工具", "transmission-gtk"),
    ("filezilla", "FileZilla FTP 客户端", "网络", "图形化 FTP / SFTP 文件传输", "filezilla"),
    ("mousepad", "Mousepad 记事本", "办公与开发", "轻量简洁的文本编辑器（支持中文）", "mousepad"),
    ("geany", "Geany 代码编辑器", "办公与开发", "轻量 IDE，支持 Python/C/Shell 语法高亮", "geany"),
    ("galculator", "Galculator 计算器", "办公与开发", "轻量科学计算器", "galculator"),
    ("xpdf", "Xpdf 阅读器", "办公与开发", "极速低内存 PDF 文档查看器", "xpdf"),
    ("gpicview", "GPicView 看图器", "图片与影音", "极速看图，可直接浏览相机 /sdcard/DCIM 照片", "gpicview /sdcard/DCIM"),
    ("mtpaint", "mtPaint 像素绘图", "图片与影音", "轻量画图与图片裁剪/缩放工具", "mtpaint"),
    ("mpv", "MPV 播放器", "图片与影音", "全能轻量音视频播放器", "mpv --player-operation-mode=pseudo-gui"),
    ("audacious", "Audacious 音乐播放器", "图片与影音", "经典超轻音乐播放器", "audacious"),
    ("scrot", "Scrot 截屏工具", "图片与影音", "命令行/快捷桌面截屏", "lxterminal -e bash -c 'scrot /sdcard/screenshot_%Y%m%d_%H%M%S.png && echo 已保存到/sdcard; read'"),
    ("xarchiver", "Xarchiver 压缩工具", "系统与附件", "图形化 zip / tar.gz / 7z 解压压缩", "xarchiver"),
    ("lxtask", "LXTask 任务管理器", "系统与附件", "图形化查看进程与内存占用", "lxtask"),
    ("sgt-puzzles", "经典益智游戏合集", "休闲游戏", "含扫雷/数独/推箱子/连连看等 30+ 极轻小游戏", "sgt-mines"),
    ("git", "Git 版本控制", "开发工具", "代码克隆与版本管理 CLI", "lxterminal"),
    ("python3-pip", "Python3 Pip", "开发工具", "Python 第三方包管理器", "lxterminal"),
    ("mc", "Midnight Commander", "系统与附件", "经典双栏终端文件管理器", "lxterminal -e mc"),
    ("ncdu", "NCDU 磁盘分析", "系统与附件", "快速找出占空间的文件夹", "lxterminal -e ncdu /"),
]


def get_installed_set():
    out = subprocess.getoutput("dpkg-query -W -f='${Package}\\n' 2>/dev/null")
    return set(l.strip() for l in out.splitlines() if l.strip())


class StoreApp(tk.Tk):
    def __init__(self):
        xc.ensure_android_groups()
        super().__init__()
        self.title("小默软件商店 (APT 软件安装器)")
        self.geometry("760x520")
        self.configure(bg="#1e222a")

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background="#1e222a")
        style.configure("TLabel", background="#1e222a", foreground="#e6edf3", font=("WenQuanYi Micro Hei", 10))
        style.configure("TNotebook", background="#1e222a")
        style.configure("TNotebook.Tab", padding=[10, 6], font=("WenQuanYi Micro Hei", 10))
        style.configure("Treeview", background="#161a21", fieldbackground="#161a21", foreground="#e6edf3", rowheight=24, font=("WenQuanYi Micro Hei", 9))
        style.configure("Treeview.Heading", font=("WenQuanYi Micro Hei", 9, "bold"))

        self.busy = False
        self.installed = get_installed_set()

        # Top toolbar
        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(top, text="APT 软件商店（默认清华中国源，点选即可一键安装/卸载）", foreground="#79c0ff").pack(side="left")
        ttk.Button(top, text="打开应用列表", command=lambda: subprocess.Popen(["/usr/local/bin/xiaomo-apps"])).pack(side="right", padx=3)
        ttk.Button(top, text="清理缓存", command=self.apt_clean).pack(side="right", padx=3)
        ttk.Button(top, text="更新软件源 (apt update)", command=self.apt_update).pack(side="right", padx=3)

        # Notebook tabs
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=4)

        self.tab_feat = ttk.Frame(nb)
        self.tab_search = ttk.Frame(nb)
        self.tab_inst = ttk.Frame(nb)
        nb.add(self.tab_feat, text="精选推荐 (一键安装)")
        nb.add(self.tab_search, text="搜索全部 Debian 软件库")
        nb.add(self.tab_inst, text="已安装软件")

        self._build_featured_tab()
        self._build_search_tab()
        self._build_installed_tab()

        # Live console log at bottom
        log_f = ttk.Frame(self)
        log_f.pack(fill="x", padx=8, pady=(2, 6))
        self.status_lbl = ttk.Label(log_f, text="就绪", foreground="#7ee787")
        self.status_lbl.pack(anchor="w")
        self.log_txt = tk.Text(log_f, height=6, bg="#11141a", fg="#c9d1d9", font=("Monospace", 8))
        self.log_txt.pack(fill="x")

        self.refresh_featured()
        self.refresh_installed()

    def _append_log(self, line):
        def _do():
            self.log_txt.insert("end", line)
            self.log_txt.see("end")
        self.after(0, _do)

    def _run_apt(self, cmd_list, title):
        if self.busy:
            messagebox.showinfo("提示", "当前有安装/更新任务正在执行，请稍候完成。")
            return
        self.busy = True
        self.status_lbl.config(text=f"执行中: {title} ...", foreground="#f2cc60")
        self.log_txt.delete("1.0", "end")
        self._append_log(f"$ {' '.join(cmd_list)}\n")

        def worker():
            rc = -1
            try:
                env = os.environ.copy()
                env["DEBIAN_FRONTEND"] = "noninteractive"
                p = subprocess.Popen(cmd_list, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=env)
                for line in p.stdout:
                    self._append_log(line)
                rc = p.wait()
            except Exception as e:
                self._append_log(f"\nERROR: {e}\n")
            finally:
                self.installed = get_installed_set()
                def _done():
                    self.busy = False
                    if rc == 0:
                        self.status_lbl.config(text=f"完成: {title} (新装应用已自动同步到应用列表)", foreground="#7ee787")
                    else:
                        self.status_lbl.config(text=f"失败 (exit={rc}): {title}（可先点击右上角「更新软件源」）", foreground="#ff7b72")
                    self.refresh_featured()
                    self.refresh_installed()
                self.after(0, _done)

        threading.Thread(target=worker, daemon=True).start()

    def apt_update(self):
        self._run_apt(["apt-get", "update"], "更新 APT 软件源列表")

    def apt_clean(self):
        self._run_apt(["apt-get", "clean"], "清理 APT 下载缓存")

    # ---- Tab 1: Featured Apps ----
    def _build_featured_tab(self):
        cols = ("status", "name", "pkg", "cat", "desc")
        self.feat_tree = ttk.Treeview(self.tab_feat, columns=cols, show="headings", height=10)
        self.feat_tree.heading("status", text="状态")
        self.feat_tree.heading("name", text="软件名称")
        self.feat_tree.heading("pkg", text="包名")
        self.feat_tree.heading("cat", text="分类")
        self.feat_tree.heading("desc", text="简介")
        self.feat_tree.column("status", width=62, anchor="center")
        self.feat_tree.column("name", width=155)
        self.feat_tree.column("pkg", width=120)
        self.feat_tree.column("cat", width=85, anchor="center")
        self.feat_tree.column("desc", width=290)
        self.feat_tree.pack(fill="both", expand=True, padx=6, pady=6)

        bar = ttk.Frame(self.tab_feat)
        bar.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(bar, text="一键安装选中软件", command=self.install_selected_feat).pack(side="left", padx=4)
        ttk.Button(bar, text="打开选中软件", command=self.launch_selected_feat).pack(side="left", padx=4)
        ttk.Button(bar, text="卸载选中软件", command=self.remove_selected_feat).pack(side="right", padx=4)

    def refresh_featured(self):
        for i in self.feat_tree.get_children():
            self.feat_tree.delete(i)
        for pkg, name, cat, desc, _cmd in FEATURED_APPS:
            st = "已安装" if pkg in self.installed else "未安装"
            self.feat_tree.insert("", "end", iid=pkg, values=(st, name, pkg, cat, desc))

    def _get_feat_sel(self):
        sel = self.feat_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先在列表中点击选择一个软件")
            return None
        return sel[0]

    def install_selected_feat(self):
        pkg = self._get_feat_sel()
        if pkg:
            self._run_apt(["apt-get", "install", "-y", "--no-install-recommends", pkg], f"安装 {pkg}")

    def remove_selected_feat(self):
        pkg = self._get_feat_sel()
        if pkg and messagebox.askyesno("确认卸载", f"确定要卸载 {pkg} 吗？"):
            self._run_apt(["apt-get", "remove", "-y", pkg], f"卸载 {pkg}")

    def launch_selected_feat(self):
        pkg = self._get_feat_sel()
        if not pkg:
            return
        if pkg not in self.installed:
            messagebox.showwarning("未安装", f"{pkg} 尚未安装，请先点击「一键安装选中软件」。")
            return
        for p, _n, _c, _d, cmd in FEATURED_APPS:
            if p == pkg:
                subprocess.Popen(cmd, shell=True)
                self.status_lbl.config(text=f"已启动: {cmd}", foreground="#7ee787")
                return

    # ---- Tab 2: Full Debian APT Search ----
    def _build_search_tab(self):
        top = ttk.Frame(self.tab_search)
        top.pack(fill="x", padx=6, pady=6)
        ttk.Label(top, text="关键词:").pack(side="left", padx=4)
        self.e_q = ttk.Entry(top, width=32)
        self.e_q.pack(side="left", padx=4, fill="x", expand=True)
        self.e_q.bind("<Return>", lambda _e: self.do_search())
        ttk.Button(top, text="搜索软件库", command=self.do_search).pack(side="left", padx=4)

        cols = ("status", "pkg", "desc")
        self.srch_tree = ttk.Treeview(self.tab_search, columns=cols, show="headings", height=9)
        self.srch_tree.heading("status", text="状态")
        self.srch_tree.heading("pkg", text="软件包名")
        self.srch_tree.heading("desc", text="描述")
        self.srch_tree.column("status", width=65, anchor="center")
        self.srch_tree.column("pkg", width=200)
        self.srch_tree.column("desc", width=440)
        self.srch_tree.pack(fill="both", expand=True, padx=6, pady=4)

        bar = ttk.Frame(self.tab_search)
        bar.pack(fill="x", padx=6, pady=(0, 6))
        ttk.Button(bar, text="安装选中包", command=lambda: self._srch_act("install")).pack(side="left", padx=4)
        ttk.Button(bar, text="卸载选中包", command=lambda: self._srch_act("remove")).pack(side="right", padx=4)

    def do_search(self):
        q = self.e_q.get().strip()
        if not q:
            return
        self.status_lbl.config(text=f"正在搜索 '{q}' ...", foreground="#f2cc60")

        def worker():
            out = subprocess.getoutput(f"apt-cache search {q!r} 2>/dev/null | head -n 120")
            rows = []
            for line in out.splitlines():
                if " - " in line:
                    p, d = line.split(" - ", 1)
                    p = p.strip()
                    rows.append(("已安装" if p in self.installed else "未安装", p, d.strip()))

            def _upd():
                for i in self.srch_tree.get_children():
                    self.srch_tree.delete(i)
                for r in rows:
                    self.srch_tree.insert("", "end", values=r)
                self.status_lbl.config(text=f"搜索 '{q}' 找到 {len(rows)} 个结果（如为空请先点「更新软件源」）", foreground="#7ee787")

            self.after(0, _upd)

        threading.Thread(target=worker, daemon=True).start()

    def _srch_act(self, mode):
        sel = self.srch_tree.selection()
        if not sel:
            messagebox.showinfo("提示", "请先选择一个软件包")
            return
        pkg = self.srch_tree.item(sel[0], "values")[1]
        if mode == "install":
            self._run_apt(["apt-get", "install", "-y", "--no-install-recommends", pkg], f"安装 {pkg}")
        elif messagebox.askyesno("确认卸载", f"确定要卸载 {pkg} 吗？"):
            self._run_apt(["apt-get", "remove", "-y", pkg], f"卸载 {pkg}")

    # ---- Tab 3: Installed Packages ----
    def _build_installed_tab(self):
        top = ttk.Frame(self.tab_inst)
        top.pack(fill="x", padx=6, pady=6)
        ttk.Label(top, text="过滤已装包:").pack(side="left", padx=4)
        self.e_filt = ttk.Entry(top, width=28)
        self.e_filt.pack(side="left", padx=4)
        self.e_filt.bind("<KeyRelease>", lambda _e: self.refresh_installed())
        ttk.Button(top, text="刷新", command=self.refresh_installed).pack(side="left", padx=4)
        ttk.Button(top, text="卸载选中包", command=self.remove_selected_inst).pack(side="right", padx=4)

        cols = ("pkg", "ver", "desc")
        self.inst_tree = ttk.Treeview(self.tab_inst, columns=cols, show="headings", height=10)
        self.inst_tree.heading("pkg", text="已安装软件包")
        self.inst_tree.heading("ver", text="版本")
        self.inst_tree.heading("desc", text="简介")
        self.inst_tree.column("pkg", width=210)
        self.inst_tree.column("ver", width=150)
        self.inst_tree.column("desc", width=350)
        self.inst_tree.pack(fill="both", expand=True, padx=6, pady=(0, 6))

    def refresh_installed(self):
        flt = self.e_filt.get().strip().lower() if hasattr(self, "e_filt") else ""
        out = subprocess.getoutput("dpkg-query -W -f='${Package}\\t${Version}\\t${binary:Summary}\\n' 2>/dev/null")
        for i in self.inst_tree.get_children():
            self.inst_tree.delete(i)
        for line in out.splitlines():
            parts = line.split("\t", 2)
            if len(parts) < 3:
                continue
            if flt and flt not in parts[0].lower() and flt not in parts[2].lower():
                continue
            self.inst_tree.insert("", "end", values=tuple(parts))

    def remove_selected_inst(self):
        sel = self.inst_tree.selection()
        if not sel:
            return
        pkg = self.inst_tree.item(sel[0], "values")[0]
        if messagebox.askyesno("确认卸载", f"确定要卸载 {pkg} 吗？\n注意：请勿卸载系统核心包。"):
            self._run_apt(["apt-get", "remove", "-y", pkg], f"卸载 {pkg}")


if __name__ == "__main__":
    StoreApp().mainloop()
