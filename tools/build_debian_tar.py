import os, io, json, tarfile, lzma, gzip, bz2, hashlib, time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_DIR = os.environ.get("XIAOMO_BUILD_DIR", os.path.join(REPO_ROOT, "build"))
OVERLAY = os.path.join(REPO_ROOT, "debian-overlay")
DEB_CACHE = os.path.join(BUILD_DIR, "deb_cache")
OUT_TAR = os.path.join(BUILD_DIR, "debian-armhf.tar.xz")

def should_strip_path(rel):
    """Strip docs, manpages, foreign locales, and static bloat to maximize XZ compression (~120 MiB!)."""
    p = rel.strip("/")
    if not p:
        return False
    for pref in (
        "usr/share/doc/", "usr/share/man/", "usr/share/info/",
        "usr/share/lintian/", "usr/share/linda/", "usr/share/help/",
        "usr/share/gtk-doc/", "usr/share/gnome/help/",
        "usr/share/i18n/charmaps/",
    ):
        if p.startswith(pref):
            return True
    if p.startswith("usr/share/locale/"):
        parts = p.split("/")
        if len(parts) >= 4 and parts[3] not in ("zh_CN", "zh", "en", "en_US", "en_GB", "locale.alias"):
            return True
    if "/__pycache__/" in ("/" + p + "/") or p.endswith(".pyc") or p.endswith(".pyo"):
        return True
    if p.startswith("usr/lib/") and p.endswith(".a"):
        return True
    return False

def parse_ar(raw):
    assert raw[:8] == b"!<arch>\n", "Not an ar archive"
    pos = 8
    members = {}
    while pos + 60 <= len(raw):
        hdr = raw[pos:pos+60]
        name = hdr[:16].decode("ascii", "ignore").strip().rstrip("/")
        size = int(hdr[48:58].decode("ascii").strip())
        pos += 60
        members[name] = raw[pos:pos+size]
        pos += size
        if pos % 2 == 1:
            pos += 1
    return members

def open_inner_tar(name, data):
    if name.endswith(".xz"):
        return tarfile.open(fileobj=io.BytesIO(lzma.decompress(data)), mode="r:")
    elif name.endswith(".gz"):
        return tarfile.open(fileobj=io.BytesIO(gzip.decompress(data)), mode="r:")
    elif name.endswith(".bz2"):
        return tarfile.open(fileobj=io.BytesIO(bz2.decompress(data)), mode="r:")
    else:
        return tarfile.open(fileobj=io.BytesIO(data), mode="r:")

def usrmerge_path(p):
    # Normalize to no leading ./ or /
    p = p.lstrip("./")
    if not p:
        return ""
    for prefix in ("bin/", "sbin/", "lib/"):
        if p.startswith(prefix):
            return "usr/" + p
    if p in ("bin", "sbin", "lib"):
        return "usr/" + p
    return p

# Pre-computed SHA-512 crypt hash for password "xiaomo" (standard $6$ format compatible with glibc)
# Generated via standard SHA-512 crypt or updated cleanly on first boot via `echo root:xiaomo | chpasswd`
PASSWD_CONTENT = """root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
bin:x:2:2:bin:/bin:/usr/sbin/nologin
sys:x:3:3:sys:/dev:/usr/sbin/nologin
sync:x:4:65534:sync:/bin:/bin/sync
games:x:5:60:games:/usr/games:/usr/sbin/nologin
man:x:6:12:man:/var/cache/man:/usr/sbin/nologin
lp:x:7:7:lp:/var/spool/lpd:/usr/sbin/nologin
mail:x:8:8:mail:/var/mail:/usr/sbin/nologin
news:x:9:9:news:/var/spool/news:/usr/sbin/nologin
uucp:x:10:10:uucp:/var/spool/uucp:/usr/sbin/nologin
proxy:x:13:13:proxy:/bin:/usr/sbin/nologin
www-data:x:33:33:www-data:/var/www:/usr/sbin/nologin
backup:x:34:34:backup:/var/backups:/usr/sbin/nologin
list:x:38:38:Mailing List Manager:/var/list:/usr/sbin/nologin
irc:x:39:39:ircd:/run/ircd:/usr/sbin/nologin
gnats:x:41:41:Gnats Bug-Reporting System (admin):/var/lib/gnats:/usr/sbin/nologin
nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin
_apt:x:100:65534::/nonexistent:/usr/sbin/nologin
sshd:x:101:65534::/run/sshd:/usr/sbin/nologin
messagebus:x:102:102::/nonexistent:/usr/sbin/nologin
"""

GROUP_CONTENT = """root:x:0:
daemon:x:1:
bin:x:2:
sys:x:3:
adm:x:4:
tty:x:5:
disk:x:6:
lp:x:7:
mail:x:8:
news:x:9:
uucp:x:10:
man:x:12:
proxy:x:13:
kmem:x:15:
dialout:x:20:
fax:x:21:
voice:x:22:
cdrom:x:24:
floppy:x:25:
tape:x:26:
sudo:x:27:root
audio:x:29:root
dip:x:30:
www-data:x:33:
backup:x:34:
operator:x:37:
list:x:38:
irc:x:39:
src:x:40:
gnats:x:41:
shadow:x:42:
utmp:x:43:
video:x:44:root
sasl:x:45:
plugdev:x:46:root
staff:x:50:
games:x:60:
users:x:100:
nogroup:x:65534:
crontab:x:101:
messagebus:x:102:
ssh:x:103:
aid_input:x:1004:root
aid_audio:x:1005:root
aid_camera:x:1006:root
aid_sdcard_rw:x:1015:root
aid_media_rw:x:1023:root
aid_inet:x:3003:root,_apt,sshd
aid_net_raw:x:3004:root
aid_net_admin:x:3005:root
"""

