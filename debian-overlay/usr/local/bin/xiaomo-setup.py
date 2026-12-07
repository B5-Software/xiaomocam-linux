#!/usr/bin/env python3
"""
/usr/local/bin/xiaomo-setup
Unified Interactive CLI & One-Liner System Settings for XiaomoCamera (MT6737T) Debian 11.
Works directly over ADB (`adb shell xiaomo-setup`), SSH, or local terminal!
"""
import os
import sys
import json
import copy
import subprocess

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc


def badge(flag):
    return "[开]" if flag else "[关]"


def ask(prompt, default=None):
    try:
        if default is not None:
            s = input(f"{prompt} [默认: {default}]: ").strip()
            return s if s else str(default)
        return input(f"{prompt}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def pause():
    try:
        input("\n按回车键继续...")
    except (EOFError, KeyboardInterrupt):
        pass


def menu_wifi():
    while True:
        st = xc.get_live_status()
        cfg = st["cfg"]
        w = cfg["wifi"]
        print("\n========== [1] Wi-Fi 客户端 (STA) 设置 ==========")
        print(f"  当前状态: IP={st['wlan_ip'] or '未连接'} | 已连SSID={st['wlan_ssid'] or '无'}")
        print(f"  1. 开机/启用 Wi-Fi STA      {badge(w['enabled'])}")
        print(f"  2. 扫描附近 Wi-Fi 并连接")
        print(f"  3. 手动输入 SSID / 密码并连接 (当前: {w['ssid'] or '未设置'})")
        print(f"  4. 立即断开当前 Wi-Fi (不关开关)")
        print("  0. 返回主菜单")
        c = ask("请选择")
        if c == "0" or not c:
            return
        elif c == "1":
            w["enabled"] = not w["enabled"]
            print(">>", xc.apply_key(cfg, "wifi.enabled"))
        elif c == "2":
            print("正在扫描附近 Wi-Fi ...")
            nets = xc.scan_wifi()
            if not nets:
                print("未扫描到 Wi-Fi，请重试或手动输入。")
                continue
            for idx, n in enumerate(nets[:20], 1):
                print(f"  {idx:2d}. {n['ssid']:<28s} {n['signal']:>4d} dBm  [{n['sec']}]")
            sel = ask("输入序号 (0取消)")
            if sel.isdigit() and 1 <= int(sel) <= min(len(nets), 20):
                chosen = nets[int(sel) - 1]
                psk = ""
                if chosen["sec"] != "OPEN":
                    psk = ask(f"输入 '{chosen['ssid']}' 的密码 (留空则开放)")
                w["enabled"] = True
                w["ssid"] = chosen["ssid"]
                w["psk"] = psk
                print("正在连接 ...")
                print(">>", xc.apply_key(cfg, "wifi.ssid"))
        elif c == "3":
            ssid = ask("Wi-Fi SSID", w["ssid"])
            if not ssid:
                continue
            psk = ask("Wi-Fi 密码 (留空为开放网络)")
            w["enabled"] = True
            w["ssid"] = ssid
            w["psk"] = psk
            print("正在连接 ...")
            print(">>", xc.apply_key(cfg, "wifi.ssid"))
        elif c == "4":
            print(">>", xc.disconnect_wifi())


def menu_ap():
    while True:
        st = xc.get_live_status()
        cfg = st["cfg"]
        ap = cfg["ap"]
        print("\n========== [2] 并发热点与 NAT 中继 (AP) ==========")
        print(f"  实时状态: AP={'运行中' if st['ap_up'] else '已停止'} | 网关 192.168.50.1/24 | NAT={'ON' if st['nat_active'] else 'OFF'}")
        print(f"  1. 并发 AP 热点开关 (p2p0)    {badge(ap['enabled'])}")
        print(f"  2. NAT 转发 STA 网络开关      {badge(ap['nat_enabled'])}")
        print(f"  3. 修改热点名称 (SSID)        [{ap['ssid']}]")
        print(f"  4. 修改热点密码 (>=8位/留空)  [{ap['psk'] or '(开放)'}]")
        print(f"  5. 修改热点信道               [{ap['channel']}] (auto=跟随wlan0, 或 1-11)")
        print(f"  6. 立即重启热点与 NAT")
        print(f"  7. 查看已连接热点的客户端列表")
        print("  0. 返回主菜单")
        c = ask("请选择")
        if c == "0" or not c:
            return
        elif c == "1":
            ap["enabled"] = not ap["enabled"]
            print(">>", xc.apply_key(cfg, "ap.enabled"))
        elif c == "2":
            ap["nat_enabled"] = not ap["nat_enabled"]
            print(">>", xc.apply_key(cfg, "ap.nat_enabled"))
        elif c == "3":
            v = ask("新热点名称", ap["ssid"])
            if v:
                ap["ssid"] = v
                print(">>", xc.apply_key(cfg, "ap.ssid"))
        elif c == "4":
            v = input("新热点密码 (至少8位，直接回车设为开放热点): ").strip()
            try:
                xc.set_val(cfg, "ap.psk", v)
                print(">>", xc.apply_key(cfg, "ap.psk"))
            except Exception as e:
                print("错误:", e)
        elif c == "5":
            v = ask("信道 (auto 或 1-11)", ap["channel"])
            try:
                xc.set_val(cfg, "ap.channel", v)
                print(">>", xc.apply_key(cfg, "ap.channel"))
            except Exception as e:
                print("错误:", e)
        elif c == "6":
            print(">>", xc.apply_ap(cfg))
        elif c == "7":
            print(st["leases"] or "暂无已连接客户端。")
            pause()


def menu_vnc():
    while True:
        st = xc.get_live_status()
        cfg = st["cfg"]
        v = cfg["vnc"]
        sc = cfg["scrcpy"]
        print("\n========== [3] 桌面环境、VNC 与 scrcpy 桥接 ==========")
        print(f"  实时状态: VNC={'运行中 (:5901)' if st['vnc_up'] else '已停止'} | scrcpy桥接={'启用' if st['scrcpy_en'] else '禁用'}")
        print(f"  1. 桌面与 VNC 开关            {badge(v['enabled'])}")
        print(f"  2. 修改桌面分辨率             [{v['geometry']}] (VNC 与 scrcpy 共用)")
        print(f"  3. 修改 VNC 色深              [{v['depth']} bit]")
        print(f"  4. 修改 VNC 连接密码")
        print(f"  5. scrcpy 直连 Debian 桌面    {badge(sc['enabled'])}")
        print(f"  6. scrcpy 推流帧率 (FPS)      [{sc['fps']} fps] (可选: {xc.SCRCPY_FPS_CHOICES})")
        print(f"  7. scrcpy 推流码率            [{sc['bitrate']//1000} kbps]")
        print("  0. 返回主菜单")
        c = ask("请选择")
        if c == "0" or not c:
            return
        elif c == "1":
            v["enabled"] = not v["enabled"]
            print(">>", xc.apply_key(cfg, "vnc.enabled"))
        elif c == "2":
            for i, g in enumerate(xc.VNC_GEOMETRIES, 1):
                print(f"    {i}. {g}")
            sel = ask("选择序号或直接输入 WxH", v["geometry"])
            if sel.isdigit() and 1 <= int(sel) <= len(xc.VNC_GEOMETRIES):
                sel = xc.VNC_GEOMETRIES[int(sel) - 1]
            try:
                xc.set_val(cfg, "vnc.geometry", sel)
                print(">>", xc.apply_key(cfg, "vnc.geometry"))
            except Exception as e:
                print("错误:", e)
        elif c == "3":
            v["depth"] = 24 if v["depth"] == 16 else 16
            print(">>", xc.apply_key(cfg, "vnc.depth"))
        elif c == "4":
            pw = ask("输入新 VNC 密码 (至少6位)")
            try:
                print(">>", xc.set_vnc_password(pw))
            except Exception as e:
                print("错误:", e)
        elif c == "5":
            sc["enabled"] = not sc["enabled"]
            print(">>", xc.apply_key(cfg, "scrcpy.enabled"))
        elif c == "6":
            sel = ask(f"帧率 {xc.SCRCPY_FPS_CHOICES}", sc["fps"])
            try:
                xc.set_val(cfg, "scrcpy.fps", sel)
                print(">>", xc.apply_key(cfg, "scrcpy.fps"))
            except Exception as e:
                print("错误:", e)
        elif c == "7":
            sel = ask(f"码率 bps {xc.SCRCPY_BITRATE_CHOICES}", sc["bitrate"])
            try:
                xc.set_val(cfg, "scrcpy.bitrate", sel)
                print(">>", xc.apply_key(cfg, "scrcpy.bitrate"))
            except Exception as e:
                print("错误:", e)


def menu_remote():
    while True:
        st = xc.get_live_status()
        cfg = st["cfg"]
        print("\n========== [4] USB MTP、Web 门户与 SSH ==========")
        print(f"  1. 纯 Linux 原生 USB MTP      {badge(cfg['mtp']['enabled'])} (当前: {'运行中' if st['mtp_up'] else '停止'}, 直传 /sdcard)")
        print(f"  2. USB 工作模式               [{cfg['usb']['mode']}] (当前: {st['usb_now']} | mtp=MTP+ADB / adb / rndis)")
        print(f"  3. Web 配网与控制台开关       {badge(cfg['web']['enabled'])} (当前: {'运行中' if st['web_up'] else '停止'})")
        print(f"  4. Web 门户监听端口           [{cfg['web']['port']}]")
        print(f"  5. OpenSSH 服务 (:22) 开关    {badge(cfg['ssh']['enabled'])} (当前: {'运行中' if st['ssh_up'] else '停止'})")
        print(f"  6. 修改 Debian root 密码")
        print("  0. 返回主菜单")
        c = ask("请选择")
        if c == "0" or not c:
            return
        elif c == "1":
            cfg["mtp"]["enabled"] = not cfg["mtp"]["enabled"]
            print(">>", xc.apply_key(cfg, "mtp.enabled"))
        elif c == "2":
            print("    1. mtp   (原生 USB MTP 传照片/视频 + ADB 共存, 推荐)")
            print("    2. adb   (仅 USB ADB 调试)")
            print("    3. rndis (USB 共享网卡 192.168.42.129 + ADB)")
            sel = ask("选择序号或模式名", cfg["usb"]["mode"])
            m = {"1": "mtp", "2": "adb", "3": "rndis"}.get(sel, sel)
            try:
                xc.set_val(cfg, "usb.mode", m)
                print(">>", xc.apply_key(cfg, "usb.mode"))
            except Exception as e:
                print("错误:", e)
        elif c == "3":
            cfg["web"]["enabled"] = not cfg["web"]["enabled"]
            print(">>", xc.apply_key(cfg, "web.enabled"))
        elif c == "4":
            p = ask("Web 端口 (1024-65535)", cfg["web"]["port"])
            try:
                xc.set_val(cfg, "web.port", p)
                print(">>", xc.apply_key(cfg, "web.port"))
            except Exception as e:
                print("错误:", e)
        elif c == "5":
            cfg["ssh"]["enabled"] = not cfg["ssh"]["enabled"]
            print(">>", xc.apply_key(cfg, "ssh.enabled"))
        elif c == "6":
            pw = ask("输入新的 root 密码")
            try:
                print(">>", xc.set_root_password(pw))
            except Exception as e:
                print("错误:", e)


def menu_system():
    while True:
        st = xc.get_live_status()
        cfg = st["cfg"]
        s = cfg["system"]
        mlabel = xc.APT_MIRRORS.get(s["apt_mirror"], (s["apt_mirror"], ""))[0]
        print("\n========== [5] 系统、时间、镜像源与 ZRAM ==========")
        print(f"  当前时间: {st['clock']}")
        print(f"  1. 联网自动网络校时开关       {badge(s['auto_time_sync'])}")
        print(f"  2. 立即同步网络时间")
        print(f"  3. 修改系统时区               [{s['timezone']}]")
        print(f"  4. 切换 APT 软件镜像源        [{s['apt_mirror']} - {mlabel}]")
        print(f"  5. 512 MiB ZRAM 交换开关      {badge(s['zram_enabled'])} (当前: {'ON' if st['zram_up'] else 'OFF'})")
        print(f"  6. 运行 apt update 测试源")
        print("  0. 返回主菜单")
        c = ask("请选择")
        if c == "0" or not c:
            return
        elif c == "1":
            s["auto_time_sync"] = not s["auto_time_sync"]
            print(">>", xc.apply_key(cfg, "system.auto_time_sync"))
        elif c == "2":
            print(">>", xc.sync_time())
        elif c == "3":
            for i, tz in enumerate(xc.TIMEZONES, 1):
                print(f"    {i}. {tz}")
            sel = ask("选择序号或输入时区", s["timezone"])
            if sel.isdigit() and 1 <= int(sel) <= len(xc.TIMEZONES):
                sel = xc.TIMEZONES[int(sel) - 1]
            try:
                xc.set_val(cfg, "system.timezone", sel)
                print(">>", xc.apply_key(cfg, "system.timezone"))
            except Exception as e:
                print("错误:", e)
        elif c == "4":
            keys = list(xc.APT_MIRRORS.keys())
            for i, k in enumerate(keys, 1):
                lbl, url = xc.APT_MIRRORS[k]
                print(f"    {i}. {k:<10s} {lbl:<18s} {url}")
            sel = ask("选择镜像源序号或名称", s["apt_mirror"])
            if sel.isdigit() and 1 <= int(sel) <= len(keys):
                sel = keys[int(sel) - 1]
            try:
                xc.set_val(cfg, "system.apt_mirror", sel)
                print(">>", xc.apply_key(cfg, "system.apt_mirror"))
            except Exception as e:
                print("错误:", e)
        elif c == "5":
            s["zram_enabled"] = not s["zram_enabled"]
            print(">>", xc.apply_key(cfg, "system.zram_enabled"))
        elif c == "6":
            subprocess.call(["apt-get", "update"])
            pause()


def menu_hw():
    while True:
        st = xc.get_live_status()
        cfg = st["cfg"]
        s = cfg["system"]
        lc = cfg["led"]
        kc = cfg["keys"]
        print("\n========== [6] 实体按键、录像/拍照与跑马灯动画 ==========")
        print(f"  实体按键: {'运行中' if st['keys_up'] else '停止'} (短按拍/停录 | 双击录像 | 三击热点 | 长按2s相机 | 5.5s关机)")
        print(f"  跑马灯  : {st['led_state'].get('pattern','off')} ({st['led_state'].get('desc','')}) | 亮度: {lc['brightness']}")
        print(f"  相机 HAL: {'运行中' if st['cam_up'] else '关闭(省~450M内存)'}{' [正在录像!]' if st['rec_up'] else ''}")
        print(f"  1. 单实体按键手势开关         {badge(kc['enabled'])}")
        print(f"  2. 按键震动反馈开关           {badge(kc['vibrate'])}")
        print(f"  3. 相机空闲自动休眠秒数       [{kc['auto_sleep_sec']}s] (0=不自动休眠)")
        print(f"  4. 跑马灯状态指示总开关       {badge(lc['enabled'])}")
        print(f"  5. 切换跑马灯灯效模式         [{lc['mode']}] (auto=自动状态指示)")
        print(f"  6. 待机自动熄灭跑马灯省电     {badge(lc['idle_off'])} | 亮度上限: {lc['brightness']}")
        print(f"  7. 在真机上演示全部 8 种跑马灯状态动画")
        print(f"  8. 相机 HAL 切换 [{'关' if st['cam_up'] else '开'}] / 开机自启 {badge(s['camera_hal_autostart'])}")
        print(f"  9. 立即拍照 / 开始或停止录像")
        print("  0. 返回主菜单")
        c = ask("请选择")
        if c == "0" or not c:
            return
        elif c == "1":
            kc["enabled"] = not kc["enabled"]
            print(">>", xc.apply_key(cfg, "keys.enabled"))
        elif c == "2":
            kc["vibrate"] = not kc["vibrate"]
            print(">>", xc.apply_key(cfg, "keys.vibrate"))
        elif c == "3":
            v = ask("空闲自动休眠秒数 (0=不休眠)", kc["auto_sleep_sec"])
            try:
                xc.set_val(cfg, "keys.auto_sleep_sec", v)
                print(">>", xc.apply_key(cfg, "keys.auto_sleep_sec"))
            except Exception as e:
                print("错误:", e)
        elif c == "4":
            lc["enabled"] = not lc["enabled"]
            print(">>", xc.apply_key(cfg, "led.enabled"))
        elif c == "5":
            for i, m in enumerate(xc.LED_MODES, 1):
                print(f"    {i:2d}. {m}")
            sel = ask("选择序号或输入模式名", lc["mode"])
            if sel.isdigit() and 1 <= int(sel) <= len(xc.LED_MODES):
                sel = xc.LED_MODES[int(sel) - 1]
            try:
                xc.set_val(cfg, "led.mode", sel)
                lc["enabled"] = (sel != "off")
                print(">>", xc.apply_key(cfg, "led.mode"))
            except Exception as e:
                print("错误:", e)
        elif c == "6":
            sub = ask("1=翻转待机熄灭, 2=改亮度上限(10-255)", "1")
            if sub == "1":
                lc["idle_off"] = not lc["idle_off"]
                print(">>", xc.apply_key(cfg, "led.idle_off"))
            elif sub == "2":
                v = ask("亮度上限 (10-255)", lc["brightness"])
                try:
                    xc.set_val(cfg, "led.brightness", v)
                    print(">>", xc.apply_key(cfg, "led.brightness"))
                except Exception as e:
                    print("错误:", e)
        elif c == "7":
            subprocess.call(["/usr/local/bin/xiaomo-led", "demo"])
        elif c == "8":
            sub = ask("1=立即开关相机HAL, 2=切换开机自启相机HAL", "1")
            if sub == "1":
                print(">>", xc.set_camera_hal(not st["cam_up"]))
            elif sub == "2":
                s["camera_hal_autostart"] = not s["camera_hal_autostart"]
                print(">>", xc.apply_key(cfg, "system.camera_hal_autostart"))
        elif c == "9":
            sub = ask("1=立即拍照, 2=开始录像, 3=停止录像", "1")
            if sub == "1":
                print(">>", xc.take_photo())
            elif sub == "2":
                print(">>", xc.video_start())
            elif sub == "3":
                print(">>", xc.video_stop())


def show_all_settings(cfg):
    print("\n================ 全部可配置系统选项 ================")
    for key, typ, choices, label in xc.SCHEMA:
        val = xc.get_val(cfg, key)
        if key.endswith(".psk") and val:
            disp = f"'{val}' (len={len(val)})"
        else:
            disp = str(val)
        extra = f"  可选: {choices}" if choices else ""
        print(f"  {key:<28s} = {disp:<16s} # {label}{extra}")
    print(f"\n配置文件: {xc.SETTINGS_PATH}")


def interactive_main():
    while True:
        st = xc.get_live_status()
        cfg = st["cfg"]
        m = st["mem"]
        b = st["battery"]
        print("\n============================================================")
        print("      小默相机 (MT6737T) Debian 11 统一系统设置 (CLI/ADB)")
        print("============================================================")
        print(f" 内存: {m['used']}/{m['total']}MiB (可用{m['avail']}M) | 电量: {b['cap']}% {b['volt']}mV | CPU: {st['cpu_temp']}")
        print(f" STA : {st['wlan_ip'] or '未连接'} ({st['wlan_ssid'] or '-'}) | AP: {badge(st['ap_up'])} NAT:{badge(st['nat_active'])}")
        print(f" VNC : {badge(st['vnc_up'])} ({cfg['vnc']['geometry']}) | Web: {badge(st['web_up'])} (:{cfg['web']['port']}) | SSH: {badge(st['ssh_up'])} | 相机: {badge(st['cam_up'])}")
        print("------------------------------------------------------------")
        print(f"  1. Wi-Fi 客户端 (STA)         {badge(cfg['wifi']['enabled'])}  {st['wlan_ip'] or '未连接'}")
        print(f"  2. 并发热点与 NAT 中继 (AP)   {badge(cfg['ap']['enabled'])}  {cfg['ap']['ssid']} / NAT:{badge(cfg['ap']['nat_enabled'])}")
        print(f"  3. 桌面 VNC 与 scrcpy 桥接    VNC:{badge(cfg['vnc']['enabled'])} scrcpy:{badge(cfg['scrcpy']['enabled'])} ({cfg['vnc']['geometry']})")
        print(f"  4. USB MTP、Web 门户与 SSH    MTP:{badge(cfg['mtp']['enabled'])} Web:{badge(cfg['web']['enabled'])} SSH:{badge(cfg['ssh']['enabled'])}")
        print(f"  5. 系统时间、中国源与 ZRAM    源:{cfg['system']['apt_mirror']} ZRAM:{badge(cfg['system']['zram_enabled'])}")
        print(f"  6. 单键手势、录像与跑马灯     按键:{badge(cfg['keys']['enabled'])} 灯:{cfg['led']['mode']} 相机:{badge(st['cam_up'])}")
        print("  7. 查看完整系统状态 & 全部配置项")
        print("  8. 重新应用全部配置 / 恢复默认设置")
        print("  0. 退出")
        print("------------------------------------------------------------")
        c = ask("请输入选项编号")
        if c == "0":
            print("已退出系统设置。")
            return
        elif c == "1":
            menu_wifi()
        elif c == "2":
            menu_ap()
        elif c == "3":
            menu_vnc()
        elif c == "4":
            menu_remote()
        elif c == "5":
            menu_system()
        elif c == "6":
            menu_hw()
        elif c == "7":
            print("\n" + xc.format_status_text(st))
            show_all_settings(cfg)
            pause()
        elif c == "8":
            sub = ask("1=立即应用全部配置, 2=恢复默认设置并应用, 0=取消", "1")
            if sub == "1":
                for line in xc.apply_all(cfg):
                    print(" >>", line)
                pause()
            elif sub == "2":
                new_cfg = copy.deepcopy(xc.DEFAULT_SETTINGS)
                new_cfg["wifi"] = cfg["wifi"]  # preserve user Wi-Fi credentials
                xc.save_settings(new_cfg)
                for line in xc.apply_all(new_cfg):
                    print(" >>", line)
                pause()


def print_help():
    print("""xiaomo-setup - 小默相机统一系统设置 (支持交互菜单 + ADB 单行命令)

用法:
  adb shell xiaomo-setup                       # 打开交互式 CLI 系统设置菜单
  adb shell xiaomo-setup status                # 查看完整系统与服务状态
  adb shell xiaomo-setup show                  # 列出所有可配置选项及当前值
  adb shell xiaomo-setup get <key>             # 读取单项配置 (如 ap.nat_enabled)
  adb shell xiaomo-setup set <key> <value>     # 修改配置并立即生效 (如 set vnc.enabled 0)
  adb shell xiaomo-setup toggle <key>          # 翻转开关项并立即生效 (如 toggle ap.enabled)
  adb shell xiaomo-setup wifi scan             # 扫描附近 Wi-Fi
  adb shell xiaomo-setup wifi connect SSID [PSK] # 连接并保存 Wi-Fi
  adb shell xiaomo-setup wifi off              # 停用并断开 Wi-Fi STA
  adb shell xiaomo-setup ap on|off|restart     # 启停/重启并发热点
  adb shell xiaomo-setup nat on|off            # 开关热点 NAT 转发 STA 网络
  adb shell xiaomo-setup vnc on|off            # 开关 JWM + TigerVNC 桌面
  adb shell xiaomo-setup mirror <tuna|aliyun|ustc|tencent|huawei|official>
  adb shell xiaomo-setup cam on|off|photo      # 按需开关相机 HAL 或拍照
  adb shell xiaomo-setup time-sync             # 立即网络校时
  adb shell xiaomo-setup apply                 # 应用全部已保存配置
  adb shell xiaomo-setup reset                 # 恢复默认配置 (保留 Wi-Fi 密码)
""")


def main():
    xc.ensure_android_groups()
    args = sys.argv[1:]
    if not args:
        interactive_main()
        return

    cmd = args[0].lower()
    cfg = xc.load_settings()

    if cmd in ("-h", "--help", "help"):
        print_help()
    elif cmd == "status":
        print(xc.format_status_text())
    elif cmd == "show":
        show_all_settings(cfg)
    elif cmd == "json":
        print(json.dumps(cfg, indent=2, ensure_ascii=False))
    elif cmd == "get" and len(args) >= 2:
        print(xc.get_val(cfg, args[1]))
    elif cmd == "set" and len(args) >= 3:
        val = xc.set_val(cfg, args[1], args[2])
        msg = xc.apply_key(cfg, args[1])
        print(f"{args[1]} = {val} -> {msg}")
    elif cmd == "toggle" and len(args) >= 2:
        cur = xc.get_val(cfg, args[1])
        if not isinstance(cur, bool):
            print(f"错误: {args[1]} 不是布尔开关项", file=sys.stderr)
            sys.exit(1)
        val = xc.set_val(cfg, args[1], not cur)
        msg = xc.apply_key(cfg, args[1])
        print(f"{args[1]} = {val} -> {msg}")
    elif cmd == "wifi":
        sub = args[1] if len(args) >= 2 else "status"
        if sub == "scan":
            for i, n in enumerate(xc.scan_wifi(), 1):
                print(f"{i:2d}. {n['ssid']:<30s} {n['signal']:>4d} dBm  [{n['sec']}]")
        elif sub == "connect" and len(args) >= 3:
            cfg["wifi"]["enabled"] = True
            cfg["wifi"]["ssid"] = args[2]
            cfg["wifi"]["psk"] = args[3] if len(args) >= 4 else ""
            print(xc.apply_key(cfg, "wifi.ssid"))
        elif sub == "off":
            cfg["wifi"]["enabled"] = False
            print(xc.apply_key(cfg, "wifi.enabled"))
        elif sub == "on":
            cfg["wifi"]["enabled"] = True
            print(xc.apply_key(cfg, "wifi.enabled"))
        else:
            st = xc.get_live_status()
            print(f"Wi-Fi STA: enabled={cfg['wifi']['enabled']}, ssid={st['wlan_ssid']}, ip={st['wlan_ip'] or '未连接'}")
    elif cmd == "ap":
        sub = args[1] if len(args) >= 2 else "status"
        if sub == "on":
            cfg["ap"]["enabled"] = True
            print(xc.apply_key(cfg, "ap.enabled"))
        elif sub == "off":
            cfg["ap"]["enabled"] = False
            print(xc.apply_key(cfg, "ap.enabled"))
        elif sub == "restart":
            cfg["ap"]["enabled"] = True
            print(xc.apply_ap(cfg))
        else:
            print(subprocess.getoutput("/usr/local/sbin/xiaomo-ap.sh status"))
    elif cmd == "nat" and len(args) >= 2:
        xc.set_val(cfg, "ap.nat_enabled", args[1])
        print(xc.apply_key(cfg, "ap.nat_enabled"))
    elif cmd == "vnc" and len(args) >= 2:
        if args[1] in ("on", "start"):
            cfg["vnc"]["enabled"] = True
            if len(args) >= 3:
                xc.set_val(cfg, "vnc.geometry", args[2])
            print(xc.apply_key(cfg, "vnc.enabled"))
        elif args[1] in ("off", "stop"):
            cfg["vnc"]["enabled"] = False
            print(xc.apply_key(cfg, "vnc.enabled"))
        else:
            st = xc.get_live_status()
            print(f"VNC: {'RUNNING' if st['vnc_up'] else 'STOPPED'} ({cfg['vnc']['geometry']}x{cfg['vnc']['depth']})")
    elif cmd == "mirror" and len(args) >= 2:
        xc.set_val(cfg, "system.apt_mirror", args[1])
        print(xc.apply_key(cfg, "system.apt_mirror"))
    elif cmd == "cam" and len(args) >= 2:
        if args[1] == "on":
            print(xc.set_camera_hal(True))
        elif args[1] == "off":
            print(xc.set_camera_hal(False))
        elif args[1] == "photo":
            print(xc.take_photo())
    elif cmd == "video" and len(args) >= 2:
        if args[1] in ("start", "on"):
            print(xc.video_start())
        elif args[1] in ("stop", "off"):
            print(xc.video_stop())
    elif cmd == "mtp" and len(args) >= 2:
        xc.set_val(cfg, "mtp.enabled", args[1])
        print(xc.apply_key(cfg, "mtp.enabled"))
    elif cmd == "keys" and len(args) >= 2:
        xc.set_val(cfg, "keys.enabled", args[1])
        print(xc.apply_key(cfg, "keys.enabled"))
    elif cmd == "scrcpy" and len(args) >= 2:
        xc.set_val(cfg, "scrcpy.enabled", args[1])
        print(xc.apply_key(cfg, "scrcpy.enabled"))
    elif cmd == "time-sync":
        print(xc.sync_time())
    elif cmd == "apply":
        for line in xc.apply_all(cfg, boot_mode=False):
            print(" >>", line)
    elif cmd == "boot":
        for line in xc.apply_all(cfg, boot_mode=True):
            print("[xiaomo-boot]", line)
    elif cmd == "reset":
        new_cfg = copy.deepcopy(xc.DEFAULT_SETTINGS)
        new_cfg["wifi"] = cfg["wifi"]
        xc.save_settings(new_cfg)
        for line in xc.apply_all(new_cfg):
            print(" >>", line)
    else:
        print(f"未知命令: {' '.join(args)}\n")
        print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
