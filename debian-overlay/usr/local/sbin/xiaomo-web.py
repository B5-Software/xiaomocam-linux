#!/usr/bin/env python3
"""
/usr/local/sbin/xiaomo-web.py
Studio-Grade Offline Mobile & Desktop WebApp for XiaomoCamera (MT6737T Debian 11).

Built from scratch with pure Python 3 stdlib + offline Font Awesome 6.7.2:
  - Light / Dark / Auto theme + live customizable Accent Color
  - High-FPS zero-disk-IO real-time viewfinder (64 kbps ~10fps, 256 kbps, 1.2 Mbps)
  - Real-time Exposure Light Meter + 16-bin Luminance Histogram
  - Interactive Remote Desktop (live X11 MJPEG stream + click/right-click/dblclick/scroll/keyboard via xdotool)
  - Real Interactive Linux PTY Terminal over native RFC 6455 WebSocket (/ws/pty) with combo keys
  - Dedicated USB Camera MJPEG server (:8081)
  - Full File Manager + HTTP Range 206 MP4 streaming + streaming upload + Internal/SD storage
  - Wi-Fi STA provisioning, Concurrent AP + NAT, AW9120 Ring LED, AW3648 Flash/Torch, System & Power
"""
import os
import re
import pty
import sys
import json
import math
import time
import fcntl
import errno
import shlex
import base64
import select
import signal
import shutil
import struct
import socket
import hashlib
import termios
import mimetypes
import threading
import subprocess
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc

ALLOWED_ROOTS = ("/sdcard", "/mnt/extsd", "/root", "/tmp", "/var/log")
FA_ROOT = "/usr/local/share/xiaomo-web/fa"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# ---------------- Shared Max-FPS Live Stream Engine (Unlimited Bitrate) ----------------

STREAM_LOCK = threading.Lock()
STREAM_STATS = {"active": False, "kbps": 0.0, "fps": 0.0, "w": 0, "h": 0, "clients": 0, "ts": 0.0}
_FRAME_LOCK = threading.Lock()
_FRAME_CACHE = {"ts": 0.0, "w": 0, "q": 0, "data": b"", "ow": 0, "oh": 0, "seq": 0}

_RES_QUALITY = {160: 56, 240: 62, 352: 68, 480: 72}


def _grab_live_jpeg(width=240, quality=62, max_age=0.032):
    """Zero-disk-IO upright JPEG frame from /sbin/xiaomo-camd with brief multi-client coalescing."""
    now = time.monotonic()
    with _FRAME_LOCK:
        if (
            _FRAME_CACHE["data"]
            and (now - _FRAME_CACHE["ts"]) < max_age
            and abs(_FRAME_CACHE["w"] - width) <= 16
            and abs(_FRAME_CACHE["q"] - quality) <= 6
        ):
            return _FRAME_CACHE["data"], _FRAME_CACHE["ow"], _FRAME_CACHE["oh"]
        data, ow, oh = xc.grab_preview_jpg_bytes(width=width, quality=quality)
        if not data:
            return None, 0, 0
        _FRAME_CACHE.update({
            "ts": time.monotonic(), "w": width, "q": quality,
            "data": data, "ow": ow, "oh": oh, "seq": _FRAME_CACHE["seq"] + 1,
        })
        return data, ow, oh


def _stream_mjpeg(handler, width=240, quality=None):
    """Unlimited-bitrate maximum-FPS (up to 30fps true sensor rate, no duplicate spam) MJPEG stream."""
    w = max(128, min(640, int(width)))
    if quality is None:
        q = _RES_QUALITY.get(w, 60 if w <= 240 else (68 if w <= 360 else 72))
    else:
        q = max(20, min(90, int(quality)))

    handler.send_response(200)
    handler.send_header("Content-Type", "multipart/x-mixed-replace; boundary=xiaomoframe")
    handler.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
    handler.send_header("Pragma", "no-cache")
    handler.send_header("Connection", "close")
    handler.end_headers()

    with STREAM_LOCK:
        STREAM_STATS["clients"] += 1
        STREAM_STATS["active"] = True

    win = []
    min_dt = 0.033  # 30 fps hardware ceiling (no bitrate cap!)
    last_sig = None
    last_send = 0.0
    try:
        while True:
            t0 = time.monotonic()
            data, ow, oh = _grab_live_jpeg(width=w, quality=q, max_age=0.028)
            if not data:
                time.sleep(0.25)
                continue
            # Avoid spamming identical bytes when sensor is in slow dark-room shutter (e.g. 10fps)
            sig = (len(data), data[:64], data[-64:])
            if sig == last_sig and (t0 - last_send) < 0.25:
                time.sleep(0.018)
                continue
            last_sig = sig
            last_send = t0

            part = (
                b"--xiaomoframe\r\n"
                b"Content-Type: image/jpeg\r\n"
                + f"Content-Length: {len(data)}\r\n\r\n".encode("ascii")
                + data
                + b"\r\n"
            )
            handler.wfile.write(part)
            handler.wfile.flush()

            now = time.monotonic()
            win.append((now, len(part)))
            cutoff = now - 2.0
            while win and win[0][0] < cutoff:
                win.pop(0)
            span = max(0.35, now - win[0][0]) if len(win) > 1 else 0.4
            tot_b = sum(x[1] for x in win)
            with STREAM_LOCK:
                STREAM_STATS["kbps"] = round((tot_b * 8.0 / 1000.0) / span, 1)
                STREAM_STATS["fps"] = round(len(win) / span, 1)
                STREAM_STATS["w"] = ow
                STREAM_STATS["h"] = oh
                STREAM_STATS["ts"] = now

            wait = min_dt - (now - t0)
            if wait > 0.003:
                time.sleep(wait)
    except Exception:
        pass
    finally:
        with STREAM_LOCK:
            STREAM_STATS["clients"] = max(0, STREAM_STATS["clients"] - 1)
            if STREAM_STATS["clients"] == 0:
                STREAM_STATS["active"] = False


# ---------------- Calibrated S5K3L8 Hardware Light Meter Telemetry ----------------
# Verified against real no-flash S5K3L8 EXIF (120005us, f/2.2, ISO 1144 => EV100 1.82 vs 1.81):
#   t_sec    = shutter_lines * 19.567e-6
#   iso_live = sensor_gain * 1.125   (BASEGAIN=64 => ISO 72, gain=1024 => ISO 1152)
#   N^2      = 2.2^2 = 4.84

S5K3L8_LINE_SEC = 19.567e-6
S5K3L8_FNUM = 2.2
S5K3L8_FNUM_SQ = S5K3L8_FNUM * S5K3L8_FNUM
S5K3L8_ISO_PER_GAIN = 1.125

_RE_SHUTTER = re.compile(r"S5K3L8_camera_sensor\[set_shutter\][^\n]*?shutter\s*=\s*(\d+)")
_RE_GAIN = re.compile(r"S5K3L8_camera_sensor\[set_gain\][^\n]*?gain\s*=\s*(\d+)")
_SENSOR_LOCK = threading.Lock()
_SENSOR_STATE = {"shutter": 0, "gain": 0, "ts": 0.0}


def _parse_sensor_text(txt):
    sh = None
    gn = None
    for m in _RE_SHUTTER.finditer(txt):
        v = int(m.group(1))
        if v > 0:
            sh = v
    for m in _RE_GAIN.finditer(txt):
        v = int(m.group(1))
        if v > 0:
            gn = v
    if sh is not None or gn is not None:
        with _SENSOR_LOCK:
            if sh is not None:
                _SENSOR_STATE["shutter"] = sh
            if gn is not None:
                _SENSOR_STATE["gain"] = gn
            _SENSOR_STATE["ts"] = time.time()


def _seed_sensor_from_dmesg():
    try:
        out = subprocess.check_output(["dmesg"], stderr=subprocess.DEVNULL, timeout=2).decode("latin1", "ignore")
        _parse_sensor_text(out[-262144:])
    except Exception:
        pass


def _sensor_telemetry_loop():
    _seed_sensor_from_dmesg()
    while True:
        fd = -1
        try:
            fd = os.open("/dev/kmsg", os.O_RDONLY | os.O_NONBLOCK)
            os.lseek(fd, 0, os.SEEK_END)
            while True:
                r, _, _ = select.select([fd], [], [], 2.0)
                if not r:
                    continue
                try:
                    raw = os.read(fd, 4096)
                except OSError as e:
                    if e.errno == errno.EPIPE:
                        continue
                    if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        continue
                    break
                if not raw:
                    continue
                if b"S5K3L8" in raw:
                    _parse_sensor_text(raw.decode("latin1", "ignore"))
        except Exception:
            time.sleep(2.5)
            _seed_sensor_from_dmesg()
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except Exception:
                    pass


def _build_pro_meter():
    m = xc.get_light_meter()
    if not m.get("ok"):
        return m
    with _SENSOR_LOCK:
        sh = _SENSOR_STATE["shutter"]
        gn = _SENSOR_STATE["gain"]
    if sh <= 0 or gn <= 0:
        _seed_sensor_from_dmesg()
        with _SENSOR_LOCK:
            sh = _SENSOR_STATE["shutter"]
            gn = _SENSOR_STATE["gain"]

    y_m = float(m.get("y_matrix", m.get("avg_y", 118.0)))
    y_c = float(m.get("y_center", m.get("avg_y", 118.0)))
    y_s = float(m.get("y_spot", y_c))

    if sh > 0 and gn > 0:
        t_sec = max(1e-5, sh * S5K3L8_LINE_SEC)
        iso_live = max(25.0, gn * S5K3L8_ISO_PER_GAIN)
        ev100_base = math.log2(S5K3L8_FNUM_SQ / t_sec) - math.log2(iso_live / 100.0)
        ev_m = round(ev100_base + math.log2(max(2.0, y_m) / 118.0), 2)
        ev_c = round(ev100_base + math.log2(max(2.0, y_c) / 118.0), 2)
        ev_s = round(ev100_base + math.log2(max(2.0, y_s) / 118.0), 2)
        m["calibrated"] = True
        m["ev100_matrix"] = ev_m
        m["ev100_center"] = ev_c
        m["ev100_spot"] = ev_s
        m["lux_matrix"] = round(2.5 * (2.0 ** ev_m), 1)
        m["lux_center"] = round(2.5 * (2.0 ** ev_c), 1)
        m["lux_spot"] = round(2.5 * (2.0 ** ev_s), 1)
        m["sensor"] = {
            "shutter_lines": sh,
            "shutter_s": round(t_sec, 6),
            "gain": gn,
            "iso": int(round(iso_live)),
            "fnum": S5K3L8_FNUM,
            "ev100_base": round(ev100_base, 2),
        }
    else:
        m["calibrated"] = False
        m["ev100_matrix"] = 0.0
        m["ev100_center"] = 0.0
        m["ev100_spot"] = 0.0
        m["lux_matrix"] = 0.0
        m["lux_center"] = 0.0
        m["lux_spot"] = 0.0
        m["sensor"] = {"shutter_lines": 0, "shutter_s": 0.0, "gain": 0, "iso": 0, "fnum": S5K3L8_FNUM, "ev100_base": 0.0}
    return m


# ---------------- Interactive Remote Desktop Helpers ----------------

def _x11_env():
    return {
        **os.environ,
        "DISPLAY": ":1",
        "XAUTHORITY": "/root/.Xauthority",
        "HOME": "/root",
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    }


def _get_vnc_geometry():
    try:
        out = subprocess.check_output(
            ["xdotool", "getdisplaygeometry"], env=_x11_env(), stderr=subprocess.DEVNULL, timeout=1.5
        ).decode("ascii", "ignore").strip().split()
        if len(out) == 2 and out[0].isdigit() and out[1].isdigit():
            w, h = int(out[0]), int(out[1])
            if w > 0 and h > 0:
                return w, h, f"{w}x{h}"
    except Exception:
        pass
    cfg = xc.load_settings()
    geom = cfg.get("vnc", {}).get("geometry", "800x480")
    try:
        ps_out = subprocess.getoutput("ps -ef | grep 'Xtigervnc :1' | grep -v grep")
        m = re.search(r"-geometry\s+(\d+x\d+)", ps_out)
        if m:
            geom = m.group(1)
    except Exception:
        pass
    try:
        w, h = geom.split("x", 1)
        return int(w), int(h), geom
    except Exception:
        return 800, 480, "800x480"


def _capture_desktop_jpeg():
    if not xc.is_proc_running("Xtigervnc :1"):
        return None
    _, _, geom = _get_vnc_geometry()
    try:
        p = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-f", "x11grab", "-video_size", geom,
             "-i", ":1.0", "-vframes", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "7", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=4, env=_x11_env(),
        )
        if p.returncode == 0 and len(p.stdout) > 400:
            return p.stdout
    except Exception:
        pass
    return None