SHADOW_CONTENT = """root:*:19000:0:99999:7:::
daemon:*:19000:0:99999:7:::
bin:*:19000:0:99999:7:::
sys:*:19000:0:99999:7:::
sync:*:19000:0:99999:7:::
nobody:*:19000:0:99999:7:::
_apt:*:19000:0:99999:7:::
sshd:*:19000:0:99999:7:::
"""

SOURCES_LIST = """deb http://mirrors.tuna.tsinghua.edu.cn/debian/ bullseye main contrib non-free
deb http://mirrors.tuna.tsinghua.edu.cn/debian/ bullseye-updates main contrib non-free
"""

APT_ANDROID_CONF = """APT::Sandbox::User "root";
Acquire::Languages "none";
Acquire::Check-Valid-Until "false";
DPkg::Options {
   "--force-confdef";
   "--force-confold";
};
"""

SSHD_XIAOMO_CONF = """Port 22
PermitRootLogin yes
PasswordAuthentication yes
UsePAM no
PrintMotd yes
"""

RESOLV_CONF = """nameserver 223.5.5.5
nameserver 114.114.114.114
nameserver 8.8.8.8
"""

HOSTS_CONTENT = """127.0.0.1 localhost xiaomo-debian XiaomoCamera
::1 localhost ip6-localhost ip6-loopback
"""

PROFILE_XIAOMO = """export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export TERM=${TERM:-xterm-256color}
export LANG=C.UTF-8
export LC_ALL=C.UTF-8
"""

RC_LOCAL = """#!/bin/bash
# User startup commands inside Debian (system services are configured via /sdcard/xiaomo_settings.json)
exit 0
"""

DEBIAN_FIRSTBOOT_SH = """#!/bin/sh
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C

LOG="/sdcard/debian_boot.log"
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] [debian-firstboot] $*" >> "$LOG"; }

log "Starting native ARM Debian 11 (bullseye armhf) first-boot configuration..."

mkdir -p /run/sshd /var/lib/dpkg/updates /var/lib/dpkg/triggers /var/cache/apt/archives/partial /tmp /var/tmp
chmod 1777 /tmp /var/tmp
chmod 0755 /run/sshd

# 1. Refresh shared library cache
/sbin/ldconfig 2>>"$LOG" || true
log "ldconfig done"

# 2. Prevent invoke-rc.d / policy-rc.d from starting systemd services during dpkg configure
cat << 'EOF' > /usr/sbin/policy-rc.d
#!/bin/sh
exit 101
EOF
chmod 0755 /usr/sbin/policy-rc.d

# 3. Configure all unpacked packages natively on ARM
dpkg --configure -a --force-confdef --force-confold --force-depends >>"$LOG" 2>&1 || true
dpkg --configure -a --force-confdef --force-confold >>"$LOG" 2>&1 || true
rm -f /usr/sbin/policy-rc.d
/sbin/ldconfig 2>>"$LOG" || true
update-alternatives --set iptables /usr/sbin/iptables-legacy >>"$LOG" 2>&1 || true
log "dpkg --configure -a finished"

# 4. Ensure root password (root:xiaomo), timezone, SSH host keys, and VNC password
ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime 2>/dev/null || true
echo "Asia/Shanghai" > /etc/timezone
echo "root:xiaomo" | chpasswd >>"$LOG" 2>&1 || true
mkdir -p /root/.vnc
if command -v vncpasswd >/dev/null 2>&1; then
    printf "xiaomo" | vncpasswd -f > /root/.vnc/passwd 2>>"$LOG" || true
    chmod 0600 /root/.vnc/passwd 2>/dev/null || true
fi
mkdir -p /etc/ssh/sshd_config.d
cat << 'EOF' > /etc/ssh/sshd_config.d/99-xiaomo.conf
Port 22
PermitRootLogin yes
PasswordAuthentication yes
UsePAM no
EOF
if ! grep -q "PermitRootLogin yes" /etc/ssh/sshd_config 2>/dev/null; then
    echo "" >> /etc/ssh/sshd_config
    echo "PermitRootLogin yes" >> /etc/ssh/sshd_config
    echo "PasswordAuthentication yes" >> /etc/ssh/sshd_config
    echo "UsePAM no" >> /etc/ssh/sshd_config
fi
ssh-keygen -A >>"$LOG" 2>&1 || true
log "SSH keys & root:xiaomo configured"

# 5. Mark configured
touch /.debian_configured
log "Debian 11 bullseye armhf first-boot setup COMPLETE!"
"""

DEBIAN_START_SH = """#!/bin/sh
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C

LOG="/sdcard/debian_boot.log"
log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] [debian] $*" >> "$LOG"; }

mkdir -p /run/sshd /run/wpa_supplicant /etc/wpa_supplicant /tmp /var/tmp /var/lib/misc
chmod 1777 /tmp /var/tmp

# 1. Run first-boot dpkg configuration once on real ARM CPU
if [ ! -f /.debian_configured ]; then
    /usr/local/sbin/debian-firstboot.sh
fi

# 2. Ensure fallback DNS exists
if ! grep -q "nameserver" /etc/resolv.conf 2>/dev/null; then
    printf "nameserver 223.5.5.5\\nnameserver 114.114.114.114\\nnameserver 8.8.8.8\\n" > /etc/resolv.conf
fi

# 3. Unified boot orchestrator driven by /sdcard/xiaomo_settings.json (every service is optional!)
/usr/local/bin/xiaomo-setup boot >>"$LOG" 2>&1 || true

# 4. Start cron if available
if [ -x /usr/sbin/cron ] && ! pgrep -x cron >/dev/null 2>&1; then
    /usr/sbin/cron >>"$LOG" 2>&1 || true
fi

# 5. Run user /etc/rc.local
if [ -x /etc/rc.local ]; then
    /etc/rc.local >>"$LOG" 2>&1 &
fi

log "Memory summary (free -m):"
free -m >>"$LOG" 2>&1 || true
"""

XIAOMO_CTL_PY = '''#!/usr/bin/env python3
"""
xiaomo-ctl: Ultra-Low-RAM Hardware Control CLI for XiaomoCamera (MT6737T) on Debian 11 armhf
Default boot: Pure Low-RAM Debian (~50-65 MiB RAM, Android zygote/framework OFF).
On-demand Camera HAL: `xiaomo-ctl camera-mode on|off` dynamically starts/stops MTK Camera ISP HAL!
"""
import sys, os, glob, json, time, subprocess, urllib.request, urllib.parse

HTTP_BASE = "http://127.0.0.1:5965"
LED_BASE = "/sys/devices/soc/11008000.i2c/i2c-1/1-0058/leds/aw9120"
WIFI_CONF = "/sdcard/wifi.conf"
WPA_CONF = "/etc/wpa_supplicant/xiaomo.conf"

def read_sys(path, default="N/A"):
    try:
        return open(path).read().strip()
    except Exception:
        return default

def write_sys(path, val):
    with open(path, "w") as f:
        f.write(str(val))

def android_prop(key, val=None):
    cmd = ["/system/bin/setprop", key, str(val)] if val is not None else ["/system/bin/getprop", key]
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL).decode("utf-8", "ignore").strip()
    except Exception as e:
        return f"ERR: {e}"

def is_camera_hal_running():
    return subprocess.call(["pgrep", "-f", "MoXHttpServer|org.join.ws"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0

def http_call(endpoint, params=None):
    url = HTTP_BASE + endpoint
    if params:
        url += "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            body = r.read().decode("utf-8", "ignore")
            try:
                return json.dumps(json.loads(body), indent=2, ensure_ascii=False)
            except Exception:
                return body
    except Exception as e:
        if not is_camera_hal_running():
            return f"[LOW-RAM MODE] Camera HAL is currently stopped to save ~450 MiB RAM.\\nRun `xiaomo-ctl camera-mode on` first, then retry!"
        return f"[HTTP ERROR] {url}: {e}"

def cmd_status():
    print("=== XiaomoCamera Ultra-Low-RAM Debian Status ===")
    mode = "CAMERA-HAL ON" if is_camera_hal_running() else "LOW-RAM PURE DEBIAN (Android OFF)"
    print(f"Mode    : {mode}")
    print("Memory  :")
    for line in subprocess.getoutput("free -m").splitlines():
        print("  " + line)
    cap = read_sys("/sys/class/power_supply/battery/capacity")
    volt = read_sys("/sys/class/power_supply/battery/batt_vol")
    btemp = read_sys("/sys/class/power_supply/battery/batt_temp")
    stat = read_sys("/sys/class/power_supply/battery/status")
    t0 = read_sys("/sys/class/thermal/thermal_zone0/temp")
    t1 = read_sys("/sys/class/thermal/thermal_zone1/temp")
    btemp_s = f"{int(btemp)/10:.1f}C" if btemp.isdigit() else btemp
    t0_s = f"{int(t0)/1000:.1f}C" if t0.lstrip("-").isdigit() else t0
    t1_s = f"{int(t1)/1000:.1f}C" if t1.lstrip("-").isdigit() else t1
    print(f"Battery : {cap}% ({stat}), {volt} mV, temp={btemp_s}")
    print(f"Thermal : CPU/zone0={t0_s}, zone1={t1_s}")
    hwen = read_sys(LED_BASE + "/hwen").replace("hwen=", "")
    print(f"LED AW9120: enabled={hwen}")
    vnc_up = subprocess.call(["pgrep", "-f", "Xtigervnc :1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    print(f"VNC DE  : {'RUNNING (port 5901, JWM floating)' if vnc_up else 'STOPPED'}")
    print(f"Clock   : {subprocess.getoutput('date')}")
    ip_out = subprocess.getoutput("ip -4 addr show wlan0 2>/dev/null | grep inet").strip()
    print(f"Wi-Fi   : {ip_out or 'NOT CONNECTED'}")
    print("Storage :")
    for line in subprocess.getoutput("df -h / /sdcard 2>/dev/null").splitlines():
        print("  " + line)

def cmd_camera_mode(args):
    if not args or args[0] not in ("on", "off", "status"):
        print("Usage: xiaomo-ctl camera-mode <on|off|status>")
        return
    sub = args[0]
    if sub == "status":
        print("Camera HAL running:", is_camera_hal_running())
        return
    if sub == "on":
        print("Starting on-demand MTK Camera HAL & MoXHttpServer (takes ~15-25s)...")
        android_prop("sys.mox.android_hal", "1")
        for _ in range(30):
            try:
                urllib.request.urlopen(HTTP_BASE + "/getbattery", timeout=2).read()
                print("Camera HAL READY on 127.0.0.1:5965! You can now run `xiaomo-ctl photo/video/flash`.")
                return
            except Exception:
                time.sleep(1)
        print("Started sys.mox.android_hal=1 (still warming up; retry `xiaomo-ctl photo` in a few seconds).")
    else:
        print("Stopping Android Camera HAL to reclaim ~450 MiB RAM...")
        android_prop("sys.mox.android_hal", "0")
        time.sleep(2)
        print(subprocess.getoutput("free -m"))

def cmd_led(args):
    if not args:
        print("Usage: xiaomo-ctl led <on|off|effect N|brightness 0-255>")
        return
    sub = args[0]
    if sub == "off":
        write_sys(LED_BASE + "/hwen", "0"); print("AW9120 LED OFF")
    elif sub == "on":
        write_sys(LED_BASE + "/hwen", "1"); print("AW9120 LED ON")
    elif sub == "effect" and len(args) >= 2:
        write_sys(LED_BASE + "/hwen", "1"); write_sys(LED_BASE + "/effect", args[1]); print(f"AW9120 effect -> {args[1]}")
    elif sub == "brightness" and len(args) >= 2:
        write_sys(LED_BASE + "/hwen", "1"); write_sys(LED_BASE + "/mybrightness", args[1]); print(f"AW9120 brightness -> {args[1]}")
    else:
        print("Usage: xiaomo-ctl led <on|off|effect N|brightness 0-255>")

def cmd_flash(args):
    if not args:
        print("Usage: xiaomo-ctl flash <on|off|level N>"); return
    if args[0] == "on": print(http_call("/takeFlash", {"status": "1"}))
    elif args[0] == "off": print(http_call("/takeFlash", {"status": "0"}))
    elif args[0] == "level" and len(args) >= 2: print(http_call("/takeFlashLevel", {"level": args[1]}))
    else: print("Usage: xiaomo-ctl flash <on|off|level N>")

def cmd_wifi(args):
    if not args:
        print(read_sys(WIFI_CONF, f"{WIFI_CONF} not found"))
        print(subprocess.getoutput("ip -4 addr show wlan0 2>/dev/null"))
        return
    if args[0] == "connect" and len(args) >= 2:
        ssid = args[1]
        psk = args[2] if len(args) >= 3 else ""
        with open(WIFI_CONF, "w") as f:
            f.write(f"# Updated by xiaomo-ctl\\nSSID={ssid}\\nPSK={psk}\\n")
        os.makedirs("/etc/wpa_supplicant", exist_ok=True)
        with open(WPA_CONF, "w") as f:
            f.write("ctrl_interface=/run/wpa_supplicant\\nupdate_config=1\\nnetwork={\\n")
            f.write(f'    ssid="{ssid}"\\n')
            if psk: f.write(f'    psk="{psk}"\\n    key_mgmt=WPA-PSK\\n')
            else: f.write("    key_mgmt=NONE\\n")
            f.write("}\\n")
        os.chmod(WPA_CONF, 0o600)
        if not os.path.exists("/sys/class/net/wlan0") and os.path.exists("/dev/wmtWifi"):
            write_sys("/dev/wmtWifi", "1"); time.sleep(2)
        subprocess.call("pkill -f 'wpa_supplicant.*wlan0'; pkill -f 'dhclient.*wlan0'", shell=True)
        subprocess.call(["ip", "link", "set", "wlan0", "up"])
        subprocess.call(["wpa_supplicant", "-B", "-Dnl80211", "-iwlan0", "-c", WPA_CONF])
        time.sleep(2)
        subprocess.call(["dhclient", "-1", "-v", "wlan0"])
        print(subprocess.getoutput("ip -4 addr show wlan0"))
    else:
        print("Usage: xiaomo-ctl wifi [connect <SSID> [PSK]]")

def cmd_usb(args):
    if not args or args[0] not in ("adb", "rndis", "mtp"):
        print("Usage: xiaomo-ctl usb <adb|rndis|mtp>"); return
    m = {"adb": "adb", "rndis": "rndis,adb", "mtp": "mtp,adb"}[args[0]]
    android_prop("sys.usb.config", m)
    print(f"Switched USB gadget -> {m}")
    if args[0] == "rndis":
        time.sleep(1)
        subprocess.call(["ip", "addr", "flush", "dev", "rndis0"], stderr=subprocess.DEVNULL)
        subprocess.call(["ip", "addr", "add", "192.168.42.129/24", "dev", "rndis0"], stderr=subprocess.DEVNULL)
        subprocess.call(["ip", "link", "set", "rndis0", "up"], stderr=subprocess.DEVNULL)
        print("USB Ethernet rndis0 configured as 192.168.42.129/24 (SSH: ssh root@192.168.42.129)")

def cmd_vnc(args):
    if not args or args[0] not in ("start", "stop", "status"):
        print("Usage: xiaomo-ctl vnc <start [1024x600]|stop|status>"); return
    if args[0] == "status":
        up = subprocess.call(["pgrep", "-f", "Xtigervnc :1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
        print("VNC (:1 / port 5901):", "RUNNING" if up else "STOPPED")
    elif args[0] == "stop":
        subprocess.call(["vncserver", "-kill", ":1"], stderr=subprocess.DEVNULL)
        subprocess.call("rm -f /tmp/.X1-lock /tmp/.X11-unix/X1", shell=True)
        print("VNC stopped. Current RAM:")
        print(subprocess.getoutput("free -m"))
    else:
        geom = args[1] if len(args) >= 2 else "1024x600"
        subprocess.call(["vncserver", "-kill", ":1"], stderr=subprocess.DEVNULL)
        subprocess.call("rm -f /tmp/.X1-lock /tmp/.X11-unix/X1", shell=True)
        env = os.environ.copy(); env["HOME"] = "/root"; env["USER"] = "root"
        subprocess.call(["vncserver", ":1", "-geometry", geom, "-depth", "16", "-localhost", "no"], env=env)
        print(f"VNC + JWM started on :1 (port 5901, {geom}x16, password: xiaomo)")

def cmd_time():
    d = subprocess.getoutput("curl -sI --max-time 8 http://deb.debian.org | grep -i '^Date:' | head -n 1 | sed 's/^[Dd]ate: //;s/\\r//'").strip()
    if d:
        subprocess.call(["date", "-s", d])
        print("Clock synced:", subprocess.getoutput("date"))
    else:
        print("Failed to fetch HTTP Date")

def usage():
    print("""xiaomo-ctl - Ultra-Low-RAM Hardware Control for XiaomoCamera (Debian 11 armhf)
Commands:
  status                        RAM/ZRAM, battery, thermal, LED, VNC, clock, Wi-Fi & storage
  vnc <start [WxH]|stop|status> Control JWM floating desktop + TigerVNC (port 5901)
  time-sync                     Sync system clock from HTTP Date header
  camera-mode <on|off|status>   On-demand toggle for MTK Camera HAL (~450 MiB saved when off!)
  photo | burst | smile         Capture via MTK ISP (requires camera-mode on)
  video <start|stop>            Hardware-encoded video recording (requires camera-mode on)
  flash <on|off|level N>        Control AW3648 fill-light / flash (requires camera-mode on)
  led <on|off|effect N|brightness 0-255>  Direct AW9120 marquee LED control (always available)
  wifi [connect <SSID> [PSK]]   Live native Wi-Fi STA connect & save to /sdcard/wifi.conf
  usb <adb|rndis|mtp>           Switch USB gadget mode live (rndis = USB Ethernet 192.168.42.129)
  files                         List /sdcard/DCIM media files
  audio                         List ALSA audio devices
""")

def main():
    if len(sys.argv) < 2: usage(); return
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "status": cmd_status()
    elif cmd == "vnc": cmd_vnc(args)
    elif cmd == "time-sync": cmd_time()
    elif cmd == "camera-mode": cmd_camera_mode(args)
    elif cmd == "photo": print(http_call("/takeStillPicture"))
    elif cmd == "burst": print(http_call("/takeContinuousPictures"))
    elif cmd == "smile": print(http_call("/smileshot"))
    elif cmd == "video": print(http_call("/takeVideo", {"status": "0" if (args and args[0] == "start") else "-1"}))
    elif cmd == "flash": cmd_flash(args)
    elif cmd == "led": cmd_led(args)
    elif cmd == "wifi": cmd_wifi(args)
    elif cmd == "usb": cmd_usb(args)
    elif cmd == "files":
        for p in sorted(glob.glob("/sdcard/DCIM/**/*", recursive=True))[-30:]:
            if os.path.isfile(p): print(f"{os.path.getsize(p):10d}  {p}")
    elif cmd == "audio":
        print(subprocess.getoutput("aplay -l 2>&1")); print(subprocess.getoutput("arecord -l 2>&1"))
    elif cmd == "raw" and args: print(http_call(args[0]))
    else: usage()

if __name__ == "__main__":
    main()
'''