def _stream_desktop_mjpeg(handler, fps=5):
    """Low-latency unbuffered multipart/x-mixed-replace X11 desktop stream (--xiaomodesk)."""
    if not xc.is_proc_running("Xtigervnc :1"):
        handler.send_error(503)
        return
    _, _, geom = _get_vnc_geometry()
    fps = max(1, min(12, int(fps)))
    proc = subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-f", "x11grab", "-framerate", str(fps),
         "-video_size", geom, "-i", ":1.0", "-flush_packets", "1",
         "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "7", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, env=_x11_env(),
    )
    handler.send_response(200)
    handler.send_header("Content-Type", "multipart/x-mixed-replace; boundary=xiaomodesk")
    handler.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
    handler.send_header("Pragma", "no-cache")
    handler.send_header("Connection", "close")
    handler.end_headers()
    fd = proc.stdout.fileno()
    buf = bytearray()
    try:
        while True:
            chunk = os.read(fd, 16384)
            if not chunk:
                break
            buf.extend(chunk)
            while True:
                soi = buf.find(b"\xff\xd8")
                if soi < 0:
                    if len(buf) > 4:
                        del buf[:-2]
                    break
                if soi > 0:
                    del buf[:soi]
                eoi = buf.find(b"\xff\xd9", 2)
                if eoi < 0:
                    break
                frame = bytes(buf[:eoi + 2])
                del buf[:eoi + 2]
                part = (
                    b"--xiaomodesk\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                    + frame
                    + b"\r\n"
                )
                handler.wfile.write(part)
                handler.wfile.flush()
    except Exception:
        pass
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _handle_desk_input(body):
    if not xc.is_proc_running("Xtigervnc :1"):
        return {"ok": False, "message": "VNC 桌面未运行"}
    if not shutil.which("xdotool"):
        return {"ok": False, "message": "未安装 xdotool"}
    env = _x11_env()
    w, h, _ = _get_vnc_geometry()
    kind = body.get("kind", "click")
    try:
        if kind in ("click", "rclick", "dblclick", "move"):
            nx = max(0.0, min(1.0, float(body.get("x", 0.5))))
            ny = max(0.0, min(1.0, float(body.get("y", 0.5))))
            px, py = int(round(nx * w)), int(round(ny * h))
            if kind == "click":
                cmd = ["xdotool", "mousemove", str(px), str(py), "click", "1"]
            elif kind == "rclick":
                cmd = ["xdotool", "mousemove", str(px), str(py), "click", "3"]
            elif kind == "dblclick":
                cmd = ["xdotool", "mousemove", str(px), str(py), "click", "--repeat", "2", "--delay", "90", "1"]
            else:
                cmd = ["xdotool", "mousemove", str(px), str(py)]
            subprocess.call(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            return {"ok": True, "x": px, "y": py}
        if kind == "scroll":
            btn = "4" if int(body.get("dir", -1)) > 0 else "5"
            subprocess.call(["xdotool", "click", "--repeat", "3", btn], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            return {"ok": True}
        if kind == "type":
            txt = str(body.get("text", ""))
            if txt:
                subprocess.call(["xdotool", "type", "--delay", "12", "--clearmodifiers", txt], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            return {"ok": True}
        if kind == "key":
            k = str(body.get("key", "")).strip()
            if k and re.match(r"^[A-Za-z0-9_+\-]+$", k):
                subprocess.call(["xdotool", "key", "--clearmodifiers", k], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            return {"ok": True}
        return {"ok": False, "message": "未知桌面操作"}
    except Exception as e:
        return {"ok": False, "message": str(e)}


def _launch_desktop_app(cmd):
    if not xc.is_proc_running("Xtigervnc :1"):
        return "VNC 桌面未运行，请先开启 VNC"
    try:
        subprocess.Popen(cmd, env=_x11_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return f"已在远程桌面启动 {os.path.basename(cmd[0])}"
    except Exception as e:
        return f"启动失败: {e}"


# ---------------- Native RFC 6455 WebSocket + Real Linux PTY ----------------

def _ws_send(sock, opcode, payload):
    if isinstance(payload, str):
        payload = payload.encode("utf-8", "replace")
    hdr = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        hdr.append(n)
    elif n < 65536:
        hdr.append(126)
        hdr.extend(struct.pack("!H", n))
    else:
        hdr.append(127)
        hdr.extend(struct.pack("!Q", n))
    sock.sendall(bytes(hdr) + payload)


def _ws_recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def _ws_read_frame(sock):
    b = _ws_recv_exact(sock, 2)
    if not b:
        return None, None
    opcode = b[0] & 0x0F
    masked = (b[1] & 0x80) != 0
    length = b[1] & 0x7F
    if length == 126:
        ext = _ws_recv_exact(sock, 2)
        if not ext:
            return None, None
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = _ws_recv_exact(sock, 8)
        if not ext:
            return None, None
        length = struct.unpack("!Q", ext)[0]
    mask = _ws_recv_exact(sock, 4) if masked else b""
    if masked and len(mask) < 4:
        return None, None
    data = _ws_recv_exact(sock, length) if length > 0 else b""
    if data is None:
        return None, None
    if masked and data:
        data = bytes(data[i] ^ mask[i & 3] for i in range(len(data)))
    return opcode, data


def _set_pty_winsize(fd, rows, cols):
    rows = max(10, min(120, int(rows)))
    cols = max(30, min(240, int(cols)))
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    except Exception:
        pass


def _handle_ws_pty(handler):
    key = handler.headers.get("Sec-WebSocket-Key", "").strip()
    if not key:
        handler.send_error(400, "Missing Sec-WebSocket-Key")
        return
    accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
    resp = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
    ).encode("ascii")
    sock = handler.connection
    sock.sendall(resp)
    handler.close_connection = True

    master_fd, slave_fd = pty.openpty()
    _set_pty_winsize(slave_fd, 26, 86)

    pid = os.fork()
    if pid == 0:
        try:
            os.close(master_fd)
            os.setsid()
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
            os.dup2(slave_fd, 0)
            os.dup2(slave_fd, 1)
            os.dup2(slave_fd, 2)
            if slave_fd > 2:
                os.close(slave_fd)
            os.chdir("/root")
            env = {
                "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                "HOME": "/root",
                "USER": "root",
                "LOGNAME": "root",
                "TERM": "xterm-256color",
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
                "SHELL": "/bin/bash",
            }
            os.execvpe("/bin/bash", ["/bin/bash", "-l"], env)
        except Exception:
            os._exit(1)

    os.close(slave_fd)
    stop_evt = threading.Event()

    def pty_to_ws():
        try:
            while not stop_evt.is_set():
                r, _, _ = select.select([master_fd], [], [], 0.25)
                if not r:
                    continue
                try:
                    data = os.read(master_fd, 4096)
                except OSError as e:
                    if e.errno in (errno.EIO, errno.EBADF):
                        break
                    continue
                if not data:
                    break
                _ws_send(sock, 0x1, data.decode("utf-8", "replace"))
        except Exception:
            pass
        finally:
            stop_evt.set()
            try:
                _ws_send(sock, 0x8, b"")
            except Exception:
                pass

    t = threading.Thread(target=pty_to_ws, daemon=True)
    t.start()

    try:
        while not stop_evt.is_set():
            opcode, data = _ws_read_frame(sock)
            if opcode is None or opcode == 0x8:
                break
            if opcode == 0x9:  # Ping -> Pong
                _ws_send(sock, 0xA, data or b"")
                continue
            if opcode in (0x1, 0x2) and data:
                if opcode == 0x1 and data.startswith(b"\x00RESIZE:"):
                    try:
                        parts = data[8:].decode("ascii").split("x")
                        _set_pty_winsize(master_fd, int(parts[1]), int(parts[0]))
                    except Exception:
                        pass
                else:
                    os.write(master_fd, data)
    except Exception:
        pass
    finally:
        stop_evt.set()
        try:
            os.close(master_fd)
        except Exception:
            pass
        try:
            os.killpg(os.getpgid(pid), signal.SIGHUP)
        except Exception:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass
        try:
            os.waitpid(pid, os.WNOHANG)
        except Exception:
            pass


def _safe_path(raw_path):
    if not raw_path:
        return None
    p = os.path.normpath(raw_path)
    for root in ALLOWED_ROOTS:
        if p == root or p.startswith(root + "/"):
            return p
    return None


# ---------------- Dedicated USB Camera (:8081) Server ----------------

WEBCAM_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>小默相机 USB Camera (:8081)</title>
<style>
body{margin:0;background:#080b10;color:#eef2f7;font-family:system-ui,-apple-system,sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:100vh}
img{max-width:100vw;max-height:92vh;object-fit:contain;border-radius:10px}
.bar{position:fixed;bottom:14px;background:rgba(12,16,24,.82);backdrop-filter:blur(12px);padding:8px 16px;border-radius:99px;font-size:12px;border:1px solid rgba(255,255,255,.15)}
</style></head><body>
<img src="/video" alt="Xiaomo USB Camera">
<div class="bar">小默相机 USB 摄像头实时流 · MJPEG: <b>/video</b> · 静态帧: <b>/shot.jpg</b></div>
</body></html>"""


class WebcamHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            b = WEBCAM_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        if u.path in ("/video", "/mjpeg", "/stream"):
            w = int(qs.get("w", ["352"])[0])
            q = int(qs["q"][0]) if "q" in qs else None
            return _stream_mjpeg(self, width=w, quality=q)
        if u.path in ("/shot.jpg", "/snapshot.jpg"):
            data, _, _ = _grab_live_jpeg(width=480, quality=72, max_age=0.04)
            if data:
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            return self.send_error(503)
        self.send_error(404)


# ---------------- Brand-New Redesigned Frontend (HTML5 + CSS3 + Offline FA 6.7.2) ----------------

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="auto">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<title>小默相机 Studio</title>
<link rel="stylesheet" href="/static/fa/css/fontawesome.min.css">
<link rel="stylesheet" href="/static/fa/css/solid.min.css">
<link rel="stylesheet" href="/static/fa/css/regular.min.css">
<style>
:root{
  --accent:#2563eb;
  --accent-soft:rgba(37,99,235,.15);
  --accent-ring:rgba(37,99,235,.42);
  --bg:#f4f6fa;
  --bg-elev:#ffffff;
  --bg-soft:#eaeff6;
  --bg-glass:rgba(255,255,255,.82);
  --line:rgba(15,23,42,.09);
  --line-strong:rgba(15,23,42,.16);
  --text:#0f172a;
  --muted:#64748b;
  --ok:#16a34a;--warn:#d97706;--danger:#dc2626;
  --shadow:0 6px 24px rgba(15,23,42,.06);
  --r:18px;--r-sm:12px;
}
[data-theme="dark"]{
  --bg:#090c12;
  --bg-elev:#121722;
  --bg-soft:#1a2232;
  --bg-glass:rgba(14,19,29,.84);
  --line:rgba(255,255,255,.08);
  --line-strong:rgba(255,255,255,.15);
  --text:#f1f5f9;
  --muted:#8b9bb4;
  --ok:#22c55e;--warn:#f59e0b;--danger:#ef4444;
  --shadow:0 10px 30px rgba(0,0,0,.35);
}
@media(prefers-color-scheme:dark){
  [data-theme="auto"]{
    --bg:#090c12;--bg-elev:#121722;--bg-soft:#1a2232;--bg-glass:rgba(14,19,29,.84);
    --line:rgba(255,255,255,.08);--line-strong:rgba(255,255,255,.15);
    --text:#f1f5f9;--muted:#8b9bb4;--ok:#22c55e;--warn:#f59e0b;--danger:#ef4444;
    --shadow:0 10px 30px rgba(0,0,0,.35);
  }
}

*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0;width:100%;max-width:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display","Segoe UI","PingFang SC","Noto Sans CJK SC",sans-serif;min-height:100vh;overscroll-behavior-y:auto;transition:background .2s,color .2s}
button,input,select{font-family:inherit;color:inherit}
a{color:var(--accent);text-decoration:none}

/* Top Bar */
.topbar{position:sticky;top:0;z-index:50;width:100%;max-width:100%;height:54px;padding:0 12px;background:var(--bg-glass);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;gap:8px}
.brand{display:flex;align-items:center;gap:9px;font-weight:800;font-size:15px;letter-spacing:-.2px;white-space:nowrap;flex-shrink:0}
.brand-ic{width:30px;height:30px;border-radius:10px;background:var(--accent);color:#fff;display:flex;align-items:center;justify-content:center;font-size:14px;box-shadow:0 4px 12px var(--accent-ring)}
.brand-ic.rec{background:var(--danger);box-shadow:0 0 14px rgba(239,68,68,.7);animation:pulse 1s infinite}
@keyframes pulse{0%,100%{transform:scale(1)}50%{transform:scale(.9);opacity:.75}}
.status-strip{display:flex;align-items:center;gap:6px;min-width:0;max-width:100%;overflow-x:auto;scrollbar-width:none}
.status-strip::-webkit-scrollbar{display:none}
.chip-stat{font-size:11px;font-weight:600;padding:4px 8px;border-radius:99px;background:var(--bg-soft);border:1px solid var(--line);color:var(--text);display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.chip-stat i{color:var(--muted);font-size:10px}
.chip-stat.ok{background:rgba(22,163,74,.13);border-color:rgba(22,163,74,.32);color:var(--ok)}
.chip-stat.ok i{color:var(--ok)}

/* Toast */
#toast{position:fixed;top:64px;left:50%;transform:translateX(-50%) translateY(-14px);z-index:120;background:var(--bg-elev);border:1px solid var(--accent-ring);color:var(--text);padding:9px 16px;border-radius:99px;font-size:13px;font-weight:600;box-shadow:0 12px 32px rgba(0,0,0,.28);opacity:0;pointer-events:none;transition:all .2s;max-width:92vw;display:flex;align-items:center;gap:8px}
#toast.show{opacity:1;transform:translateX(-50%) translateY(0)}

/* Popover Theme Picker */
.pop{position:fixed;top:60px;right:12px;z-index:100;width:276px;background:var(--bg-elev);border:1px solid var(--line-strong);border-radius:16px;padding:14px;box-shadow:0 18px 44px rgba(0,0,0,.32);display:none}
.pop.open{display:block;animation:fadeUp .15s ease}
.swatches{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin-top:8px}
.swatch{width:100%;aspect-ratio:1;border-radius:12px;border:2px solid transparent;cursor:pointer;position:relative;display:flex;align-items:center;justify-content:center;color:#fff;font-size:12px}
.swatch.active{border-color:var(--text);transform:scale(1.06)}

/* Layout */
.shell{width:100%;max-width:1040px;margin:0 auto;padding:12px 12px calc(82px + env(safe-area-inset-bottom));overflow-x:clip}
.page{display:none;width:100%;max-width:100%}
.page.active{display:block;animation:fadeUp .18s ease}
@keyframes fadeUp{from{opacity:0;transform:translateY(5px)}to{opacity:1;transform:none}}
.cam-layout{display:grid;grid-template-columns:minmax(0,1fr);gap:12px;width:100%;max-width:100%}
@media(min-width:860px){.cam-layout{grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);align-items:start}}
.cam-layout>*,.grid2>*,.grid3>*,.lm-hero>*,.lm-grid>*{min-width:0;max-width:100%}

/* Card */
.card{background:var(--bg-elev);border:1px solid var(--line);border-radius:var(--r);padding:14px;margin-bottom:12px;box-shadow:var(--shadow);width:100%;max-width:100%;min-width:0;overflow-x:clip}
.card-h{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;flex-wrap:wrap}
.card-t{font-size:13px;font-weight:700;display:flex;align-items:center;gap:7px;min-width:0}
.card-t i{color:var(--accent);width:16px;text-align:center}
.muted{font-size:12px;color:var(--muted)}
.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;max-width:100%}
.row+.row{margin-top:8px}
.grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;width:100%}
.grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;width:100%}

/* Icon Buttons & Controls */
.ibtn{height:36px;min-width:36px;padding:0 11px;border-radius:11px;border:1px solid var(--line);background:var(--bg-soft);color:var(--text);font-size:13px;font-weight:600;display:inline-flex;align-items:center;justify-content:center;gap:6px;cursor:pointer;transition:all .12s;white-space:nowrap}
.ibtn:hover{border-color:var(--line-strong)}
.ibtn:active{transform:scale(.94)}
.ibtn.sq{width:36px;padding:0}
.ibtn.sm{height:30px;min-width:30px;padding:0 8px;border-radius:9px;font-size:12px}
.ibtn.sm.sq{width:30px;padding:0}
.ibtn.pri{background:var(--accent);border-color:transparent;color:#fff;box-shadow:0 4px 14px var(--accent-ring)}
.ibtn.ok{background:var(--ok);border-color:transparent;color:#fff}
.ibtn.warn{background:var(--warn);border-color:transparent;color:#fff}
.ibtn.danger{background:var(--danger);border-color:transparent;color:#fff}
.ibtn.on{background:var(--accent-soft);border-color:var(--accent);color:var(--accent)}

.seg{display:inline-flex;background:var(--bg-soft);border:1px solid var(--line);border-radius:11px;padding:3px;gap:2px}
.seg button{border:none;background:transparent;color:var(--muted);padding:5px 10px;border-radius:8px;font-size:12px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;gap:5px;transition:all .15s}
.seg button.active{background:var(--bg-elev);color:var(--accent);box-shadow:0 2px 6px rgba(0,0,0,.1)}

input[type=text],input[type=password],input:not([type]),select{background:var(--bg-soft);color:var(--text);border:1px solid var(--line);border-radius:11px;padding:8px 10px;font-size:13px;outline:none;flex:1;min-width:0;max-width:100%}
input:focus,select:focus{border-color:var(--accent)}
input[type=range]{flex:1;accent-color:var(--accent);cursor:pointer}

/* Switch */
.sw-item{display:flex;align-items:center;justify-content:space-between;padding:9px 0;border-bottom:1px solid var(--line);gap:10px}
.sw-item:last-child{border-bottom:none;padding-bottom:0}
.sw-txt{display:flex;flex-direction:column;gap:2px;font-size:13px;font-weight:600}
.sw-txt small{font-size:11px;font-weight:400;color:var(--muted)}
.sw{position:relative;width:44px;height:24px;flex-shrink:0}
.sw input{position:absolute;opacity:0;width:0;height:0}
.sw span{position:absolute;inset:0;border-radius:99px;background:var(--bg-soft);border:1px solid var(--line-strong);cursor:pointer;transition:.2s}
.sw span:before{content:"";position:absolute;width:18px;height:18px;left:2px;top:2px;border-radius:50%;background:var(--muted);transition:.2s}
.sw input:checked+span{background:var(--accent);border-color:var(--accent)}
.sw input:checked+span:before{transform:translateX(20px);background:#fff}

/* Viewfinder + Light Meter */
.vf{position:relative;width:100%;max-width:100%;min-width:0;aspect-ratio:4/5;max-height:58vh;background:#05070b;border-radius:16px;overflow:hidden;border:1px solid var(--line);display:flex;align-items:center;justify-content:center;contain:layout paint}
.vf img{position:absolute;inset:0;width:100%;height:100%;max-width:100%;max-height:100%;object-fit:contain;display:block}
.vf-hud{position:absolute;inset:8px;pointer-events:none;display:flex;flex-direction:column;justify-content:space-between;max-width:calc(100% - 16px);z-index:2}
.vf-top,.vf-bot{display:flex;justify-content:space-between;align-items:flex-start;gap:5px;flex-wrap:wrap;width:100%;max-width:100%}
.vf-bot{align-items:flex-end}
.vf-top>*,.vf-bot>*{pointer-events:auto;max-width:100%}
.htag{background:rgba(8,12,20,.68);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);border:1px solid rgba(255,255,255,.15);color:#f8fafc;padding:4px 9px;border-radius:9px;font-size:11px;font-weight:600;display:inline-flex;align-items:center;gap:5px}
.htag.rec{background:rgba(220,38,38,.88);border-color:#fca5a5}

/* Exposure Light Meter Box + Pro Sekonic Calculator */
.vf-reticle{position:absolute;inset:0;pointer-events:none;display:none;align-items:center;justify-content:center}
.vf-reticle.spot{display:flex}
.vf-reticle.center{display:flex}
.vf-reticle .box{position:relative;border:1.5px dashed rgba(255,255,255,.8);border-radius:10px;box-shadow:0 0 0 1px rgba(0,0,0,.45),inset 0 0 0 1px rgba(0,0,0,.35);transition:all .2s}
.vf-reticle.spot .box{width:28%;height:28%;border-color:var(--warn)}
.vf-reticle.center .box{width:50%;height:50%;border-color:rgba(255,255,255,.55)}
.vf-reticle .cross{position:absolute;left:50%;top:50%;width:18px;height:18px;transform:translate(-50%,-50%)}
.vf-reticle .cross:before,.vf-reticle .cross:after{content:"";position:absolute;background:var(--warn);box-shadow:0 0 4px rgba(0,0,0,.8)}
.vf-reticle .cross:before{left:8px;top:0;width:2px;height:18px}
.vf-reticle .cross:after{top:8px;left:0;height:2px;width:18px}
.vf-reticle.center .cross{display:none}
.vf-reticle .hold-pill{position:absolute;top:-22px;left:50%;transform:translateX(-50%);background:var(--warn);color:#000;font-size:10px;font-weight:800;padding:1px 7px;border-radius:99px;display:none;white-space:nowrap}
.vf-reticle.held .hold-pill{display:block}
.vf-reticle.held .box{border-style:solid;border-color:var(--warn)}

.meter-card{background:var(--bg-soft);border:1px solid var(--line);border-radius:14px;padding:11px 12px;margin-top:10px;width:100%;max-width:100%;min-width:0;overflow:hidden}
.lm-hero{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);gap:8px;margin:8px 0;width:100%}
.lm-tile{background:var(--bg-elev);border:1px solid var(--line);border-radius:12px;padding:9px 10px;display:flex;flex-direction:column;justify-content:center;min-width:0;overflow:hidden}
.lm-tile.pri{border-color:var(--accent-ring);background:linear-gradient(135deg,var(--accent-soft),var(--bg-elev))}
.lm-lbl{font-size:10.5px;color:var(--muted);font-weight:600;display:flex;align-items:center;justify-content:space-between;gap:4px}
.lm-big{font-size:22px;font-weight:800;letter-spacing:-.5px;font-variant-numeric:tabular-nums;line-height:1.15;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lm-big.warn{color:var(--danger)}
.lm-sub{font-size:11px;color:var(--muted);font-family:ui-monospace,monospace;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.lm-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;margin-top:6px;width:100%}
.lm-field{display:flex;align-items:center;gap:4px;background:var(--bg-elev);border:1px solid var(--line);border-radius:10px;padding:4px 7px;min-width:0;overflow:hidden}
.lm-field label{font-size:11px;color:var(--muted);font-weight:700;white-space:nowrap}
.lm-field select{border:none;background:transparent;padding:3px 2px;font-size:12px;font-weight:700;min-width:0;width:100%}
.recip{display:flex;gap:5px;width:100%;max-width:100%;overflow-x:auto;padding:6px 0 2px;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.recip::-webkit-scrollbar{display:none}
.recip-item{flex:0 0 auto;background:var(--bg-elev);border:1px solid var(--line);border-radius:9px;padding:5px 8px;text-align:center;cursor:pointer;min-width:56px;transition:all .12s}
.recip-item.active{border-color:var(--accent);background:var(--accent-soft)}
.recip-item .rf{font-size:10.5px;font-weight:700;color:var(--muted)}
.recip-item.active .rf{color:var(--accent)}
.recip-item .rt{font-size:12px;font-weight:800;font-variant-numeric:tabular-nums;margin-top:1px}
.ev-scale{position:relative;height:20px;margin:6px 0 3px;display:flex;align-items:center;justify-content:space-between;font-size:10px;font-family:ui-monospace,monospace;color:var(--muted);padding:0 4px}
.ev-track{position:absolute;left:8px;right:8px;top:50%;height:3px;background:linear-gradient(90deg,#3b82f6 0%,#22c55e 50%,#ef4444 100%);border-radius:99px;opacity:.45;transform:translateY(-50%)}
.ev-needle{position:absolute;top:2px;bottom:2px;width:4px;border-radius:99px;background:var(--accent);box-shadow:0 0 8px var(--accent-ring);left:50%;transform:translateX(-50%);transition:left .25s ease}
.hist{display:flex;align-items:flex-end;gap:2px;height:32px;margin-top:5px;padding:2px 0}
.hist i{flex:1;display:block;border-radius:3px 3px 0 0;background:var(--accent);opacity:.78;min-height:2px;transition:height .2s}
.hist i:first-child{background:#64748b}
.hist i:last-child{background:var(--warn)}

/* Shutter Dock */
.dock{display:flex;align-items:center;justify-content:space-evenly;padding:12px 4px 6px;gap:12px}
.shutter{width:70px;height:70px;border-radius:50%;border:3.5px solid var(--text);background:transparent;display:flex;align-items:center;justify-content:center;cursor:pointer;transition:transform .1s}
.shutter:active{transform:scale(.9)}
.shutter span{width:54px;height:54px;border-radius:50%;background:var(--text)}
.recbtn{width:58px;height:58px;border-radius:50%;border:3px solid var(--danger);background:rgba(239,68,68,.12);display:flex;align-items:center;justify-content:center;cursor:pointer;transition:.15s}
.recbtn span{width:24px;height:24px;border-radius:50%;background:var(--danger);transition:.18s}
.recbtn.on span{width:20px;height:20px;border-radius:5px}
.round-act{width:48px;height:48px;border-radius:50%;border:1px solid var(--line-strong);background:var(--bg-soft);color:var(--text);font-size:17px;display:flex;align-items:center;justify-content:center;cursor:pointer;transition:.15s}
.round-act.amber{background:rgba(245,158,11,.2);border-color:var(--warn);color:var(--warn);box-shadow:0 0 18px rgba(245,158,11,.35)}

/* Storage & File Manager */
.bar{height:7px;border-radius:99px;background:var(--bg-soft);overflow:hidden;margin:6px 0}
.bar div{height:100%;border-radius:99px;background:var(--accent);transition:width .3s}
.bar div.sd{background:var(--ok)}
.fitem{display:flex;align-items:center;gap:10px;padding:9px 4px;border-bottom:1px solid var(--line)}
.fitem:last-child{border-bottom:none}
.fico{width:36px;height:36px;border-radius:11px;background:var(--accent-soft);color:var(--accent);display:flex;align-items:center;justify-content:center;font-size:15px;flex-shrink:0}
.fico.dir{background:rgba(245,158,11,.15);color:var(--warn)}
.fico.vid{background:rgba(239,68,68,.15);color:var(--danger)}
.fico.raw{background:rgba(168,85,247,.16);color:#a855f7}
.fmeta{flex:1;min-width:0;cursor:pointer}
.fname{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fsub{font-size:11px;color:var(--muted);margin-top:2px}

/* Interactive Desktop Canvas */
.desk-stage{position:relative;width:100%;max-width:100%;min-width:0;background:#000;border-radius:14px;overflow:hidden;border:1px solid var(--line);touch-action:none;cursor:crosshair;min-height:200px;display:flex;align-items:center;justify-content:center}
.desk-stage img{width:100%;max-width:100%;height:auto;display:block;user-select:none;-webkit-user-drag:none}
.tap-ring{position:absolute;width:26px;height:26px;border:2px solid var(--accent);border-radius:50%;transform:translate(-50%,-50%) scale(.4);pointer-events:none;opacity:0;transition:all .28s ease}
.tap-ring.pop{opacity:1;transform:translate(-50%,-50%) scale(1.25)}

/* Real PTY Terminal */
.pty-wrap{background:#0b0f17;border:1px solid var(--line-strong);border-radius:14px;overflow:hidden;display:flex;flex-direction:column;width:100%;max-width:100%;min-width:0}
.pty-screen{margin:0;padding:10px;font-family:"JetBrains Mono","SF Mono",Menlo,Consolas,monospace;font-size:12.5px;line-height:1.38;color:#e2e8f0;height:52vh;min-height:260px;overflow:auto;white-space:pre;outline:none;tab-size:8}
.pty-bar{display:flex;gap:5px;padding:7px 8px;background:#111827;border-top:1px solid rgba(255,255,255,.08);overflow-x:auto;scrollbar-width:none}
.pty-bar::-webkit-scrollbar{display:none}
.kbtn{background:#1f2937;color:#e5e7eb;border:1px solid rgba(255,255,255,.12);border-radius:8px;padding:6px 10px;font-size:11.5px;font-weight:700;cursor:pointer;white-space:nowrap;font-family:ui-monospace,monospace}
.kbtn.latch{background:var(--accent);border-color:var(--accent);color:#fff}
.pty-in-row{display:flex;gap:6px;padding:7px 8px;background:#0f1520;border-top:1px solid rgba(255,255,255,.06)}
.pty-in-row input{background:#1b2434;color:#f8fafc;border-color:rgba(255,255,255,.14);font-family:ui-monospace,monospace}

/* Lightbox Modal */
.modal{position:fixed;inset:0;z-index:110;background:rgba(4,7,14,.92);backdrop-filter:blur(10px);display:none;flex-direction:column;padding:14px}
.modal.open{display:flex}
.modal-b{flex:1;display:flex;align-items:center;justify-content:center;overflow:auto}
.modal-b img,.modal-b video{max-width:100%;max-height:80vh;border-radius:12px;background:#000}

/* Bottom Navigation */
.bnav{position:fixed;bottom:0;left:0;right:0;z-index:60;background:var(--bg-glass);backdrop-filter:blur(20px);-webkit-backdrop-filter:blur(20px);border-top:1px solid var(--line);display:grid;grid-template-columns:repeat(5,1fr);padding:6px 4px calc(7px + env(safe-area-inset-bottom))}
.bnav button{background:none;border:none;color:var(--muted);display:flex;flex-direction:column;align-items:center;gap:3px;font-size:10.5px;font-weight:700;padding:4px 0;cursor:pointer;transition:color .15s}
.bnav button i{font-size:18px}
.bnav button.active{color:var(--accent)}

.net-row{display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-bottom:1px solid var(--line);cursor:pointer;border-radius:10px}
.net-row:hover{background:var(--bg-soft)}
</style>
</head>
<body>

<header class="topbar">
  <div class="brand">
    <div id="brandIc" class="brand-ic"><i class="fa-solid fa-camera"></i></div>
    <span>小默 Studio</span>
  </div>
  <div class="status-strip">
    <span id="stStore" class="chip-stat ok"><i class="fa-solid fa-hard-drive"></i><b>本机</b></span>
    <span id="stBatt" class="chip-stat"><i class="fa-solid fa-battery-three-quarters"></i><b>--%</b></span>
    <span id="stTemp" class="chip-stat"><i class="fa-solid fa-temperature-half"></i><b>--</b></span>
    <span id="stMem" class="chip-stat"><i class="fa-solid fa-memory"></i><b>--</b></span>
    <button class="ibtn sm sq" title="主题与强调色" onclick="toggleThemePop()"><i class="fa-solid fa-palette"></i></button>
  </div>
</header>

<!-- Theme & Accent Popover -->
<div id="themePop" class="pop">
  <div class="card-h" style="margin-bottom:8px">
    <div class="card-t"><i class="fa-solid fa-swatchbook"></i>外观与强调色</div>
    <button class="ibtn sm sq" onclick="toggleThemePop()"><i class="fa-solid fa-xmark"></i></button>
  </div>
  <div class="seg" style="width:100%;justify-content:space-between">
    <button id="tm-auto" onclick="setTheme('auto')" style="flex:1;justify-content:center"><i class="fa-solid fa-circle-half-stroke"></i>自动</button>
    <button id="tm-light" onclick="setTheme('light')" style="flex:1;justify-content:center"><i class="fa-solid fa-sun"></i>浅色</button>
    <button id="tm-dark" onclick="setTheme('dark')" style="flex:1;justify-content:center"><i class="fa-solid fa-moon"></i>深色</button>
  </div>
  <div class="muted" style="margin-top:10px">强调色 (支持自定义)</div>
  <div id="swatchGrid" class="swatches"></div>
  <div class="row" style="margin-top:10px">
    <span class="muted">自定义色板</span>
    <input id="customColor" type="color" value="#2563eb" oninput="setAccent(this.value)" style="height:32px;width:48px;padding:2px;flex:0;border-radius:8px;cursor:pointer">
  </div>
</div>

<div id="toast"></div>

<main class="shell">

<!-- ================= TAB 1: CAMERA STUDIO ================= -->
<section id="tab-cam" class="page active">
  <div class="cam-layout">
    <div class="card" style="padding:10px">
      <div class="vf">
        <img id="vfImg" style="display:none" alt="实时画面">
        <div id="vfReticle" class="vf-reticle">
          <div class="box"><span class="hold-pill"><i class="fa-solid fa-lock"></i> HOLD</span><div class="cross"></div></div>
        </div>
        <div id="vfEmpty" class="muted" style="text-align:center;padding:20px;cursor:pointer" onclick="toggleLiveStream()">
          <i class="fa-solid fa-video-slash" style="font-size:28px;margin-bottom:8px;display:block;opacity:.55"></i>
          <div id="vfEmptyTxt">实时预览流已关闭</div>
          <button class="ibtn sm pri" style="margin-top:10px"><i class="fa-solid fa-video"></i>开启实时预览</button>
        </div>
        <div class="vf-hud">
          <div class="vf-top">
            <div style="display:flex;gap:5px;flex-wrap:wrap">
              <span id="hudState" class="htag"><i class="fa-solid fa-circle-dot"></i>就绪</span>
              <span id="hudRate" class="htag"><i class="fa-solid fa-gauge-high"></i>--</span>
              <span id="hudRec" class="htag rec" style="display:none"><i class="fa-solid fa-record-vinyl"></i><span id="recTimer">00:00</span></span>
            </div>
            <div style="display:flex;gap:5px;align-items:center">
              <button id="btnStreamTog" class="ibtn sm ok" title="预览流开关" onclick="toggleLiveStream()"><i class="fa-solid fa-video"></i><span>流开</span></button>
              <select id="liveRes" onchange="applyLiveMode()" title="预览分辨率 (不限码率·最大帧率)" style="background:rgba(8,12,20,.78);color:#fff;border:1px solid rgba(255,255,255,.22);border-radius:9px;padding:4px 7px;font-size:11px;flex:0;min-width:auto">
                <option value="160">160p 极速</option>
                <option value="240" selected>240p 流畅</option>
                <option value="352">352p 高清</option>
                <option value="480">480p 超清</option>
              </select>
              <button id="btnCamPwr" class="ibtn sm sq" title="休眠/唤醒相机" onclick="toggleCamPower()" style="background:rgba(8,12,20,.74);color:#fff;border-color:rgba(255,255,255,.2)"><i class="fa-solid fa-power-off"></i></button>
            </div>
          </div>
          <div class="vf-bot">
            <span id="hudFmt" class="htag"><i class="fa-solid fa-film"></i>1080p 20M</span>
            <button id="btnMeterTog" class="ibtn sm on" title="专业测光表" onclick="toggleMeter()" style="background:rgba(8,12,20,.74);color:#fff;border-color:rgba(255,255,255,.2)"><i class="fa-solid fa-sun"></i>测光表</button>
          </div>
        </div>
      </div>

      <!-- Pro External Camera Light Meter + Exposure Calculator + 16-bin Histogram -->
      <div id="meterBox" class="meter-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;max-width:100%">
          <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;max-width:100%">
            <div class="seg" style="padding:2px">
              <button id="lm-matrix" onclick="setLmMode('matrix')" style="padding:4px 8px;font-size:11px"><i class="fa-solid fa-border-all"></i>平均</button>
              <button id="lm-center" class="active" onclick="setLmMode('center')" style="padding:4px 8px;font-size:11px"><i class="fa-regular fa-circle-dot"></i>中央</button>
              <button id="lm-spot" onclick="setLmMode('spot')" style="padding:4px 8px;font-size:11px"><i class="fa-solid fa-crosshairs"></i>点测</button>
            </div>
            <button id="btnLmHold" class="ibtn sm" title="锁定当前测光值 (HOLD)" onclick="toggleLmHold()"><i class="fa-solid fa-lock-open"></i>HOLD</button>
          </div>
          <div class="seg" style="padding:2px">
            <button id="lp-av" class="active" onclick="setLmPrio('av')" style="padding:4px 8px;font-size:11px">Av 光圈优先</button>
            <button id="lp-tv" onclick="setLmPrio('tv')" style="padding:4px 8px;font-size:11px">Tv 快门优先</button>
          </div>
        </div>

        <div class="lm-hero">
          <div class="lm-tile">
            <div class="lm-lbl"><span>实测照度 (EV100)</span><span id="lmLux">-- lx</span></div>
            <div id="lmEv100" class="lm-big">EV --</div>
            <div id="lmSensor" class="lm-sub">S5K3L8 等待测光...</div>
          </div>
          <div class="lm-tile pri">
            <div class="lm-lbl"><span id="lmRecLbl">外接相机建议快门</span><span id="lmRecPair" style="color:var(--accent);font-weight:700">--</span></div>
            <div id="lmRecVal" class="lm-big">--</div>
            <div id="lmRecSub" class="lm-sub">ISO 400 · 无 ND</div>
          </div>
        </div>

        <div class="lm-grid">
          <div class="lm-field">
            <label>目标ISO</label>
            <select id="lmIso" onchange="onLmParamChange()">
              <option value="25">25</option><option value="50">50</option><option value="64">64</option>
              <option value="100">100</option><option value="125">125</option><option value="160">160</option>
              <option value="200">200</option><option value="250">250</option><option value="400" selected>400</option>
              <option value="800">800</option><option value="1600">1600</option><option value="3200">3200</option><option value="6400">6400</option>
            </select>
          </div>
          <div id="lmApBox" class="lm-field">
            <label>光圈</label>
            <select id="lmAp" onchange="onLmParamChange()">
              <option value="1.0">f/1.0</option><option value="1.2">f/1.2</option><option value="1.4">f/1.4</option>
              <option value="1.8">f/1.8</option><option value="2.0">f/2.0</option><option value="2.8" selected>f/2.8</option>
              <option value="3.5">f/3.5</option><option value="4.0">f/4.0</option><option value="5.6">f/5.6</option>
              <option value="8.0">f/8.0</option><option value="11">f/11</option><option value="16">f/16</option><option value="22">f/22</option>
            </select>
          </div>
          <div id="lmTvBox" class="lm-field" style="display:none">
            <label>快门</label>
            <select id="lmTv" onchange="onLmParamChange()">
              <option value="4">4"</option><option value="2">2"</option><option value="1">1"</option>
              <option value="0.5">1/2</option><option value="0.25">1/4</option><option value="0.125">1/8</option>
              <option value="0.0667">1/15</option><option value="0.0333">1/30</option><option value="0.0167">1/60</option>
              <option value="0.008" selected>1/125</option><option value="0.004">1/250</option><option value="0.002">1/500</option>
              <option value="0.001">1/1000</option><option value="0.0005">1/2000</option><option value="0.00025">1/4000</option>
            </select>
          </div>
          <div class="lm-field">
            <label>ND滤镜</label>
            <select id="lmNd" onchange="onLmParamChange()">
              <option value="0" selected>无 (0 EV)</option>
              <option value="1">ND2 (-1)</option><option value="2">ND4 (-2)</option>
              <option value="3">ND8 (-3)</option><option value="4">ND16 (-4)</option>
              <option value="6">ND64 (-6)</option><option value="10">ND1000 (-10)</option>
            </select>
          </div>
          <div class="lm-field" style="justify-content:space-between">
            <label>校准</label>
            <div style="display:flex;align-items:center;gap:2px;min-width:0">
              <button class="ibtn sm sq" style="height:24px;width:24px;min-width:24px" onclick="nudgeLmCal(-0.1)"><i class="fa-solid fa-minus"></i></button>
              <span id="lmCalVal" style="font-size:11px;font-weight:700;font-family:monospace;min-width:28px;text-align:center;cursor:pointer" title="点击归零" onclick="setLmCal(0)">0.0</span>
              <button class="ibtn sm sq" style="height:24px;width:24px;min-width:24px" onclick="nudgeLmCal(0.1)"><i class="fa-solid fa-plus"></i></button>
            </div>
          </div>
        </div>

        <!-- Reciprocity Equivalent Table -->
        <div id="lmRecip" class="recip"></div>

        <!-- Internal Camera Exposure Meter + 16-bin Histogram -->
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;max-width:100%;margin-top:8px;padding-top:8px;border-top:1px solid var(--line)">
          <div style="display:flex;align-items:center;gap:6px;font-size:11.5px;font-weight:700">
            <i class="fa-solid fa-sliders" style="color:var(--accent)"></i>
            <span id="mZone">测光中...</span>
            <span id="mEvVal" class="muted" style="font-family:monospace">0.0 EV</span>
          </div>
          <div style="display:flex;gap:4px;align-items:center">
            <span id="mClip" class="muted" style="font-size:10.5px">高光 0% · 暗部 0%</span>
            <button class="ibtn sm sq" title="本机EV -1" onclick="nudgeEv(-1)"><i class="fa-solid fa-minus"></i></button>
            <button class="ibtn sm sq" title="本机EV 0" onclick="setKey('camera.ev',0)"><i class="fa-solid fa-0"></i></button>
            <button class="ibtn sm sq" title="本机EV +1" onclick="nudgeEv(1)"><i class="fa-solid fa-plus"></i></button>
          </div>
        </div>
        <div class="ev-scale">
          <div class="ev-track"></div>
          <div id="evNeedle" class="ev-needle"></div>
          <span>-3</span><span>-2</span><span>-1</span><span>0</span><span>+1</span><span>+2</span><span>+3</span>
        </div>
        <div id="histBars" class="hist"></div>
      </div>

      <!-- Shutter & Tactile Controls -->
      <div class="dock">
        <button id="btnTorch" class="round-act" title="AW3648 主灯手电筒 (机身5连击)" onclick="act('torch_toggle')"><i class="fa-solid fa-flashlight fa-bolt"></i></button>
        <button class="shutter" title="拍照 (自动3A预闪测光)" onclick="doPhoto()"><span></span></button>
        <button id="btnRec" class="recbtn" title="开始/停止 硬件H.264录像" onclick="doRecToggle()"><span></span></button>
        <button class="round-act" title="相册文件" onclick="switchTab('files')"><i class="fa-regular fa-images"></i></button>
      </div>

      <div class="row" style="justify-content:center">
        <button id="bRaw" class="ibtn sm" onclick="toggleBool('camera.raw_dng')"><i class="fa-solid fa-file-image"></i>RAW</button>
        <button id="bFlat" class="ibtn sm" onclick="toggleBool('camera.video_flat')"><i class="fa-solid fa-wand-magic-sparkles"></i>Flat/Log</button>
        <button id="bAud" class="ibtn sm" onclick="toggleBool('camera.video_audio')"><i class="fa-solid fa-microphone"></i>AAC</button>
      </div>
    </div>

    <div>
      <!-- AW3648 Main Flash & Torch -->
      <div class="card">
        <div class="card-h">
          <div class="card-t"><i class="fa-solid fa-bolt"></i>主闪光灯 / 手电筒 (AW3648)</div>
          <span class="muted">拍照自动预闪测光</span>
        </div>
        <div class="seg" style="width:100%;margin-bottom:10px">
          <button id="fl-off" onclick="setKey('camera.flash','off')" style="flex:1;justify-content:center"><i class="fa-solid fa-ban"></i>关</button>
          <button id="fl-auto" onclick="setKey('camera.flash','auto')" style="flex:1;justify-content:center"><i class="fa-solid fa-bolt"></i>自动</button>
          <button id="fl-on" onclick="setKey('camera.flash','on')" style="flex:1;justify-content:center"><i class="fa-solid fa-bolt-lightning"></i>强制</button>
          <button id="fl-torch" onclick="setKey('camera.flash','torch')" style="flex:1;justify-content:center"><i class="fa-solid fa-lightbulb"></i>常亮</button>
        </div>
        <div class="row">
          <i class="fa-solid fa-sun muted"></i>
          <input type="range" id="camTorchBr" min="10" max="100" step="5" value="60" oninput="$('torchPct').textContent=this.value+'%'" onchange="setKey('camera.torch_brightness',Number(this.value))">
          <span id="torchPct" style="font-size:12px;font-weight:700;min-width:36px;text-align:right">60%</span>
          <button class="ibtn sm warn sq" title="常亮开" onclick="act('torch_on')"><i class="fa-solid fa-lightbulb"></i></button>
          <button class="ibtn sm sq" title="手电关" onclick="act('torch_off')"><i class="fa-regular fa-lightbulb"></i></button>
        </div>
      </div>

      <!-- Pro Capture Parameters -->
      <div class="card">
        <div class="card-h">
          <div class="card-t"><i class="fa-solid fa-camera-rotate"></i>拍摄参数与存储路由</div>
          <span id="saveDirTag" class="muted">自动优先SD卡</span>
        </div>
        <div class="grid2" style="margin-bottom:8px">
          <select id="camStorage" onchange="setKey('camera.storage',this.value)">
            <option value="auto">存储: 有卡录卡/无卡本机</option>
            <option value="extsd">存储: 优先外置SD卡</option>
            <option value="internal">存储: 仅存本机</option>
          </select>
          <select id="camRes" onchange="setKey('camera.video_res',this.value)">
            <option value="1920x1080">录像: 1080p H.264</option>
            <option value="1280x720">录像: 720p H.264</option>
          </select>
          <select id="camBr" onchange="setKey('camera.video_bitrate',Number(this.value))">
            <option value="8000000">8 Mbps</option><option value="12000000">12 Mbps</option>
            <option value="16000000">16 Mbps</option><option value="20000000">20 Mbps</option>
            <option value="25000000">25 Mbps</option><option value="30000000">30 Mbps</option>
          </select>
          <select id="camPhotoRes" onchange="setKey('camera.photo_res',this.value)">
            <option value="4160x3120">照片 13MP (4:3)</option>
            <option value="4608x2592">照片 12MP (16:9)</option>
            <option value="3264x2448">照片 8MP</option>
          </select>
        </div>
        <div class="grid3">
          <select id="camIso" onchange="setKey('camera.iso',this.value)">
            <option value="auto">ISO 自动</option><option>100</option><option>200</option><option>400</option><option>800</option><option>1600</option>
          </select>
          <select id="camEv" onchange="setKey('camera.ev',Number(this.value))">
            <option value="-3">EV -3</option><option value="-2">EV -2</option><option value="-1">EV -1</option>
            <option value="0">EV 0</option><option value="1">EV +1</option><option value="2">EV +2</option><option value="3">EV +3</option>
          </select>
          <select id="camWb" onchange="setKey('camera.wb',this.value)">
            <option value="auto">WB 自动</option><option value="daylight">日光</option>
            <option value="cloudy-daylight">阴天</option><option value="incandescent">白炽灯</option><option value="fluorescent">荧光灯</option>
          </select>
        </div>
      </div>

      <!-- Recent Media -->
      <div class="card">
        <div class="card-h">
          <div class="card-t"><i class="fa-solid fa-clock-rotate-left"></i>最近拍摄</div>
          <button class="ibtn sm sq" title="刷新" onclick="loadRecent()"><i class="fa-solid fa-rotate"></i></button>
        </div>
        <div id="recentList" class="muted">加载中...</div>
      </div>
    </div>
  </div>
</section>

<!-- ================= TAB 2: FILES & STORAGE ================= -->
<section id="tab-files" class="page">
  <div class="grid2" style="margin-bottom:12px">
    <div class="card" style="margin-bottom:0">
      <div class="card-h"><div class="card-t"><i class="fa-solid fa-hard-drive"></i>本机存储</div><span id="stIntPct" class="muted">--</span></div>
      <div class="bar"><div id="stIntBar" style="width:0%"></div></div>
      <div id="stIntTxt" class="muted">--</div>
    </div>
    <div class="card" style="margin-bottom:0">
      <div class="card-h">
        <div class="card-t"><i class="fa-solid fa-sd-card"></i>外置 SD 卡</div>
        <div style="display:flex;gap:4px">
          <button class="ibtn sm sq" title="挂载SD卡" onclick="act('sd_mount')"><i class="fa-solid fa-plug"></i></button>
          <button class="ibtn sm sq danger" title="安全弹出" onclick="act('sd_umount')"><i class="fa-solid fa-eject"></i></button>
        </div>
      </div>
      <div class="bar"><div id="stSdBar" class="sd" style="width:0%"></div></div>
      <div id="stSdTxt" class="muted">未插卡</div>
    </div>
  </div>

  <div class="card">
    <div class="card-h">
      <div class="card-t"><i class="fa-solid fa-folder-open"></i>文件管理与传输</div>
      <div style="display:flex;gap:5px">
        <button class="ibtn sm" title="当前相册" onclick="loadFs(activeDcim)"><i class="fa-solid fa-camera"></i></button>
        <button class="ibtn sm" title="本机根目录" onclick="loadFs('/sdcard')"><i class="fa-solid fa-hard-drive"></i></button>
        <button class="ibtn sm" title="外置SD卡" onclick="loadFs('/mnt/extsd')"><i class="fa-solid fa-sd-card"></i></button>
        <button class="ibtn sm" title="/root" onclick="loadFs('/root')"><i class="fa-solid fa-house"></i></button>
      </div>
    </div>
    <div class="row" style="margin-bottom:10px">
      <button class="ibtn sm sq" title="上级目录" onclick="fsUp()"><i class="fa-solid fa-arrow-up"></i></button>
      <input id="fsPath" readonly style="font-family:monospace;font-size:12px">
      <button class="ibtn sm sq" title="新建文件夹" onclick="fsMkdir()"><i class="fa-solid fa-folder-plus"></i></button>
      <button class="ibtn sm sq" title="刷新" onclick="loadFs(curPath)"><i class="fa-solid fa-rotate"></i></button>
      <label class="ibtn sm pri" title="上传文件" style="cursor:pointer">
        <i class="fa-solid fa-upload"></i>
        <input id="upInput" type="file" multiple style="display:none" onchange="doUpload(this.files)">
      </label>
    </div>
    <div id="upBox" style="display:none;margin-bottom:10px">
      <div id="upLbl" class="muted">上传中...</div>
      <div class="bar"><div id="upBar" style="width:0%"></div></div>
    </div>
    <div id="fsList">加载中...</div>
  </div>
</section>

<!-- ================= TAB 3: REAL PTY TERMINAL ================= -->
<section id="tab-pty" class="page">
  <div class="card" style="padding:10px">
    <div class="card-h">
      <div class="card-t"><i class="fa-solid fa-terminal"></i>实时 Linux PTY 终端 <span id="ptyState" class="muted">未连接</span></div>
      <div style="display:flex;gap:5px">
        <button class="ibtn sm sq" title="重新连接 PTY" onclick="connectPty()"><i class="fa-solid fa-plug-circle-bolt"></i></button>
        <button class="ibtn sm sq" title="清屏 (Ctrl+L)" onclick="ptySend('\x0c')"><i class="fa-solid fa-broom"></i></button>
      </div>
    </div>
    <div class="pty-wrap">
      <pre id="ptyScreen" class="pty-screen" tabindex="0"></pre>
      <div class="pty-bar">
        <button id="modCtrl" class="kbtn" onclick="toggleMod('ctrl')">Ctrl</button>
        <button id="modAlt" class="kbtn" onclick="toggleMod('alt')">Alt</button>
        <button class="kbtn" onclick="ptySend('\x1b')">Esc</button>
        <button class="kbtn" onclick="ptySend('\t')">Tab</button>
        <button class="kbtn" onclick="ptySend('\x1b[A')"><i class="fa-solid fa-arrow-up"></i></button>
        <button class="kbtn" onclick="ptySend('\x1b[B')"><i class="fa-solid fa-arrow-down"></i></button>
        <button class="kbtn" onclick="ptySend('\x1b[D')"><i class="fa-solid fa-arrow-left"></i></button>
        <button class="kbtn" onclick="ptySend('\x1b[C')"><i class="fa-solid fa-arrow-right"></i></button>
        <button class="kbtn" onclick="ptySend('\x03')">^C</button>
        <button class="kbtn" onclick="ptySend('\x04')">^D</button>
        <button class="kbtn" onclick="ptySend('\x1a')">^Z</button>
        <button class="kbtn" onclick="ptySend('\x18')">^X</button>
        <button class="kbtn" onclick="ptySend('htop\r')">htop</button>
      </div>
      <div class="pty-in-row">
        <input id="ptyIn" placeholder="在此输入字符或直接点击上方终端键盘输入..." autocomplete="off" autocapitalize="off" spellcheck="false" onkeydown="ptyInputKey(event)">
        <button class="ibtn sm pri sq" title="发送并回车" onclick="ptySendLine()"><i class="fa-solid fa-paper-plane"></i></button>
      </div>
    </div>
  </div>
</section>

<!-- ================= TAB 4: INTERACTIVE DESKTOP & USB WEBCAM ================= -->
<section id="tab-desk" class="page">
  <div class="card" style="padding:10px">
    <div class="card-h">
      <div class="card-t"><i class="fa-solid fa-display"></i>可操作远程桌面 (X11 :1) <span id="deskStatus" class="muted">待机</span></div>
      <div style="display:flex;gap:5px;align-items:center">
        <select id="deskFps" onchange="if(deskLive)startDeskStream()" style="flex:0;min-width:auto;padding:4px 7px;font-size:11.5px;border-radius:9px">
          <option value="2">2 fps</option>
          <option value="5" selected>5 fps</option>
          <option value="8">8 fps</option>
        </select>
        <button id="btnDeskLive" class="ibtn sm ok" onclick="toggleDeskStream()"><i class="fa-solid fa-pause"></i>同步中</button>
        <button class="ibtn sm sq" title="重新连接/刷新" onclick="deskLive?startDeskStream():refreshDeskShot()"><i class="fa-solid fa-rotate"></i></button>
      </div>
    </div>

    <div class="row" style="margin-bottom:8px;justify-content:space-between">
      <div class="seg">
        <button id="dm-click" class="active" onclick="setDeskMode('click')"><i class="fa-solid fa-arrow-pointer"></i>左键</button>
        <button id="dm-rclick" onclick="setDeskMode('rclick')"><i class="fa-solid fa-computer-mouse"></i>右键</button>
        <button id="dm-dblclick" onclick="setDeskMode('dblclick')"><i class="fa-solid fa-hand-pointer"></i>双击</button>
      </div>
      <div style="display:flex;gap:5px">
        <button class="ibtn sm sq" title="向上滚动" onclick="deskScroll(1)"><i class="fa-solid fa-angles-up"></i></button>
        <button class="ibtn sm sq" title="向下滚动" onclick="deskScroll(-1)"><i class="fa-solid fa-angles-down"></i></button>
        <button class="ibtn sm sq" title="桌面设置" onclick="act('launch_settings')"><i class="fa-solid fa-sliders"></i></button>
        <button class="ibtn sm sq" title="应用商店" onclick="act('launch_store')"><i class="fa-solid fa-store"></i></button>
        <button class="ibtn sm sq" title="文件管理器" onclick="act('launch_files')"><i class="fa-solid fa-folder"></i></button>
        <button class="ibtn sm sq" title="桌面终端" onclick="act('launch_term')"><i class="fa-solid fa-terminal"></i></button>
      </div>
    </div>

    <div id="deskStage" class="desk-stage" onclick="onDeskClick(event)" oncontextmenu="onDeskRightClick(event)">
      <img id="deskImg" style="display:none" alt="远程桌面">
      <div id="deskEmpty" class="muted" style="padding:36px;text-align:center">
        <i class="fa-solid fa-desktop" style="font-size:28px;display:block;margin-bottom:8px;opacity:.4"></i>
        点击画面任意位置即可直接操作桌面鼠标
      </div>
      <div id="tapRing" class="tap-ring"></div>
    </div>

    <div class="row" style="margin-top:8px">
      <input id="deskTypeIn" placeholder="向远程桌面输入文字..." onkeydown="if(event.key==='Enter')deskSendText()">
      <button class="ibtn sm pri sq" title="发送文字" onclick="deskSendText()"><i class="fa-solid fa-keyboard"></i></button>
      <button class="ibtn sm" onclick="deskKey('Return')">⏎</button>
      <button class="ibtn sm" onclick="deskKey('BackSpace')"><i class="fa-solid fa-delete-left"></i></button>
      <button class="ibtn sm" onclick="deskKey('Escape')">Esc</button>
      <button class="ibtn sm" onclick="deskKey('Alt+F4')">Alt+F4</button>
    </div>
  </div>

  <div class="grid2">
    <div class="card">
      <div class="card-h">
        <div class="card-t"><i class="fa-solid fa-video"></i>USB 摄像头模式 (:8081)</div>
        <span id="webcamBadge" class="muted">--</span>
      </div>
      <div class="row" style="margin-bottom:8px">
        <button class="ibtn sm ok" onclick="setKey('usb.mode','webcam')"><i class="fa-solid fa-video"></i>开启摄像头</button>
        <button class="ibtn sm" onclick="setKey('usb.mode','mtp')"><i class="fa-solid fa-usb fa-folder"></i>切回MTP</button>
        <button class="ibtn sm sq" title="复制流地址" onclick="copyText('http://192.168.42.129:8081/video')"><i class="fa-regular fa-copy"></i></button>
      </div>
      <div class="muted">RNDIS: <code>http://192.168.42.129:8081/video</code><br>ADB: <code>adb forward tcp:8081 tcp:8081</code></div>
    </div>

    <div class="card">
      <div class="card-h">
        <div class="card-t"><i class="fa-solid fa-robot"></i>VNC / scrcpy / Meow AI</div>
        <span id="vncLan" class="muted" style="font-family:monospace">--</span>
      </div>
      <div class="row" style="margin-bottom:8px">
        <select id="vncGeom" style="max-width:120px"><option>800x480</option><option>1024x600</option><option>1280x720</option><option>1366x768</option><option>1920x1080</option></select>
        <button class="ibtn sm pri sq" title="应用VNC" onclick="saveVnc()"><i class="fa-solid fa-check"></i></button>
        <button class="ibtn sm sq" title="复制热点VNC" onclick="copyText('192.168.50.1:5901')"><i class="fa-regular fa-copy"></i></button>
        <button class="ibtn sm sq" title="复制Meow Token" onclick="copyText(meowTok)"><i class="fa-solid fa-key"></i></button>
      </div>
      <div class="sw-item" style="padding:4px 0">
        <div class="sw-txt">VNC (:5901) / scrcpy / Meow (:8787)</div>
        <div style="display:flex;gap:8px;align-items:center">
          <label class="sw" title="VNC"><input type="checkbox" id="vncEn" onchange="saveVnc()"><span></span></label>
          <label class="sw" title="MeowAgent"><input type="checkbox" id="meowEn" onchange="setKey('meow.enabled',this.checked)"><span></span></label>
        </div>
      </div>
    </div>
  </div>
</section>

<!-- ================= TAB 5: SETTINGS & NETWORK ================= -->
<section id="tab-set" class="page">
  <div class="card">
    <div class="card-h">
      <div class="card-t"><i class="fa-solid fa-wifi"></i>Wi-Fi 配网 (STA)</div>
      <span id="staInfo" class="muted">--</span>
    </div>
    <div class="row" style="margin-bottom:8px">
      <label class="sw"><input type="checkbox" id="wifiEn" onchange="setKey('wifi.enabled',this.checked)"><span></span></label>
      <button class="ibtn sm" onclick="scanWifi()"><i class="fa-solid fa-magnifying-glass"></i>扫描</button>
      <button class="ibtn sm danger sq" title="断开Wi-Fi" onclick="act('wifi_off')"><i class="fa-solid fa-link-slash"></i></button>
    </div>
    <div id="wifiList" style="max-height:170px;overflow:auto;margin-bottom:8px"></div>
    <div class="row">
      <input id="staSsid" placeholder="SSID">
      <input id="staPsk" type="password" placeholder="密码">
      <button class="ibtn sm ok sq" title="连接并保存" onclick="connectWifi()"><i class="fa-solid fa-check"></i></button>
    </div>
  </div>

  <div class="card">
    <div class="card-h">
      <div class="card-t"><i class="fa-solid fa-tower-broadcast"></i>并发热点与 NAT (p2p0)</div>
      <span id="apBadge" class="muted">--</span>
    </div>
    <div class="sw-item"><div class="sw-txt">启用并发热点<small>192.168.50.1:8080 离线直连</small></div><label class="sw"><input type="checkbox" id="apEn"><span></span></label></div>
    <div class="sw-item"><div class="sw-txt">NAT 共享 Wi-Fi 上网</div><label class="sw"><input type="checkbox" id="natEn"><span></span></label></div>
    <div class="row" style="margin-top:8px">
      <input id="apSsid" placeholder="热点名">
      <input id="apPsk" placeholder="密码(>=8位)">
      <select id="apChan" style="max-width:88px"><option value="auto">auto</option><option>1</option><option>6</option><option>11</option></select>
      <button class="ibtn sm pri sq" title="保存热点" onclick="saveAp()"><i class="fa-solid fa-check"></i></button>
    </div>
  </div>

  <div class="card">
    <div class="card-h">
      <div class="card-t"><i class="fa-solid fa-sun"></i>环形跑马灯 (AW9120)</div>
      <span class="muted">录像时自动柔和常亮不频闪</span>
    </div>
    <div class="sw-item"><div class="sw-txt">跑马灯总开关</div><label class="sw"><input type="checkbox" id="ledEn" onchange="setKey('led.enabled',this.checked)"><span></span></label></div>
    <div class="sw-item"><div class="sw-txt">待机自动熄灭省电</div><label class="sw"><input type="checkbox" id="ledIdleOff" onchange="setKey('led.idle_off',this.checked)"><span></span></label></div>
    <div class="row" style="margin-top:8px">
      <select id="ledMode" onchange="setKey('led.mode',this.value)">
        <option value="auto">自动状态指示</option><option value="comet">彗星拖尾</option>
        <option value="dual">双彗星</option><option value="radar">雷达扫描</option>
        <option value="wave">波浪环</option><option value="breathe">呼吸灯</option>
        <option value="battery">电量环</option><option value="solid">柔和常亮</option><option value="off">关闭</option>
      </select>
      <input type="range" id="ledBr" min="15" max="255" step="5" value="140" onchange="setKey('led.brightness',Number(this.value))">
      <button class="ibtn sm sq" title="演示动画" onclick="act('led_demo')"><i class="fa-solid fa-wand-sparkles"></i></button>
    </div>
  </div>

  <div class="card">
    <div class="card-h">
      <div class="card-t"><i class="fa-solid fa-microchip"></i>系统、USB 与电源</div>
      <div style="display:flex;gap:5px">
        <button class="ibtn sm sq" title="网络校时" onclick="act('time_sync')"><i class="fa-solid fa-clock"></i></button>
        <button class="ibtn sm sq" title="重启" onclick="if(confirm('确定重启相机？'))act('reboot')"><i class="fa-solid fa-rotate-right"></i></button>
        <button class="ibtn sm sq danger" title="安全关机" onclick="if(confirm('确定安全关机？'))act('poweroff')"><i class="fa-solid fa-power-off"></i></button>
      </div>
    </div>
    <div class="row" style="margin-bottom:8px">
      <div class="muted" style="width:100%;display:flex;justify-content:space-between">
        <span><i class="fa-solid fa-microchip" style="color:var(--accent)"></i> CPU 核心与性能调度 (4×A53)</span>
        <b id="cpuLiveInfo" style="color:var(--text);font-family:monospace">--</b>
      </div>
      <div class="seg" style="width:100%">
        <button id="cm-auto" onclick="setKey('system.cpu_mode','auto')" style="flex:1;justify-content:center">智能 1-4核</button>
        <button id="cm-dual" onclick="setKey('system.cpu_mode','dual')" style="flex:1;justify-content:center">双核</button>
        <button id="cm-quad" onclick="setKey('system.cpu_mode','quad')" style="flex:1;justify-content:center">四核常驻</button>
        <button id="cm-perf" onclick="setKey('system.cpu_mode','perf')" style="flex:1;justify-content:center"><i class="fa-solid fa-fire"></i>满血</button>
      </div>
    </div>
    <div class="grid2" style="margin-bottom:8px">
      <select id="usbMode"><option value="mtp">USB: MTP+ADB</option><option value="webcam">USB: 摄像头 (:8081)</option><option value="adb">USB: ADB</option><option value="rndis">USB: RNDIS网卡</option></select>
      <select id="mirror"><option value="tuna">APT: 清华源</option><option value="aliyun">APT: 阿里云</option><option value="ustc">APT: 中科大</option><option value="official">APT: 官方</option></select>
    </div>
    <div class="row" style="margin-bottom:8px">
      <select id="tz"><option>Asia/Shanghai</option><option>UTC</option><option>Asia/Tokyo</option></select>
      <button class="ibtn sm pri" onclick="saveSys()"><i class="fa-solid fa-floppy-disk"></i>应用系统项</button>
    </div>
    <div class="sw-item"><div class="sw-txt">机身单键手势<small>1×拍/停 · 2×录 · 3×热点 · 5×手电 · 长按2s休眠 · 5.5s关机</small></div><label class="sw"><input type="checkbox" id="keysEn" onchange="setKey('keys.enabled',this.checked)"><span></span></label></div>
    <div class="sw-item"><div class="sw-txt">原生 USB MTP / OpenSSH / ZRAM</div>
      <div style="display:flex;gap:8px">
        <label class="sw" title="MTP"><input type="checkbox" id="mtpEn" onchange="setKey('mtp.enabled',this.checked)"><span></span></label>
        <label class="sw" title="SSH"><input type="checkbox" id="sshEn" onchange="setKey('ssh.enabled',this.checked)"><span></span></label>
        <label class="sw" title="ZRAM"><input type="checkbox" id="zramEn" onchange="setKey('system.zram_enabled',this.checked)"><span></span></label>
      </div>
    </div>
    <div class="muted" style="margin-top:8px"><i class="fa-solid fa-shield-halved" style="color:var(--ok)"></i> 自愈保护已就绪：`/system/etc/xiaomo/debian.tar.xz` (146 MiB)，按 RESET 清盘后开机自动修复。</div>
  </div>
</section>

</main>

<!-- Fullscreen Media Lightbox -->
<div id="mediaModal" class="modal">
  <div class="row" style="justify-content:space-between;margin-bottom:10px">
    <div id="mTitle" style="color:#fff;font-size:13px;font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"></div>
    <div style="display:flex;gap:6px">
      <a id="mDl" class="ibtn sm ok sq" download title="下载"><i class="fa-solid fa-download"></i></a>
      <button class="ibtn sm danger sq" title="关闭" onclick="closeModal()"><i class="fa-solid fa-xmark"></i></button>
    </div>
  </div>
  <div id="mBody" class="modal-b"></div>
</div>

<!-- Bottom Icon Navigation -->
<nav class="bnav">
  <button id="nav-cam" class="active" onclick="switchTab('cam')"><i class="fa-solid fa-camera"></i><span>相机</span></button>
  <button id="nav-files" onclick="switchTab('files')"><i class="fa-solid fa-folder-open"></i><span>文件</span></button>
  <button id="nav-pty" onclick="switchTab('pty')"><i class="fa-solid fa-terminal"></i><span>终端</span></button>
  <button id="nav-desk" onclick="switchTab('desk')"><i class="fa-solid fa-display"></i><span>桌面</span></button>
  <button id="nav-set" onclick="switchTab('set')"><i class="fa-solid fa-gear"></i><span>设置</span></button>
</nav>

<script>
const $=id=>document.getElementById(id);
const SWATCHES=['#2563eb','#10b981','#f59e0b','#f43f5e','#8b5cf6','#06b6d4','#ea580c','#ec4899','#14b8a6','#64748b'];
let toastT=null, lastStatus=null, curTab='cam', curPath='/sdcard/DCIM/Camera', activeDcim='/sdcard/DCIM/Camera';
let recInt=null, recStart=0, meterInt=null, meterOn=true, deskLive=false, deskMode='click', meowTok='';
let streamOn=(localStorage.getItem('xm_stream_on')!=='0');
let lmMode=localStorage.getItem('xm_lm_mode')||'center';
let lmPrio=localStorage.getItem('xm_lm_prio')||'av';
let lmCal=parseFloat(localStorage.getItem('xm_lm_cal')||'0')||0;
let lmHeld=false, lmHeldData=null, lastMeterData=null;

// ---------- Theme & Accent ----------
function hexToRgb(h){h=h.replace('#','');return [parseInt(h.slice(0,2),16)||37,parseInt(h.slice(2,4),16)||99,parseInt(h.slice(4,6),16)||235];}
function setTheme(m){
  document.documentElement.setAttribute('data-theme', m);
  localStorage.setItem('xm_theme', m);
  ['auto','light','dark'].forEach(k=>$('tm-'+k).classList.toggle('active', k===m));
}
function setAccent(hex){
  const [r,g,b]=hexToRgb(hex);
  const st=document.documentElement.style;
  st.setProperty('--accent', hex);
  st.setProperty('--accent-soft', `rgba(${r},${g},${b},.15)`);
  st.setProperty('--accent-ring', `rgba(${r},${g},${b},.42)`);
  localStorage.setItem('xm_accent', hex);
  $('customColor').value = hex;
  document.querySelectorAll('.swatch').forEach(el=>el.classList.toggle('active', el.dataset.c===hex));
}
function initTheme(){
  const sg=$('swatchGrid');
  SWATCHES.forEach(c=>{
    const b=document.createElement('button');
    b.className='swatch'; b.style.background=c; b.dataset.c=c;
    b.onclick=()=>setAccent(c);
    sg.appendChild(b);
  });
  setTheme(localStorage.getItem('xm_theme')||'auto');
  setAccent(localStorage.getItem('xm_accent')||'#2563eb');
}
function toggleThemePop(){ $('themePop').classList.toggle('open'); }
document.addEventListener('click', e=>{
  const p=$('themePop');
  if(p.classList.contains('open') && !p.contains(e.target) && !e.target.closest('[title="主题与强调色"]')) p.classList.remove('open');
});

function toast(msg, ms=2400){
  const t=$('toast'); t.innerHTML='<i class="fa-solid fa-circle-info" style="color:var(--accent)"></i><span>'+esc(msg)+'</span>';
  t.classList.add('show'); clearTimeout(toastT); toastT=setTimeout(()=>t.classList.remove('show'), ms);
}
function esc(s){return String(s||'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));}
function fmtB(b){if(!b||b<=0)return'0 B';const u=['B','KB','MB','GB'];let i=0,v=Number(b);while(v>=1024&&i<3){v/=1024;i++;}return v.toFixed(i>=2?2:(i===1?1:0))+' '+u[i];}
async function api(url, body){
  const r = await fetch(url, body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
  return await r.json();
}
function copyText(t){
  if(!t)return;
  if(navigator.clipboard) navigator.clipboard.writeText(t).then(()=>toast('已复制'));
  else{const a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();document.execCommand('copy');a.remove();toast('已复制');}
}

// ---------- Navigation ----------
function switchTab(t){
  curTab=t;
  document.querySelectorAll('.page').forEach(p=>p.classList.remove('active'));
  document.querySelectorAll('.bnav button').forEach(b=>b.classList.remove('active'));
  $('tab-'+t).classList.add('active');
  $('nav-'+t).classList.add('active');
  if(t==='cam'){ applyLiveMode(); startMeterLoop(); }
  else { stopLiveStream(); stopMeterLoop(); }
  if(t==='files') loadFs(curPath);
  if(t==='pty' && !ptyWs) connectPty();
  if(t==='desk') startDeskStream();
  else stopDeskStream();
}

// ---------- Live Status ----------
async function loadStatus(){
  try{
    const d = await api('/api/status');
    lastStatus = d;
    const c=d.cfg, cc=c.camera||{}, si=d.storage_info||{};
    activeDcim = si.active_dir || '/sdcard/DCIM/Camera';
    if(curPath==='/sdcard/DCIM/Camera' && si.active==='extsd') curPath=activeDcim;
    meowTok = d.meow_token || (c.meow&&c.meow.token) || '';

    const b=d.battery||{};
    $('stBatt').innerHTML = `<i class="fa-solid ${b.status==='Charging'?'fa-bolt':'fa-battery-three-quarters'}"></i><b>${esc(b.cap||'?')}%</b>`;
    $('stTemp').innerHTML = `<i class="fa-solid fa-temperature-half"></i><b>${esc(d.cpu_temp||'--')}</b>`;
    $('stMem').innerHTML = `<i class="fa-solid fa-memory"></i><b>${esc(d.mem?d.mem.avail:'?')}M</b>`;
    $('stStore').innerHTML = `<i class="fa-solid ${si.active==='extsd'?'fa-sd-card':'fa-hard-drive'}"></i><b>${si.active==='extsd'?'SD卡':'本机'}</b>`;
    $('brandIc').className = 'brand-ic' + (d.rec_up?' rec':'');

    // Camera HUD
    $('hudState').innerHTML = `<i class="fa-solid fa-circle-dot"></i>${d.rec_up?'录像中':(d.cam_up?'就绪':'休眠')}`;
    const ss=d.stream_stats||{};
    $('hudRate').innerHTML = (streamOn && ss.active) ? `<i class="fa-solid fa-gauge-high"></i>${ss.w}×${ss.h} · ${ss.fps}fps` : `<i class="fa-solid fa-gauge-high"></i>${streamOn?'连接中':'流已关'}`;
    $('hudFmt').innerHTML = `<i class="fa-solid fa-film"></i>${(cc.video_res||'1920x1080').split('x')[1]}p ${Math.round((cc.video_bitrate||20e6)/1e6)}M${cc.video_flat?' Log':''}`;
    $('btnRec').classList.toggle('on', !!d.rec_up);
    $('hudRec').style.display = d.rec_up?'inline-flex':'none';
    if(d.rec_up){
      if(!recStart) recStart=Date.now();
      if(!recInt) recInt=setInterval(()=>{const s=Math.floor((Date.now()-recStart)/1000);$('recTimer').textContent=String(Math.floor(s/60)).padStart(2,'0')+':'+String(s%60).padStart(2,'0');},500);
    }else{recStart=0;clearInterval(recInt);recInt=null;}

    $('btnTorch').classList.toggle('amber', !!d.torch_on);
    ['off','auto','on','torch'].forEach(f=>$('fl-'+f).classList.toggle('active', (cc.flash||'auto')===f));
    $('camTorchBr').value = String(cc.torch_brightness||60);
    $('torchPct').textContent = (cc.torch_brightness||60)+'%';
    $('bRaw').classList.toggle('on', !!cc.raw_dng);
    $('bFlat').classList.toggle('on', !!cc.video_flat);
    $('bAud').classList.toggle('on', cc.video_audio!==false);
    $('camStorage').value = cc.storage||'auto';
    $('saveDirTag').textContent = si.active==='extsd'?'写入外置SD卡':'写入本机';
    $('camRes').value = cc.video_res||'1920x1080';
    $('camBr').value = String(cc.video_bitrate||20000000);
    $('camPhotoRes').value = cc.photo_res||'4160x3120';
    $('camIso').value = cc.iso||'auto';
    $('camEv').value = String(cc.ev||0);
    $('camWb').value = cc.wb||'auto';

    // Storage bars
    const stI=si.internal||{}, stS=si.extsd||{};
    $('stIntPct').textContent = (stI.pct||0)+'%';
    $('stIntBar').style.width = (stI.pct||0)+'%';
    $('stIntTxt').textContent = `可用 ${fmtB(stI.free)} / ${fmtB(stI.total)}`;
    if(stS.mounted){
      $('stSdBar').style.width=(stS.pct||0)+'%';
      $('stSdTxt').textContent=`可用 ${fmtB(stS.free)} / ${fmtB(stS.total)}`;
    }else{
      $('stSdBar').style.width='0%';
      $('stSdTxt').textContent=stS.present?'检测到卡未挂载':'未检测到 SD 卡';
    }

    // Desktop / Webcam
    const lan=(d.wlan_ip||'').split('/')[0];
    $('vncLan').textContent = lan?(lan+':5901'):'未连Wi-Fi';
    $('vncEn').checked = !!c.vnc.enabled;
    $('vncGeom').value = c.vnc.geometry;
    $('meowEn').checked = !!(c.meow&&c.meow.enabled);
    $('webcamBadge').textContent = (c.usb&&c.usb.mode==='webcam')?'运行中':'未开启';

    // Settings
    $('wifiEn').checked = !!c.wifi.enabled;
    $('staInfo').textContent = d.wlan_ip?(d.wlan_ssid+' · '+lan):'未连接';
    if(!$('staSsid').value) $('staSsid').value = c.wifi.ssid||'';
    $('apEn').checked = !!c.ap.enabled;
    $('natEn').checked = !!c.ap.nat_enabled;
    $('apBadge').textContent = d.ap_up?('运行中'+(d.nat_active?'+NAT':'')):'已停止';
    $('apSsid').value = c.ap.ssid;
    $('apPsk').value = c.ap.psk;
    $('apChan').value = c.ap.channel;
    $('ledEn').checked = !!c.led.enabled;
    $('ledIdleOff').checked = !!c.led.idle_off;
    $('ledMode').value = c.led.mode;
    $('ledBr').value = String(c.led.brightness||140);
    $('keysEn').checked = !!c.keys.enabled;
    $('mtpEn').checked = !!c.mtp.enabled;
    $('sshEn').checked = !!c.ssh.enabled;
    $('zramEn').checked = !!c.system.zram_enabled;
    $('usbMode').value = c.usb.mode;
    $('mirror').value = c.system.apt_mirror;
    $('tz').value = c.system.timezone;
    const cm = c.system.cpu_mode || 'auto';
    ['auto','dual','quad','perf'].forEach(k=>$('cm-'+k).classList.toggle('active', cm===k));
    const mhz = d.cpu_freq ? Math.round(Number(d.cpu_freq)/1000)+' MHz' : '';
    $('cpuLiveInfo').textContent = `在线核心: ${d.cpu_online||'0'} · ${mhz}`;
  }catch(e){}
}

async function setKey(key, value){
  const d = await api('/api/set', {key, value});
  toast(d.message||'已保存'); loadStatus();
}
function toggleBool(key){
  if(!lastStatus)return;
  const [s,f]=key.split('.');
  setKey(key, !(lastStatus.cfg[s]&&lastStatus.cfg[s][f]));
}
async function act(name){
  const d = await api('/api/action', {action:name});
  toast(d.message||'完成', 3000); loadStatus();
  if(name.startsWith('sd_')) loadFs(curPath);
}

// ---------- Camera, Unlimited-Bitrate Stream & Pro External Light Meter ----------
function updateStreamBtn(){
  const b=$('btnStreamTog');
  if(streamOn){
    b.className='ibtn sm ok';
    b.innerHTML='<i class="fa-solid fa-video"></i><span>流开</span>';
  }else{
    b.className='ibtn sm';
    b.style.background='rgba(8,12,20,.78)'; b.style.color='#cbd5e1'; b.style.borderColor='rgba(255,255,255,.22)';
    b.innerHTML='<i class="fa-solid fa-video-slash"></i><span>流关</span>';
  }
  if(streamOn){ b.style.background=''; b.style.color=''; b.style.borderColor=''; }
}
function stopLiveStream(){
  const i=$('vfImg'); i.src=''; i.style.display='none';
  $('vfEmpty').style.display='block';
  $('vfEmptyTxt').textContent = streamOn ? '实时取景待机中' : '实时预览流已关闭 (点击开启)';
  updateStreamBtn();
}
function toggleLiveStream(){
  streamOn = !streamOn;
  localStorage.setItem('xm_stream_on', streamOn ? '1' : '0');
  updateStreamBtn();
  if(streamOn) applyLiveMode(); else stopLiveStream();
}
function applyLiveMode(){
  updateStreamBtn();
  const w=Number($('liveRes').value||240);
  localStorage.setItem('xm_live_w', String(w));
  const i=$('vfImg');
  if(!streamOn || curTab!=='cam'){ stopLiveStream(); return; }
  i.onload=()=>{i.style.display='block';$('vfEmpty').style.display='none';};
  i.src='/api/stream_live?w='+w+'&t='+Date.now();
}
function toggleCamPower(){ act((lastStatus&&lastStatus.cam_up)?'cam_off':'cam_on'); }
async function doPhoto(){
  toast('正在对焦测光并拍摄...', 4000);
  const d = await api('/api/action', {action:'photo'});
  toast(d.message||'拍摄完成', 3200); loadStatus(); loadRecent();
}
async function doRecToggle(){
  const r = lastStatus&&lastStatus.rec_up;
  toast(r?'正在保存录像...':'正在启动硬件录像...');
  const d = await api('/api/action', {action:r?'video_stop':'video_start'});
  toast(d.message||'完成', 3200); loadStatus(); if(r) loadRecent();
}
function nudgeEv(delta){
  const cur = Number($('camEv').value||0);
  const nxt = Math.max(-3, Math.min(3, cur + delta));
  setKey('camera.ev', nxt);
}

// Pro External Light Meter Math
const STD_SHUTTERS = [30,25,20,15,13,10,8,6,5,4,3.2,2.5,2,1.6,1.3,1,0.8,0.6,0.5,0.4,0.3,1/4,1/5,1/6,1/8,1/10,1/13,1/15,1/20,1/25,1/30,1/40,1/50,1/60,1/80,1/100,1/125,1/160,1/200,1/250,1/320,1/400,1/500,1/640,1/800,1/1000,1/1250,1/1600,1/2000,1/2500,1/3200,1/4000,1/5000,1/6400,1/8000];
const STD_APERTURES = [1.0,1.1,1.2,1.4,1.6,1.8,2.0,2.2,2.5,2.8,3.2,3.5,4.0,4.5,5.0,5.6,6.3,7.1,8.0,9.0,10,11,13,14,16,18,20,22,25,29,32];
const RECIP_F = [1.4, 2.0, 2.8, 4.0, 5.6, 8.0, 11, 16];

function snapLog(val, arr){
  let best=arr[0], bd=1e9;
  const lv=Math.log2(Math.max(1e-6, val));
  for(const x of arr){ const d=Math.abs(Math.log2(x)-lv); if(d<bd){bd=d;best=x;} }
  return best;
}
function fmtShutter(t){
  if(!isFinite(t)||t<=0) return '--';
  if(t >= 60) return Math.round(t/60)+'m'+Math.round(t%60)+'s';
  if(t >= 1) return (t>=10?Math.round(t):Number(t.toFixed(1)))+'"';
  if(t >= 0.3) return t.toFixed(1)+'"';
  const denom = Math.round(1/t);
  return '1/'+denom;
}
function fmtShutterStd(t){
  if(!isFinite(t)||t<=0) return '--';
  if(t > 35) return fmtShutter(t);
  if(t < 1/9000) return '<1/8000';
  const s = snapLog(t, STD_SHUTTERS);
  return fmtShutter(s);
}
function fmtAp(n){
  if(!isFinite(n)||n<=0) return '--';
  if(n < 0.95) return '<f/1.0';
  if(n > 36) return '>f/32';
  const s = snapLog(n, STD_APERTURES);
  return 'f/' + (s>=10 ? Math.round(s) : s.toFixed(1));
}
function updateReticle(){
  const r=$('vfReticle');
  r.className = 'vf-reticle' + (meterOn ? (' ' + lmMode) : '') + (lmHeld ? ' held' : '');
}
function setLmMode(m){
  lmMode=m; localStorage.setItem('xm_lm_mode', m);
  ['matrix','center','spot'].forEach(k=>$('lm-'+k).classList.toggle('active', k===m));
  updateReticle();
  renderProMeter(lmHeld ? lmHeldData : lastMeterData);
}
function setLmPrio(p){
  lmPrio=p; localStorage.setItem('xm_lm_prio', p);
  $('lp-av').classList.toggle('active', p==='av');
  $('lp-tv').classList.toggle('active', p==='tv');
  $('lmApBox').style.display = p==='av' ? 'flex' : 'none';
  $('lmTvBox').style.display = p==='tv' ? 'flex' : 'none';
  renderProMeter(lmHeld ? lmHeldData : lastMeterData);
}
function toggleLmHold(){
  lmHeld = !lmHeld;
  if(lmHeld && lastMeterData) lmHeldData = JSON.parse(JSON.stringify(lastMeterData));
  const b=$('btnLmHold');
  b.classList.toggle('warn', lmHeld);
  b.innerHTML = lmHeld ? '<i class="fa-solid fa-lock"></i>已锁定' : '<i class="fa-solid fa-lock-open"></i>HOLD';
  updateReticle();
  if(!lmHeld) renderProMeter(lastMeterData);
}
function setLmCal(v){
  lmCal = Math.max(-2.0, Math.min(2.0, Math.round(v*10)/10));
  localStorage.setItem('xm_lm_cal', String(lmCal));
  $('lmCalVal').textContent = (lmCal>0?'+':'') + lmCal.toFixed(1);
  renderProMeter(lmHeld ? lmHeldData : lastMeterData);
}
function nudgeLmCal(d){ setLmCal(lmCal + d); }
function onLmParamChange(){
  localStorage.setItem('xm_lm_iso', $('lmIso').value);
  localStorage.setItem('xm_lm_ap', $('lmAp').value);
  localStorage.setItem('xm_lm_tv', $('lmTv').value);
  localStorage.setItem('xm_lm_nd', $('lmNd').value);
  renderProMeter(lmHeld ? lmHeldData : lastMeterData);
}
function pickRecipF(f){
  setLmPrio('av');
  $('lmAp').value = String(f);
  onLmParamChange();
}
function initProMeterUI(){
  const savedW = localStorage.getItem('xm_live_w');
  if(savedW && $('liveRes').querySelector(`option[value="${savedW}"]`)) $('liveRes').value = savedW;
  ['iso','ap','tv','nd'].forEach(k=>{
    const v=localStorage.getItem('xm_lm_'+k);
    const el=$('lm'+k[0].toUpperCase()+k.slice(1));
    if(v && el && el.querySelector(`option[value="${v}"]`)) el.value=v;
  });
  $('lmCalVal').textContent = (lmCal>0?'+':'') + lmCal.toFixed(1);
  setLmMode(lmMode);
  setLmPrio(lmPrio);
  updateStreamBtn();
}
function renderProMeter(m){
  if(!m || !m.ok) return;
  const iso = Number($('lmIso').value||400);
  const nd = Number($('lmNd').value||0);
  const rawEv100 = Number(lmMode==='matrix' ? m.ev100_matrix : (lmMode==='spot' ? m.ev100_spot : m.ev100_center));
  const ev100 = rawEv100 + lmCal;
  const lux = 2.5 * Math.pow(2, ev100);
  const evEff = ev100 + Math.log2(iso / 100.0) - nd;

  if(m.calibrated){
    $('lmEv100').textContent = 'EV ' + ev100.toFixed(1);
    $('lmLux').textContent = (lux >= 1000 ? (lux/1000).toFixed(1)+'k' : (lux >= 10 ? Math.round(lux) : lux.toFixed(1))) + ' lx';
    const sn = m.sensor || {};
    $('lmSensor').textContent = `S5K3L8: ${fmtShutter(sn.shutter_s||0)} · ISO ${sn.iso||0} · f/2.2`;
  }else{
    $('lmEv100').textContent = 'EV --';
    $('lmLux').textContent = '-- lx';
    $('lmSensor').textContent = '等待传感器曝光遥测...';
  }

  const ndTxt = nd > 0 ? ('ND'+Math.pow(2,nd)+' (-'+nd+'EV)') : '无 ND';
  if(lmPrio === 'av'){
    const N = Number($('lmAp').value||2.8);
    const tSec = (N * N) / Math.pow(2, evEff);
    $('lmRecLbl').textContent = '建议快门 (Av)';
    $('lmRecPair').textContent = 'f/' + (N>=10?Math.round(N):N.toFixed(1));
    $('lmRecVal').textContent = m.calibrated ? fmtShutterStd(tSec) : '--';
    $('lmRecVal').className = 'lm-big' + (m.calibrated && (tSec < 1/8000 || tSec > 30) ? ' warn' : '');
    $('lmRecSub').textContent = `ISO ${iso} · ${ndTxt}${lmCal?(' · 校准'+(lmCal>0?'+':'')+lmCal.toFixed(1)):''}`;
  }else{
    const tSec = Number($('lmTv').value||0.008);
    const N = Math.sqrt(tSec * Math.pow(2, evEff));
    $('lmRecLbl').textContent = '建议光圈 (Tv)';
    $('lmRecPair').textContent = fmtShutter(tSec);
    $('lmRecVal').textContent = m.calibrated ? fmtAp(N) : '--';
    $('lmRecVal').className = 'lm-big' + (m.calibrated && (N < 1.0 || N > 32) ? ' warn' : '');
    $('lmRecSub').textContent = `ISO ${iso} · ${ndTxt}${lmCal?(' · 校准'+(lmCal>0?'+':'')+lmCal.toFixed(1)):''}`;
  }

  // Reciprocity Equivalent Strip
  const curF = Number($('lmAp').value||2.8);
  $('lmRecip').innerHTML = RECIP_F.map(f=>{
    const t = (f*f) / Math.pow(2, evEff);
    const act = (lmPrio==='av' && Math.abs(curF-f)<0.05) ? ' active' : '';
    return `<div class="recip-item${act}" onclick="pickRecipF(${f})"><div class="rf">f/${f>=10?f:f.toFixed(1)}</div><div class="rt">${m.calibrated?fmtShutterStd(t):'--'}</div></div>`;
  }).join('');

  // Internal camera meter + 16-bin Histogram
  $('mZone').textContent = m.zone || '测光正常';
  const ev = Number(m.ev_diff||0);
  $('mEvVal').textContent = (ev>=0?'+':'') + ev.toFixed(1) + ' EV';
  $('mClip').textContent = `高光 ${m.clip_hi}% · 暗部 ${m.clip_lo}%`;
  const pct = Math.max(4, Math.min(96, 50 + (ev / 3.0) * 46));
  $('evNeedle').style.left = pct + '%';
  const hb = $('histBars');
  if(!hb.children.length) hb.innerHTML = Array(16).fill('<i style="height:4%"></i>').join('');
  (m.hist||[]).forEach((v, idx)=>{ if(hb.children[idx]) hb.children[idx].style.height = Math.max(4, v) + '%'; });
}
function toggleMeter(){
  meterOn = !meterOn;
  $('meterBox').style.display = meterOn?'block':'none';
  $('btnMeterTog').classList.toggle('on', meterOn);
  updateReticle();
  if(meterOn) startMeterLoop(); else stopMeterLoop();
}
async function pollMeter(){
  if(!meterOn || curTab!=='cam' || document.hidden) return;
  try{
    const m = await api('/api/meter');
    if(!m.ok) return;
    lastMeterData = m;
    if(!lmHeld) renderProMeter(m);
  }catch(e){}
}
function startMeterLoop(){ stopMeterLoop(); if(meterOn){ pollMeter(); meterInt=setInterval(pollMeter, 700); } }
function stopMeterLoop(){ clearInterval(meterInt); meterInt=null; }

// ---------- Files ----------
function renderFile(f, compact){
  const ext=(f.name.split('.').pop()||'').toLowerCase();
  const isImg=['jpg','jpeg','png','bmp','webp'].includes(ext);
  const isVid=['mp4','mov','mkv','webm'].includes(ext);
  const isRaw=ext==='dng';
  const cls=f.is_dir?'dir':(isVid?'vid':(isRaw?'raw':''));
  const ico=f.is_dir?'fa-folder':(isVid?'fa-film':(isImg?'fa-image':(isRaw?'fa-camera-retro':'fa-file')));
  const ep=encodeURIComponent(f.path), sp=esc(f.path).replace(/'/g,"\\'"), sn=esc(f.name).replace(/'/g,"\\'");
  const clk=f.is_dir?`loadFs('${sp}')`:((isImg||isVid)?`openModal('${ep}','${sn}','${isVid?'vid':'img'}')`:`location='/api/download?path=${ep}'`);
  return `<div class="fitem">
    <div class="fico ${cls}"><i class="fa-solid ${ico}"></i></div>
    <div class="fmeta" onclick="${clk}">
      <div class="fname">${esc(f.name)}</div>
      <div class="fsub">${f.is_dir?'目录':fmtB(f.size)} · ${esc(f.mtime||'')}</div>
    </div>
    <div style="display:flex;gap:4px">
      ${!f.is_dir?`<a class="ibtn sm sq" title="下载" href="/api/download?path=${ep}" download><i class="fa-solid fa-download"></i></a>`:''}
      ${!compact?`<button class="ibtn sm sq" title="重命名" onclick="fsRen('${sp}','${sn}')"><i class="fa-solid fa-pen"></i></button>`:''}
      ${!compact?`<button class="ibtn sm sq danger" title="删除" onclick="fsDel('${sp}','${sn}')"><i class="fa-solid fa-trash"></i></button>`:''}
    </div>
  </div>`;
}
async function loadRecent(){
  try{
    const d=await api('/api/fs?path='+encodeURIComponent(activeDcim));
    const arr=(d.items||[]).filter(x=>!x.is_dir).slice(0,4);
    $('recentList').innerHTML = arr.length ? arr.map(f=>renderFile(f,true)).join('') : '<div class="muted">暂无照片或录像</div>';
  }catch(e){}
}
async function loadFs(p){
  curPath=p||activeDcim; $('fsPath').value=curPath;
  const d=await api('/api/fs?path='+encodeURIComponent(curPath));
  if(!d.ok){ $('fsList').innerHTML=`<div class="muted">${esc(d.error||'无法读取')}</div>`; return; }
  curPath=d.path; $('fsPath').value=curPath;
  $('fsList').innerHTML = d.items.length ? d.items.map(f=>renderFile(f,false)).join('') : '<div class="muted" style="padding:14px 0">此目录为空</div>';
}
function fsUp(){const ps=curPath.replace(/\/+$/,'').split('/');if(ps.length>2){ps.pop();loadFs(ps.join('/')||'/sdcard');}}
async function fsMkdir(){const n=prompt('新建文件夹:');if(!n||!n.trim())return;const d=await api('/api/fs_op',{op:'mkdir',path:curPath+'/'+n.trim()});toast(d.message||'完成');loadFs(curPath);}
async function fsRen(p,o){const n=prompt('重命名为:',o);if(!n||n===o)return;const d=await api('/api/fs_op',{op:'rename',path:p,new_name:n.trim()});toast(d.message||'完成');loadFs(curPath);}
async function fsDel(p,n){if(!confirm('永久删除 '+n+' ?'))return;const d=await api('/api/fs_op',{op:'delete',path:p});toast(d.message||'完成');loadFs(curPath);loadStatus();}
async function doUpload(fl){
  if(!fl||!fl.length)return; $('upBox').style.display='block';
  for(let i=0;i<fl.length;i++){
    const f=fl[i]; $('upLbl').textContent=`上传 (${i+1}/${fl.length}): ${f.name}`;
    await new Promise(res=>{
      const x=new XMLHttpRequest();
      x.open('POST','/api/upload?dir='+encodeURIComponent(curPath)+'&name='+encodeURIComponent(f.name));
      x.upload.onprogress=e=>{if(e.lengthComputable)$('upBar').style.width=Math.round(e.loaded*100/e.total)+'%';};
      x.onload=x.onerror=()=>res(); x.send(f);
    });
  }
  $('upBox').style.display='none'; $('upInput').value=''; toast('上传完成'); loadFs(curPath); loadStatus();
}
function openModal(ep,name,k){
  $('mTitle').textContent=name; $('mDl').href='/api/download?path='+ep;
  $('mBody').innerHTML=k==='vid'?`<video controls autoplay playsinline src="/api/stream?path=${ep}"></video>`:`<img src="/api/stream?path=${ep}">`;
  $('mediaModal').classList.add('open');
}
function closeModal(){$('mediaModal').classList.remove('open');$('mBody').innerHTML='';}

// ---------- Interactive Remote Desktop ----------
function setDeskMode(m){
  deskMode=m;
  ['click','rclick','dblclick'].forEach(k=>$('dm-'+k).classList.toggle('active', k===m));
}
function refreshDeskShot(){
  if(deskLive) return;
  const img=$('deskImg');
  img.onload=()=>{img.style.display='block';$('deskEmpty').style.display='none';$('deskStatus').textContent='单帧模式';};
  img.onerror=()=>{$('deskStatus').textContent='VNC未启动';};
  img.src='/api/desktop_shot?t='+Date.now();
}
function stopDeskStream(){
  deskLive=false;
  const b=$('btnDeskLive');
  b.className='ibtn sm pri';
  b.innerHTML='<i class="fa-solid fa-play"></i>实时';
  $('deskStatus').textContent='已暂停';
  if($('deskImg').src.includes('desktop_stream')) $('deskImg').src='';
}
function startDeskStream(){
  deskLive=true;
  const fps=Number($('deskFps').value||5);
  const b=$('btnDeskLive');
  b.className='ibtn sm ok';
  b.innerHTML='<i class="fa-solid fa-pause"></i>同步中';
  $('deskStatus').textContent='连接桌面流...';
  const img=$('deskImg');
  img.onload=()=>{img.style.display='block';$('deskEmpty').style.display='none';$('deskStatus').textContent=`实时同步 (${fps}fps)`;};
  img.onerror=()=>{if(deskLive){$('deskStatus').textContent='VNC未运行或断开';}};
  img.src='/api/desktop_stream?fps='+fps+'&t='+Date.now();
}
function toggleDeskStream(){
  if(deskLive){ stopDeskStream(); refreshDeskShot(); return; }
  startDeskStream();
}
async function sendDeskPos(e, kind){
  const img=$('deskImg');
  if(!img.clientWidth || !img.clientHeight) return;
  const r=img.getBoundingClientRect();
  const x=(e.clientX-r.left)/r.width, y=(e.clientY-r.top)/r.height;
  if(x<0||x>1||y<0||y>1) return;
  const ring=$('tapRing');
  ring.style.left=(e.clientX-$('deskStage').getBoundingClientRect().left)+'px';
  ring.style.top=(e.clientY-$('deskStage').getBoundingClientRect().top)+'px';
  ring.classList.remove('pop'); void ring.offsetWidth; ring.classList.add('pop');
  await api('/api/desk_input', {kind, x, y});
  if(!deskLive) setTimeout(refreshDeskShot, 260);
}
function onDeskClick(e){ sendDeskPos(e, deskMode); }
function onDeskRightClick(e){ e.preventDefault(); sendDeskPos(e, 'rclick'); }
async function deskScroll(dir){ await api('/api/desk_input', {kind:'scroll', dir}); if(!deskLive) setTimeout(refreshDeskShot, 220); }
async function deskKey(key){ await api('/api/desk_input', {kind:'key', key}); if(!deskLive) setTimeout(refreshDeskShot, 220); }
async function deskSendText(){
  const t=$('deskTypeIn').value; if(!t) return;
  $('deskTypeIn').value='';
  await api('/api/desk_input', {kind:'type', text:t});
  if(!deskLive) setTimeout(refreshDeskShot, 260);
}

// ---------- Real Interactive PTY WebSocket Terminal + VT100/ANSI Screen ----------
let ptyWs=null, modCtrl=false, modAlt=false;
const ROWS=26, COLS=86;
let tGrid=[], tRow=0, tCol=0, tFg='', tBg='', tBold=false, tEsc='', tState=0;
const ANSI_C=['#1e293b','#ef4444','#22c55e','#eab308','#3b82f6','#a855f7','#06b6d4','#e2e8f0','#64748b','#f87171','#4ade80','#facc15','#60a5fa','#c084fc','#22d3ee','#ffffff'];
function resetGrid(){
  tGrid=[]; for(let r=0;r<ROWS;r++){const line=[];for(let c=0;c<COLS;c++)line.push([' ','','',false]);tGrid.push(line);}
  tRow=0; tCol=0; tFg=''; tBg=''; tBold=false;
}
function scrollUp(){
  tGrid.shift();
  const line=[]; for(let c=0;c<COLS;c++) line.push([' ','','',false]);
  tGrid.push(line);
}
function applySgr(ps){
  if(!ps.length) ps=[0];
  for(let i=0;i<ps.length;i++){
    const v=ps[i];
    if(v===0){tFg='';tBg='';tBold=false;}
    else if(v===1) tBold=true;
    else if(v===22) tBold=false;
    else if(v>=30&&v<=37) tFg=ANSI_C[v-30+(tBold?8:0)];
    else if(v>=90&&v<=97) tFg=ANSI_C[v-90+8];
    else if(v===39) tFg='';
    else if(v>=40&&v<=47) tBg=ANSI_C[v-40];
    else if(v>=100&&v<=107) tBg=ANSI_C[v-100+8];
    else if(v===49) tBg='';
    else if((v===38||v===48)&&ps[i+1]===5&&ps[i+2]!==undefined){
      const idx=ps[i+2]; let col=ANSI_C[idx&15];
      if(idx>=16&&idx<232){const k=idx-16;col=`rgb(${Math.floor(k/36)*51},${(Math.floor(k/6)%6)*51},${(k%6)*51})`;}
      else if(idx>=232){const g=8+(idx-232)*10;col=`rgb(${g},${g},${g})`;}
      if(v===38) tFg=col; else tBg=col; i+=2;
    }
  }
}
function ptyFeed(txt){
  for(let i=0;i<txt.length;i++){
    const ch=txt[i], cd=ch.charCodeAt(0);
    if(tState===0){
      if(cd===0x1b){tState=1;tEsc='';}
      else if(ch==='\r') tCol=0;
      else if(ch==='\n'){tRow++; if(tRow>=ROWS){scrollUp();tRow=ROWS-1;}}
      else if(ch==='\b'){if(tCol>0)tCol--;}
      else if(ch==='\t'){tCol=Math.min(COLS-1,((tCol>>3)+1)<<3);}
      else if(cd>=32){
        if(tCol>=COLS){tCol=0;tRow++;if(tRow>=ROWS){scrollUp();tRow=ROWS-1;}}
        tGrid[tRow][tCol]=[ch,tFg,tBg,tBold]; tCol++;
      }
    }else if(tState===1){
      if(ch==='['){tState=2;tEsc='';}
      else if(ch===']'){tState=3;tEsc='';}
      else if(ch==='('||ch===')'){tState=4;}
      else tState=0;
    }else if(tState===4){
      tState=0;
    }else if(tState===3){
      if(cd===7||(ch==='\\'&&tEsc.endsWith('\x1b'))) tState=0; else tEsc+=ch;
    }else if(tState===2){
      if(cd>=0x40&&cd<=0x7e){
        const raw=tEsc.replace(/^\?/,'');
        const ps=raw?raw.split(';').map(x=>parseInt(x,10)||0):[];
        if(ch==='m') applySgr(ps);
        else if(ch==='H'||ch==='f'){tRow=Math.max(0,Math.min(ROWS-1,(ps[0]||1)-1));tCol=Math.max(0,Math.min(COLS-1,(ps[1]||1)-1));}
        else if(ch==='A') tRow=Math.max(0,tRow-(ps[0]||1));
        else if(ch==='B') tRow=Math.min(ROWS-1,tRow+(ps[0]||1));
        else if(ch==='C') tCol=Math.min(COLS-1,tCol+(ps[0]||1));
        else if(ch==='D') tCol=Math.max(0,tCol-(ps[0]||1));
        else if(ch==='J'){
          const m=ps[0]||0;
          if(m===2||m===3){resetGrid();}
          else if(m===0){for(let c=tCol;c<COLS;c++)tGrid[tRow][c]=[' ','','',false];for(let r=tRow+1;r<ROWS;r++)for(let c=0;c<COLS;c++)tGrid[r][c]=[' ','','',false];}
        }else if(ch==='K'){
          const m=ps[0]||0;
          if(m===0) for(let c=tCol;c<COLS;c++) tGrid[tRow][c]=[' ','','',false];
          else if(m===2) for(let c=0;c<COLS;c++) tGrid[tRow][c]=[' ','','',false];
        }else if((ch==='h'||ch==='l')&&(tEsc==='?1049'||tEsc==='?47')) resetGrid();
        tState=0;
      }else tEsc+=ch;
    }
  }
  renderPty();
}
function renderPty(){
  let html='';
  for(let r=0;r<ROWS;r++){
    let curF='', curB='', curBd=false, open=false;
    for(let c=0;c<COLS;c++){
      let [ch,fg,bg,bd]=tGrid[r][c];
      if(r===tRow && c===tCol){ bg='var(--accent)'; fg='#fff'; }
      if(fg!==curF||bg!==curB||bd!==curBd){
        if(open) html+='</span>';
        if(fg||bg||bd){
          html+=`<span style="${fg?'color:'+fg+';':''}${bg?'background:'+bg+';':''}${bd?'font-weight:700;':''}">`;
          open=true;
        }else open=false;
        curF=fg; curB=bg; curBd=bd;
      }
      html+=esc(ch);
    }
    if(open) html+='</span>';
    if(r<ROWS-1) html+='\n';
  }
  const scr=$('ptyScreen'); scr.innerHTML=html; scr.scrollTop=scr.scrollHeight;
}
function connectPty(){
  if(ptyWs){ try{ptyWs.close();}catch(e){} ptyWs=null; }
  resetGrid(); renderPty();
  const proto=location.protocol==='https:'?'wss':'ws';
  $('ptyState').textContent='连接中...';
  ptyWs = new WebSocket(`${proto}://${location.host}/ws/pty`);
  ptyWs.onopen = ()=>{
    $('ptyState').textContent='已连接 (实时 PTY)';
    ptyWs.send(`\x00RESIZE:${COLS}x${ROWS}`);
  };
  ptyWs.onmessage = e=>ptyFeed(e.data);
  ptyWs.onclose = ()=>{ $('ptyState').textContent='已断开'; ptyWs=null; };
  ptyWs.onerror = ()=>{ $('ptyState').textContent='连接异常'; };
}
function toggleMod(m){
  if(m==='ctrl'){ modCtrl=!modCtrl; $('modCtrl').classList.toggle('latch', modCtrl); }
  else { modAlt=!modAlt; $('modAlt').classList.toggle('latch', modAlt); }
}
function ptySend(s){
  if(!ptyWs || ptyWs.readyState!==1){ connectPty(); return; }
  if(modCtrl && s.length===1){
    const c=s.toUpperCase().charCodeAt(0);
    if(c>=64 && c<=95) s=String.fromCharCode(c-64);
    toggleMod('ctrl');
  }else if(modAlt && s.length===1){
    s='\x1b'+s; toggleMod('alt');
  }
  ptyWs.send(s);
}
function mapKeyToAnsi(e){
  if(e.ctrlKey && e.key.length===1){ const c=e.key.toUpperCase().charCodeAt(0); if(c>=64&&c<=95) return String.fromCharCode(c-64); }
  if(e.altKey && e.key.length===1) return '\x1b'+e.key;
  const mp={'Enter':'\r','Backspace':'\x7f','Tab':'\t','Escape':'\x1b','ArrowUp':'\x1b[A','ArrowDown':'\x1b[B','ArrowRight':'\x1b[C','ArrowLeft':'\x1b[D','Home':'\x1b[H','End':'\x1b[F','Delete':'\x1b[3~'};
  if(mp[e.key]) return mp[e.key];
  if(e.key.length===1) return e.key;
  return null;
}
$('ptyScreen').addEventListener('keydown', e=>{
  const seq=mapKeyToAnsi(e);
  if(seq!==null){ e.preventDefault(); ptySend(seq); }
});
function ptyInputKey(e){
  if(e.ctrlKey || e.altKey || ['Escape','Tab','ArrowUp','ArrowDown'].includes(e.key)){
    const seq=mapKeyToAnsi(e); if(seq){ e.preventDefault(); ptySend(seq); }
  } else if(e.key==='Enter'){ e.preventDefault(); ptySendLine(); }
}
function ptySendLine(){
  const v=$('ptyIn').value; $('ptyIn').value='';
  ptySend(v + '\r');
}

// ---------- Network & System ----------
async function scanWifi(){
  toast('正在扫描 Wi-Fi...');
  const d=await api('/api/scan');
  const box=$('wifiList'); box.innerHTML='';
  if(!d.nets||!d.nets.length){ box.innerHTML='<div class="muted">未发现热点</div>'; return; }
  d.nets.forEach(n=>{
    const el=document.createElement('div'); el.className='net-row';
    el.innerHTML=`<b><i class="fa-solid fa-wifi" style="color:var(--accent);margin-right:6px"></i>${esc(n.ssid)}</b><span class="muted">${esc(n.sec)} · ${n.signal} dBm</span>`;
    el.onclick=()=>{$('staSsid').value=n.ssid;$('staPsk').focus();};
    box.appendChild(el);
  });
}
async function connectWifi(){
  const ssid=$('staSsid').value.trim(), psk=$('staPsk').value;
  if(!ssid){toast('请填写 SSID');return;}
  toast('正在连接 '+ssid+' ...', 4000);
  const d=await api('/api/wifi',{ssid,psk}); toast(d.message||'完成',3500); loadStatus();
}
async function saveAp(){
  const d=await api('/api/ap',{enabled:$('apEn').checked,nat_enabled:$('natEn').checked,ssid:$('apSsid').value.trim(),psk:$('apPsk').value,channel:$('apChan').value});
  toast(d.message||'完成',3000); loadStatus();
}
async function saveVnc(){
  const d=await api('/api/vnc',{enabled:$('vncEn').checked,geometry:$('vncGeom').value,depth:16});
  toast(d.message||'完成'); loadStatus();
}
async function saveSys(){
  const d=await api('/api/sys',{apt_mirror:$('mirror').value,timezone:$('tz').value,usb_mode:$('usbMode').value});
  toast(d.message||'完成'); loadStatus();
}

// Boot
initTheme();
initProMeterUI();
loadStatus().then(()=>{ loadRecent(); applyLiveMode(); startMeterLoop(); });
document.addEventListener('visibilitychange', ()=>{
  if(document.hidden){ stopLiveStream(); stopMeterLoop(); stopDeskStream(); }
  else if(curTab==='cam'){ applyLiveMode(); startMeterLoop(); }
  else if(curTab==='desk'){ startDeskStream(); }
});
setInterval(()=>{ if(!document.hidden) loadStatus(); }, 3500);
</script>
</body>
</html>
"""


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        ln = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(ln) if ln > 0 else b"{}"
        try:
            return json.loads(raw.decode("utf-8", "ignore"))
        except Exception:
            return {}

    def _serve_file(self, fpath, as_download=False, cache_sec=0):
        if not fpath or not os.path.isfile(fpath):
            self.send_error(404)
            return
        fsize = os.path.getsize(fpath)
        ctype = mimetypes.guess_type(fpath)[0] or "application/octet-stream"
        if fpath.endswith(".woff2"):
            ctype = "font/woff2"
        elif fpath.endswith(".css"):
            ctype = "text/css; charset=utf-8"
        rng = self.headers.get("Range")
        start, end = 0, fsize - 1
        partial = False
        if rng and rng.startswith("bytes=") and fsize > 0:
            try:
                s_str, e_str = rng[6:].split(",")[0].strip().split("-", 1)
                if s_str:
                    start = int(s_str)
                if e_str:
                    end = min(fsize - 1, int(e_str))
                if start <= end < fsize:
                    partial = True
            except Exception:
                partial = False

        length = max(0, end - start + 1) if fsize > 0 else 0
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if cache_sec > 0:
            self.send_header("Cache-Control", f"public, max-age={cache_sec}")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
        if as_download:
            bn = urllib.parse.quote(os.path.basename(fpath))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{bn}")
        self.end_headers()
        try:
            with open(fpath, "rb") as f:
                if start > 0:
                    f.seek(start)
                rem = length
                while rem > 0:
                    chunk = f.read(min(131072, rem))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    rem -= len(chunk)
        except Exception:
            pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)

        # Native RFC 6455 WebSocket upgrade for real Linux PTY terminal!
        if u.path == "/ws/pty" and self.headers.get("Upgrade", "").lower() == "websocket":
            return _handle_ws_pty(self)

        # Offline Font Awesome 6.7.2 static assets
        if u.path.startswith("/static/fa/"):
            rel = os.path.normpath(u.path[len("/static/fa/"):]).lstrip("/\\")
            if ".." in rel.split(os.sep):
                return self.send_error(403)
            return self._serve_file(os.path.join(FA_ROOT, rel), cache_sec=86400)

        if u.path in ("/", "/index.html"):
            data = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if u.path == "/api/status":
            st = xc.get_live_status()
            st["status_text"] = xc.format_status_text(st)
            with STREAM_LOCK:
                st["stream_stats"] = dict(STREAM_STATS)
            return self._send_json(st)

        if u.path == "/api/meter":
            return self._send_json(_build_pro_meter())

        if u.path == "/api/stream_stats":
            with STREAM_LOCK:
                return self._send_json(dict(STREAM_STATS))

        if u.path in ("/api/stream_live", "/video"):
            if "w" in qs:
                w = int(qs.get("w", ["240"])[0])
            elif "kbps" in qs:
                kb = float(qs.get("kbps", ["240"])[0])
                w = 160 if kb <= 100 else (240 if kb <= 400 else 352)
            else:
                w = 240
            q = int(qs["q"][0]) if "q" in qs else None
            return _stream_mjpeg(self, width=w, quality=q)

        if u.path == "/api/preview":
            w = int(qs.get("w", ["240"])[0])
            q = int(qs.get("q", ["36"])[0])
            data, _, _ = _grab_live_jpeg(width=w, quality=q, max_age=0.04)
            if data:
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            return self.send_error(404)

        if u.path == "/api/desktop_shot":
            jpg = _capture_desktop_jpeg()
            if jpg:
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(jpg)))
                self.end_headers()
                self.wfile.write(jpg)
                return
            return self.send_error(404)

        if u.path == "/api/desktop_stream":
            fps = int(qs.get("fps", ["4"])[0])
            return _stream_desktop_mjpeg(self, fps=fps)

        if u.path == "/api/scan":
            return self._send_json({"nets": xc.scan_wifi()})

        if u.path == "/api/fs":
            req_p = qs.get("path", [xc.get_active_dcim_dir()[0]])[0]
            p = _safe_path(req_p)
            if not p:
                return self._send_json({"ok": False, "error": "不允许访问该路径"}, 403)
            if not os.path.isdir(p):
                return self._send_json({"ok": False, "error": f"目录不存在: {p}"})
            items = []
            try:
                for entry in os.scandir(p):
                    try:
                        st = entry.stat(follow_symlinks=False)
                        items.append({
                            "name": entry.name,
                            "path": os.path.join(p, entry.name),
                            "is_dir": entry.is_dir(follow_symlinks=False),
                            "size": 0 if entry.is_dir(follow_symlinks=False) else st.st_size,
                            "mtime_ts": st.st_mtime,
                            "mtime": time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime)),
                        })
                    except Exception:
                        pass
            except Exception as e:
                return self._send_json({"ok": False, "error": str(e)})
            items.sort(key=lambda x: (0 if x["is_dir"] else 1, -x["mtime_ts"], x["name"]))
            return self._send_json({"ok": True, "path": p, "items": items})

        if u.path in ("/api/stream", "/api/download"):
            p = _safe_path(qs.get("path", [""])[0])
            if not p:
                return self.send_error(403)
            return self._serve_file(p, as_download=(u.path == "/api/download"))

        self.send_error(404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)

        if u.path == "/api/upload":
            dest_dir = _safe_path(qs.get("dir", [xc.get_active_dcim_dir()[0]])[0])
            fname = os.path.basename(qs.get("name", [""])[0]).strip()
            if not dest_dir or not os.path.isdir(dest_dir) or not fname:
                return self._send_json({"ok": False, "error": "目标目录或文件名无效"}, 400)
            target = os.path.join(dest_dir, fname)
            ln = int(self.headers.get("Content-Length", "0") or 0)
            written = 0
            try:
                with open(target, "wb") as f:
                    rem = ln
                    while rem > 0:
                        chunk = self.rfile.read(min(131072, rem))
                        if not chunk:
                            break
                        f.write(chunk)
                        written += len(chunk)
                        rem -= len(chunk)
                return self._send_json({"ok": True, "path": target, "bytes": written})
            except Exception as e:
                return self._send_json({"ok": False, "error": str(e)}, 500)

        body = self._read_json()

        if u.path == "/api/desk_input":
            return self._send_json(_handle_desk_input(body))

        if u.path == "/api/fs_op":
            op = body.get("op")
            p = _safe_path(body.get("path", ""))
            if not p:
                return self._send_json({"ok": False, "message": "路径不允许"}, 403)
            try:
                if op == "mkdir":
                    os.makedirs(p, exist_ok=True)
                    return self._send_json({"ok": True, "message": f"已创建 {os.path.basename(p)}"})
                if op == "delete":
                    if p in ALLOWED_ROOTS:
                        return self._send_json({"ok": False, "message": "禁止删除根目录"}, 403)
                    if os.path.isdir(p):
                        shutil.rmtree(p)
                    elif os.path.lexists(p):
                        os.unlink(p)
                    return self._send_json({"ok": True, "message": f"已删除 {os.path.basename(p)}"})
                if op == "rename":
                    nn = os.path.basename(str(body.get("new_name", "")).strip())
                    if not nn:
                        return self._send_json({"ok": False, "message": "新名称为空"}, 400)
                    os.rename(p, os.path.join(os.path.dirname(p), nn))
                    return self._send_json({"ok": True, "message": f"已重命名为 {nn}"})
                return self._send_json({"ok": False, "message": "未知文件操作"}, 400)
            except Exception as e:
                return self._send_json({"ok": False, "message": f"操作失败: {e}"}, 500)

        cfg = xc.load_settings()

        if u.path == "/api/set":
            try:
                xc.set_val(cfg, body["key"], body["value"])
                msg = xc.apply_key(cfg, body["key"])
                return self._send_json({"ok": True, "message": msg})
            except Exception as e:
                return self._send_json({"ok": False, "message": str(e)}, 400)

        if u.path == "/api/wifi":
            cfg["wifi"]["enabled"] = True
            cfg["wifi"]["ssid"] = body.get("ssid", "").strip()
            cfg["wifi"]["psk"] = body.get("psk", "")
            xc.save_settings(cfg)
            return self._send_json({"ok": True, "message": xc.apply_wifi(cfg)})

        if u.path == "/api/ap":
            psk = body.get("psk", "")
            if 0 < len(psk) < 8:
                return self._send_json({"ok": False, "message": "密码至少 8 位（或留空）"}, 400)
            cfg["ap"]["enabled"] = bool(body.get("enabled", True))
            cfg["ap"]["nat_enabled"] = bool(body.get("nat_enabled", True))
            cfg["ap"]["ssid"] = body.get("ssid", "Xiaomo-AP").strip() or "Xiaomo-AP"
            cfg["ap"]["psk"] = psk
            cfg["ap"]["channel"] = body.get("channel", "auto")
            xc.save_settings(cfg)
            return self._send_json({"ok": True, "message": xc.apply_ap(cfg)})

        if u.path == "/api/vnc":
            cfg["vnc"]["enabled"] = bool(body.get("enabled", True))
            if body.get("geometry") in xc.VNC_GEOMETRIES:
                cfg["vnc"]["geometry"] = body["geometry"]
            if int(body.get("depth", 16)) in (16, 24):
                cfg["vnc"]["depth"] = int(body["depth"])
            xc.save_settings(cfg)
            return self._send_json({"ok": True, "message": xc.apply_vnc(cfg)})

        if u.path == "/api/sys":
            msgs = []
            if body.get("apt_mirror") in xc.APT_MIRRORS:
                cfg["system"]["apt_mirror"] = body["apt_mirror"]
                msgs.append(xc.apply_apt_mirror(cfg))
            if body.get("timezone") in xc.TIMEZONES:
                cfg["system"]["timezone"] = body["timezone"]
                msgs.append(xc.apply_timezone(cfg))
            if body.get("usb_mode") in xc.USB_MODES:
                cfg["usb"]["mode"] = body["usb_mode"]
                msgs.append(xc.apply_usb(cfg))
            xc.save_settings(cfg)
            return self._send_json({"ok": True, "message": " | ".join(msgs)})

        if u.path == "/api/action":
            act = body.get("action")
            if act == "wifi_off":
                cfg["wifi"]["enabled"] = False
                xc.save_settings(cfg)
                return self._send_json({"ok": True, "message": xc.apply_wifi(cfg)})
            if act == "time_sync":
                return self._send_json({"ok": True, "message": xc.sync_time()})
            if act == "led_demo":
                threading.Thread(target=xc.demo_led_sequence, daemon=True).start()
                return self._send_json({"ok": True, "message": "正在镜头外圈演示跑马灯动画..."})
            if act == "torch_toggle":
                return self._send_json({"ok": True, "message": xc.toggle_torch()})
            if act == "torch_on":
                return self._send_json({"ok": True, "message": xc.set_torch(True)})
            if act == "torch_off":
                return self._send_json({"ok": True, "message": xc.set_torch(False)})
            if act == "cam_on":
                return self._send_json({"ok": True, "message": xc.set_camera_hal(True)})
            if act == "cam_off":
                return self._send_json({"ok": True, "message": xc.set_camera_hal(False)})
            if act == "photo":
                return self._send_json({"ok": True, "message": xc.take_photo()})
            if act == "video_start":
                return self._send_json({"ok": True, "message": xc.video_start()})
            if act == "video_stop":
                return self._send_json({"ok": True, "message": xc.video_stop()})
            if act == "sd_mount":
                ok, msg = xc.mount_extsd()
                return self._send_json({"ok": ok, "message": msg})
            if act == "sd_umount":
                ok, msg = xc.umount_extsd()
                return self._send_json({"ok": ok, "message": msg})
            if act == "launch_settings":
                return self._send_json({"ok": True, "message": _launch_desktop_app(["/usr/local/bin/xiaomo-settings"])})
            if act == "launch_store":
                return self._send_json({"ok": True, "message": _launch_desktop_app(["/usr/local/bin/xiaomo-store"])})
            if act == "launch_files":
                return self._send_json({"ok": True, "message": _launch_desktop_app(["pcmanfm", "/sdcard"])})
            if act == "launch_term":
                return self._send_json({"ok": True, "message": _launch_desktop_app(["lxterminal"])})
            if act == "reboot":
                def _rb():
                    time.sleep(0.5)
                    subprocess.call(["sync"])
                    xc.android_prop("sys.powerctl", "reboot")
                threading.Thread(target=_rb, daemon=True).start()
                return self._send_json({"ok": True, "message": "正在安全重启..."})
            if act == "poweroff":
                def _po():
                    time.sleep(0.5)
                    if xc.is_recording():
                        xc.video_stop()
                    subprocess.call(["sync"])
                    xc.android_prop("sys.powerctl", "shutdown")
                threading.Thread(target=_po, daemon=True).start()
                return self._send_json({"ok": True, "message": "正在安全关机..."})
            return self._send_json({"ok": False, "message": "未知动作"}, 400)

        self.send_error(404)


def main():
    xc.ensure_android_groups()
    threading.Thread(target=_sensor_telemetry_loop, daemon=True).start()
    cfg = xc.load_settings()
    port = int(cfg["web"].get("port", 8080))
    try:
        cam_srv = ThreadingHTTPServer(("0.0.0.0", 8081), WebcamHandler)
        threading.Thread(target=cam_srv.serve_forever, daemon=True).start()
        print("[xiaomo-web] USB Camera MJPEG server listening on 0.0.0.0:8081 (/video)", flush=True)
    except Exception as e:
        print(f"[xiaomo-web] Warning: :8081 bind failed: {e}", flush=True)
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"[xiaomo-web] Xiaomo Studio WebApp + Real PTY WS listening on 0.0.0.0:{port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