def main():
    resolved = json.loads(open(os.path.join(DEB_CACHE, "resolved.json"), "r", encoding="utf-8").read())
    # Include extra cached exfat-fuse/fuse/libfuse2/xdotool/libxdo3 debs if present in deb_cache
    for fn in sorted(os.listdir(DEB_CACHE)):
        if fn.endswith(".deb"):
            pkg = fn.split("_", 1)[0]
            if pkg in ("exfat-fuse", "fuse", "libfuse2", "xdotool", "libxdo3") and pkg not in resolved:
                resolved[pkg] = {"Filename": "pool/" + fn, "Architecture": "armhf"}
    print(f"Building ultra-compressed {OUT_TAR} from {len(resolved)} Debian 11 bullseye armhf packages ...")

    now = int(time.time())
    xz_filters = [{"id": lzma.FILTER_LZMA2, "preset": 9 | lzma.PRESET_EXTREME, "dict_size": 32 * 1024 * 1024}]
    xz_fh = lzma.open(OUT_TAR, "wb", format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC32, filters=xz_filters)
    tf_out = tarfile.open(fileobj=xz_fh, mode="w|", format=tarfile.GNU_FORMAT)
    seen_dirs = set()
    seen_files = {}  # path -> True (we skip exact dupes for dirs; later files overwrite on extract anyway)

    def add_dir(path, mode=0o755, uid=0, gid=0):
        path = path.strip("/")
        if not path or path in seen_dirs:
            return
        # Ensure parents
        parts = path.split("/")
        for k in range(1, len(parts)):
            par = "/".join(parts[:k])
            if par not in seen_dirs:
                add_dir(par)
        ti = tarfile.TarInfo(name="./" + path)
        ti.type = tarfile.DIRTYPE
        ti.mode = mode
        ti.uid = uid
        ti.gid = gid
        ti.mtime = now
        tf_out.addfile(ti)
        seen_dirs.add(path)

    def add_symlink(path, target):
        path = path.strip("/")
        parent = os.path.dirname(path)
        if parent:
            add_dir(parent)
        ti = tarfile.TarInfo(name="./" + path)
        ti.type = tarfile.SYMTYPE
        ti.linkname = target
        ti.mode = 0o777
        ti.mtime = now
        tf_out.addfile(ti)
        seen_files[path] = True

    def add_file(path, content, mode=0o644, uid=0, gid=0):
        path = path.strip("/")
        parent = os.path.dirname(path)
        if parent:
            add_dir(parent)
        bdata = content.replace("\r\n", "\n").encode("utf-8") if isinstance(content, str) else content
        ti = tarfile.TarInfo(name="./" + path)
        ti.type = tarfile.REGTYPE
        ti.size = len(bdata)
        ti.mode = mode
        ti.uid = uid
        ti.gid = gid
        ti.mtime = now
        tf_out.addfile(ti, io.BytesIO(bdata))
        seen_files[path] = True

    # 1. Create base FHS + usrmerge symlinks
    for d, m in [
        ("usr", 0o755), ("usr/bin", 0o755), ("usr/sbin", 0o755), ("usr/lib", 0o755),
        ("usr/local", 0o755), ("usr/local/bin", 0o755), ("usr/local/sbin", 0o755), ("usr/local/lib", 0o755),
        ("etc", 0o755), ("etc/apt", 0o755), ("etc/apt/apt.conf.d", 0o755), ("etc/wpa_supplicant", 0o755),
        ("etc/ssh", 0o755), ("etc/ssh/sshd_config.d", 0o755), ("etc/profile.d", 0o755),
        ("var", 0o755), ("var/lib", 0o755), ("var/lib/dpkg", 0o755), ("var/lib/misc", 0o755),
        ("var/lib/dpkg/info", 0o755), ("var/lib/dpkg/updates", 0o755), ("var/lib/dpkg/triggers", 0o755),
        ("var/cache", 0o755), ("var/cache/apt", 0o755), ("var/cache/apt/archives", 0o755),
        ("var/cache/apt/archives/partial", 0o755), ("var/log", 0o755), ("var/tmp", 0o1777),
        ("tmp", 0o1777), ("run", 0o755), ("run/sshd", 0o755), ("run/wpa_supplicant", 0o755),
        ("proc", 0o755), ("sys", 0o755), ("dev", 0o755), ("dev/pts", 0o755),
        ("root", 0o700), ("home", 0o755), ("mnt", 0o755), ("mnt/extsd", 0o755), ("sdcard", 0o755), ("system", 0o755),
    ]:
        add_dir(d, m)

    add_symlink("bin", "usr/bin")
    add_symlink("sbin", "usr/sbin")
    add_symlink("lib", "usr/lib")
    add_symlink("vendor", "system/vendor")

    # 2. Extract every .deb package into the tar stream + build dpkg status & info
    dpkg_status_blocks = []
    extracted_files_total = 0

    for pkg_name in sorted(resolved.keys()):
        meta = resolved[pkg_name]
        deb_file = os.path.join(DEB_CACHE, os.path.basename(meta["Filename"]))
        ar = parse_ar(open(deb_file, "rb").read())
        ctrl_key = next(k for k in ar if k.startswith("control.tar"))
        data_key = next(k for k in ar if k.startswith("data.tar"))

        # Parse control.tar.*
        ctrl_tf = open_inner_tar(ctrl_key, ar[ctrl_key])
        ctrl_text = ""
        ctrl_files = {}
        for m in ctrl_tf.getmembers():
            if not m.isfile():
                continue
            cname = m.name.lstrip("./")
            cdata = ctrl_tf.extractfile(m).read()
            if cname == "control":
                ctrl_text = cdata.decode("utf-8", "ignore")
            else:
                ctrl_files[cname] = (cdata, m.mode)
        ctrl_tf.close()

        # Determine dpkg info prefix (Multi-Arch: same uses pkg:arch)
        is_ma_same = ("Multi-Arch: same" in ctrl_text)
        arch = meta.get("Architecture", "armhf")
        info_prefix = f"{pkg_name}:{arch}" if (is_ma_same and arch != "all") else pkg_name

        # Build dpkg status stanza
        status_lines = []
        inserted_status = False
        for line in ctrl_text.splitlines():
            if line.startswith("Status:"):
                continue
            status_lines.append(line)
            if line.startswith("Package:") and not inserted_status:
                status_lines.append("Status: install ok unpacked")
                inserted_status = True
        dpkg_status_blocks.append("\n".join(status_lines).strip())

        # Write control scripts into /var/lib/dpkg/info/
        for cname, (cdata, cmode) in ctrl_files.items():
            add_file(f"var/lib/dpkg/info/{info_prefix}.{cname}", cdata, mode=cmode)

        # Extract data.tar.*
        data_tf = open_inner_tar(data_key, ar[data_key])
        pkg_list_paths = ["/", "/."]
        pkg_list_set = {"/."}
        for m in data_tf.getmembers():
            orig_rel = m.name.lstrip("./")
            if not orig_rel:
                continue
            # Skip root /bin, /sbin, /lib directory nodes (they are usrmerge symlinks!)
            if orig_rel.rstrip("/") in ("bin", "sbin", "lib") and m.isdir():
                continue
            rel = usrmerge_path(orig_rel)
            if not rel or should_strip_path(rel):
                continue

            # Record dpkg .list path (original path with leading /)
            lp = "/" + orig_rel.rstrip("/")
            if lp not in pkg_list_set:
                pkg_list_set.add(lp)
                pkg_list_paths.append(lp)

            if m.isdir():
                add_dir(rel, mode=m.mode, uid=m.uid, gid=m.gid)
            elif m.isfile():
                parent = os.path.dirname(rel)
                if parent:
                    add_dir(parent)
                ti = tarfile.TarInfo(name="./" + rel)
                ti.type = tarfile.REGTYPE
                ti.size = m.size
                ti.mode = m.mode
                ti.uid = m.uid
                ti.gid = m.gid
                ti.mtime = m.mtime
                tf_out.addfile(ti, data_tf.extractfile(m))
                seen_files[rel] = True
                extracted_files_total += 1
            elif m.issym():
                parent = os.path.dirname(rel)
                if parent:
                    add_dir(parent)
                ti = tarfile.TarInfo(name="./" + rel)
                ti.type = tarfile.SYMTYPE
                ti.linkname = m.linkname
                ti.mode = 0o777
                ti.uid = m.uid
                ti.gid = m.gid
                ti.mtime = m.mtime
                tf_out.addfile(ti)
                seen_files[rel] = True
            elif m.islnk():
                parent = os.path.dirname(rel)
                if parent:
                    add_dir(parent)
                ti = tarfile.TarInfo(name="./" + rel)
                ti.type = tarfile.LNKTYPE
                ti.linkname = "./" + usrmerge_path(m.linkname)
                ti.mode = m.mode
                ti.uid = m.uid
                ti.gid = m.gid
                ti.mtime = m.mtime
                tf_out.addfile(ti)
                seen_files[rel] = True
        data_tf.close()

        add_file(f"var/lib/dpkg/info/{info_prefix}.list", "\n".join(pkg_list_paths[1:]) + "\n", mode=0o644)

    # 3. Write /var/lib/dpkg/status & available
    add_file("var/lib/dpkg/status", "\n\n".join(dpkg_status_blocks) + "\n", mode=0o644)
    add_file("var/lib/dpkg/available", "", mode=0o644)

    # 4. Ensure /usr/bin/sh -> dash (so /bin/sh exists immediately for chroot!)
    if "usr/bin/sh" not in seen_files:
        add_symlink("usr/bin/sh", "dash" if "usr/bin/dash" in seen_files else "bash")

    # 5. Write essential Debian system configs + xiaomo-ctl + firstboot/start scripts
    add_file("etc/passwd", PASSWD_CONTENT, mode=0o644)
    add_file("etc/group", GROUP_CONTENT, mode=0o644)
    add_file("etc/shadow", SHADOW_CONTENT, mode=0o640, uid=0, gid=42)
    add_file("etc/hostname", "xiaomo-debian\n", mode=0o644)
    add_file("etc/hosts", HOSTS_CONTENT, mode=0o644)
    add_file("etc/resolv.conf", RESOLV_CONF, mode=0o644)
    add_file("etc/fstab", "# Managed by XiaomoCamera Android+Debian hybrid init\n", mode=0o644)
    add_file("etc/apt/sources.list", SOURCES_LIST, mode=0o644)
    add_file("etc/apt/apt.conf.d/99android", APT_ANDROID_CONF, mode=0o644)
    add_file("etc/ssh/sshd_config.d/99-xiaomo.conf", SSHD_XIAOMO_CONF, mode=0o644)
    add_file("etc/profile.d/xiaomo.sh", PROFILE_XIAOMO, mode=0o644)
    add_file("etc/rc.local", RC_LOCAL, mode=0o755)
    add_file("etc/motd", "\nWelcome to Debian 11 (bullseye armhf) on XiaomoCamera MT6737T!\nType `xiaomo-ctl` to control camera, flash, marquee LED, battery & Wi-Fi.\n\n", mode=0o644)

    add_file("usr/local/sbin/debian-firstboot.sh", DEBIAN_FIRSTBOOT_SH, mode=0o755)
    add_file("usr/local/sbin/debian-start.sh", DEBIAN_START_SH, mode=0o755)
    add_file("usr/local/bin/xiaomo-ctl", XIAOMO_CTL_PY, mode=0o755)
    add_file("usr/local/lib/xiaomo_cfg.py", open(os.path.join(OVERLAY, "usr/local/lib/xiaomo_cfg.py"), "r", encoding="utf-8").read(), mode=0o644)
    add_file("usr/local/bin/xiaomo-setup", open(os.path.join(OVERLAY, "usr/local/bin/xiaomo-setup.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/sbin/xiaomo-ap.sh", open(os.path.join(OVERLAY, "usr/local/sbin/xiaomo-ap.sh"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/sbin/xiaomo-web.py", open(os.path.join(OVERLAY, "usr/local/sbin/xiaomo-web.py"), "r", encoding="utf-8").read(), mode=0o755)
    # Bundle offline Font Awesome 6.7.2 Free CSS & WOFF2 webfonts for WebApp!
    fa_root = os.path.join(OVERLAY, "usr/local/share/xiaomo-web/fa")
    for fa_src, fa_dst in [
        ("css/fontawesome.min.css", "usr/local/share/xiaomo-web/fa/css/fontawesome.min.css"),
        ("css/solid.min.css", "usr/local/share/xiaomo-web/fa/css/solid.min.css"),
        ("css/regular.min.css", "usr/local/share/xiaomo-web/fa/css/regular.min.css"),
        (os.path.join("webfonts", "fa-solid-900.woff2"), "usr/local/share/xiaomo-web/fa/webfonts/fa-solid-900.woff2"),
        (os.path.join("webfonts", "fa-regular-400.woff2"), "usr/local/share/xiaomo-web/fa/webfonts/fa-regular-400.woff2"),
    ]:
        fp = os.path.join(fa_root, fa_src)
        if os.path.exists(fp):
            add_file(fa_dst, open(fp, "rb").read(), mode=0o644)
    add_file("usr/local/bin/xiaomo-settings", open(os.path.join(OVERLAY, "usr/local/bin/xiaomo-settings.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/sbin/xiaomo-ledd.py", open(os.path.join(OVERLAY, "usr/local/sbin/xiaomo-ledd.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/bin/xiaomo-led", open(os.path.join(OVERLAY, "usr/local/bin/xiaomo-led.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/sbin/xiaomo-keysd.py", open(os.path.join(OVERLAY, "usr/local/sbin/xiaomo-keysd.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/sbin/xiaomo-cam-guard.sh", open(os.path.join(OVERLAY, "usr/local/sbin/xiaomo-cam-guard.sh"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/sbin/xiaomo-mtpd.py", open(os.path.join(OVERLAY, "usr/local/sbin/xiaomo-mtpd.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/sbin/xiaomo-scrcpy-server.py", open(os.path.join(OVERLAY, "usr/local/sbin/xiaomo-scrcpy-server.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/bin/xiaomo-store", open(os.path.join(OVERLAY, "usr/local/bin/xiaomo-store.py"), "r", encoding="utf-8").read(), mode=0o755)
    add_file("usr/local/bin/xiaomo-apps", open(os.path.join(OVERLAY, "usr/local/bin/xiaomo-apps.py"), "r", encoding="utf-8").read(), mode=0o755)
    meow_src = os.environ.get("XIAOMO_MEOW_BIN", os.path.join(BUILD_DIR, "meowmicroagent-linux-armv7l"))
    if os.path.exists(meow_src):
        add_file("usr/local/bin/meowmicroagent", open(meow_src, "rb").read(), mode=0o755)
        print(f"  Bundled pre-installed Meow Micro Agent: {meow_src} ({os.path.getsize(meow_src)} bytes)")
    add_file("root/.vnc/xstartup", """#!/bin/sh
unset SESSION_MANAGER
unset DBUS_SESSION_BUS_ADDRESS
export LANG=C.UTF-8
export LC_ALL=C.UTF-8
export XDG_RUNTIME_DIR=/tmp/runtime-root
mkdir -p "$XDG_RUNTIME_DIR" && chmod 0700 "$XDG_RUNTIME_DIR"
xsetroot -solid "#2b303b" 2>/dev/null || true
exec dbus-launch --exit-with-session jwm
""", mode=0o755)
    add_file("root/.jwmrc", """<?xml version="1.0"?>
<JWM>
    <RootMenu onroot="123">
        <Program label="应用列表 (Applications)">xiaomo-apps</Program>
        <Program label="软件商店 (APT Store)">xiaomo-store</Program>
        <Program label="系统设置 (Wi-Fi / AP / 跑马灯 / 硬件)">xiaomo-settings</Program>
        <Separator/>
        <Program label="终端 (LXTerminal)">lxterminal</Program>
        <Program label="文件管理器 (PCManFM)">pcmanfm</Program>
        <Program label="系统监视器 (htop)">lxterminal -e htop</Program>
        <Separator/>
        <Program label="立即拍照">lxterminal -e bash -c "xiaomo-setup cam photo; read -p 'Press Enter...'"</Program>
        <Program label="跑马灯全套动画演示">lxterminal -e bash -c "xiaomo-led demo; read -p 'Press Enter...'"</Program>
        <Separator/>
        <Restart label="Restart JWM"/>
    </RootMenu>
    <Tray x="0" y="-1" height="28" autohide="off">
        <TrayButton label="应用">exec:xiaomo-apps</TrayButton>
        <TrayButton label="商店">exec:xiaomo-store</TrayButton>
        <TrayButton label="相册">exec:pcmanfm /sdcard/DCIM/Camera</TrayButton>
        <TrayButton label="设置">exec:xiaomo-settings</TrayButton>
        <TrayButton label="终端">exec:lxterminal</TrayButton>
        <TrayButton label="文件">exec:pcmanfm /sdcard</TrayButton>
        <TaskList maxwidth="220"/>
        <Dock/>
        <Clock format="%H:%M"><Button mask="123">exec:lxterminal -e bash -c "date; xiaomo-ctl status; read -p 'Press Enter...'"</Button></Clock>
    </Tray>
    <WindowStyle>
        <Font>WenQuanYi Micro Hei-10</Font><Width>3</Width><Height>22</Height>
        <Active><Foreground>#ffffff</Foreground><Background>#3b6ea5</Background><Outline>#2b527c</Outline></Active>
        <Foreground>#d0d0d0</Foreground><Background>#444444</Background><Outline>#333333</Outline>
    </WindowStyle>
    <TrayStyle><Font>WenQuanYi Micro Hei-10</Font><Background>#22262e</Background><Foreground>#e6e6e6</Foreground></TrayStyle>
    <MenuStyle><Font>WenQuanYi Micro Hei-10</Font><Foreground>#e6e6e6</Foreground><Background>#2b303b</Background><Active><Foreground>#ffffff</Foreground><Background>#3b6ea5</Background></Active></MenuStyle>
    <Desktops width="2" height="1"><Background type="solid">#2b303b</Background></Desktops>
    <Key mask="A" key="Tab">nextstacked</Key><Key mask="A" key="F4">close</Key><Key mask="A" key="F10">maximize</Key>
</JWM>
""", mode=0o644)

    tf_out.close()
    xz_fh.close()
    sz = os.path.getsize(OUT_TAR)
    sha = hashlib.sha256(open(OUT_TAR, "rb").read()).hexdigest()
    print(f"SUCCESS: Built {OUT_TAR}")
    print(f"  Files packed: {extracted_files_total}, Archive size: {sz/1024/1024:.2f} MiB ({sz} bytes)")
    print(f"  SHA-256: {sha}")

if __name__ == "__main__":
    main()
