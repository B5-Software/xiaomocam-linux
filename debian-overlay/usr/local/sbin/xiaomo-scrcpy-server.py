#!/usr/bin/env python3
"""
/usr/local/sbin/xiaomo-scrcpy-server.py
Pure-Debian scrcpy v2.x/v3.x protocol server bridging official `scrcpy` over USB ADB
directly to the XiaomoCamera Debian 11 JWM X11 desktop (:1) — ZERO Android required!
  - Video: ffmpeg x11grab (:1) -> libx264 ultrafast zerolatency H.264 Annex-B framed stream
  - Control: ctypes libX11 + libXtst mouse click/drag/scroll + keyboard + text injection
"""
import os
import sys
import time
import struct
import socket
import signal
import ctypes
import threading
import subprocess

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc

ACTIVE_FLAG = "/run/xiaomo-scrcpy.active"

# scrcpy packet flags
SC_PACKET_FLAG_CONFIG = 1 << 63
SC_PACKET_FLAG_KEY_FRAME = 1 << 62

# Android AKEYCODE -> X11 KeySym
AKEY_TO_XSYM = {
    7: 0x0030, 8: 0x0031, 9: 0x0032, 10: 0x0033, 11: 0x0034,
    12: 0x0035, 13: 0x0036, 14: 0x0037, 15: 0x0038, 16: 0x0039,
    19: 0xFF52, 20: 0xFF54, 21: 0xFF51, 22: 0xFF53,  # Up/Down/Left/Right
    23: 0xFF0D, 66: 0xFF0D, 160: 0xFF0D,             # Enter
    55: 0x002C, 56: 0x002E, 57: 0xFFE9, 58: 0xFFEA,  # , . AltL AltR
    59: 0xFFE1, 60: 0xFFE2, 61: 0xFF09, 62: 0x0020,  # ShiftL ShiftR Tab Space
    67: 0xFF08, 68: 0x0060, 69: 0x002D, 70: 0x003D,  # Backspace ` - =
    71: 0x005B, 72: 0x005D, 73: 0x005C, 74: 0x003B,  # [ ] \ ;
    75: 0x0027, 76: 0x002F, 111: 0xFF1B, 112: 0xFFFF,# ' / Esc Delete
    113: 0xFFE3, 114: 0xFFE4, 115: 0xFFE5,           # CtrlL CtrlR CapsLock
    117: 0xFFEB, 118: 0xFFEC,                        # Meta/Super
    122: 0xFF50, 123: 0xFF57, 92: 0xFF55, 93: 0xFF56,# Home End PgUp PgDn
    4: 0xFF1B,                                       # Android BACK -> Esc
}
for _i in range(26):
    AKEY_TO_XSYM[29 + _i] = ord("a") + _i
for _i in range(12):
    AKEY_TO_XSYM[131 + _i] = 0xFFBE + _i  # F1..F12


class X11Injector:
    def __init__(self, display=":1"):
        self.ok = False
        self.lock = threading.Lock()
        try:
            self.x11 = ctypes.CDLL("libX11.so.6")
            self.xtst = ctypes.CDLL("libXtst.so.6")
            self.x11.XOpenDisplay.restype = ctypes.c_void_p
            self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
            self.x11.XFlush.argtypes = [ctypes.c_void_p]
            self.xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
            self.xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
            self.xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
            self.dpy = self.x11.XOpenDisplay(display.encode("ascii"))
            self.ok = bool(self.dpy)
        except Exception as e:
            print(f"[scrcpy-x11] init warning: {e}", file=sys.stderr, flush=True)

    def move(self, x, y):
        if not self.ok:
            return
        with self.lock:
            self.xtst.XTestFakeMotionEvent(self.dpy, -1, int(x), int(y), 0)
            self.x11.XFlush(self.dpy)

    def button(self, btn, down):
        if not self.ok:
            return
        with self.lock:
            self.xtst.XTestFakeButtonEvent(self.dpy, int(btn), 1 if down else 0, 0)
            self.x11.XFlush(self.dpy)

    def keysym(self, sym, down):
        if not self.ok:
            return
        with self.lock:
            kc = self.x11.XKeysymToKeycode(self.dpy, int(sym))
            if kc:
                self.xtst.XTestFakeKeyEvent(self.dpy, kc, 1 if down else 0, 0)
                self.x11.XFlush(self.dpy)

    def type_ascii(self, text):
        if not self.ok:
            return
        shift_syms = set('ABCDEFGHIJKLMNOPQRSTUVWXYZ~!@#$%^&*()_+{}|:"<>?')
        with self.lock:
            shift_kc = self.x11.XKeysymToKeycode(self.dpy, 0xFFE1)
            for ch in text:
                sym = ord(ch)
                if ch == "\n":
                    sym = 0xFF0D
                elif ch == "\t":
                    sym = 0xFF09
                elif sym < 32 or sym > 126:
                    continue
                kc = self.x11.XKeysymToKeycode(self.dpy, sym)
                if not kc:
                    continue
                need_shift = ch in shift_syms
                if need_shift and shift_kc:
                    self.xtst.XTestFakeKeyEvent(self.dpy, shift_kc, 1, 0)
                self.xtst.XTestFakeKeyEvent(self.dpy, kc, 1, 0)
                self.xtst.XTestFakeKeyEvent(self.dpy, kc, 0, 0)
                if need_shift and shift_kc:
                    self.xtst.XTestFakeKeyEvent(self.dpy, shift_kc, 0, 0)
            self.x11.XFlush(self.dpy)


def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("socket closed")
        buf.extend(chunk)
    return bytes(buf)


def control_loop(ctrl_sock, inj, width, height):
    pressed_btn = 1
    try:
        while True:
            msg_type = recv_exact(ctrl_sock, 1)[0]
            if msg_type == 0:  # INJECT_KEYCODE: action(1), keycode(4), repeat(4), metastate(4)
                action, keycode, _repeat, _meta = struct.unpack(">BIII", recv_exact(ctrl_sock, 13))
                sym = AKEY_TO_XSYM.get(keycode)
                if sym:
                    inj.keysym(sym, action == 0)
            elif msg_type == 1:  # INJECT_TEXT: len(4), utf8
                tlen = struct.unpack(">I", recv_exact(ctrl_sock, 4))[0]
                text = recv_exact(ctrl_sock, tlen).decode("utf-8", "ignore")
                inj.type_ascii(text)
            elif msg_type == 2:  # INJECT_TOUCH_EVENT: action(1), pid(8), x(4), y(4), w(2), h(2), pressure(2), action_btn(4), buttons(4)
                data = recv_exact(ctrl_sock, 31)
                action, _pid, x, y, sw, sh, _press, action_btn, buttons = struct.unpack(">BQiiHHHII", data)
                tx = int(x * width / sw) if sw else x
                ty = int(y * height / sh) if sh else y
                inj.move(tx, ty)
                btn = 1
                if action_btn == 2 or (buttons & 2):
                    btn = 3  # right click
                elif action_btn == 4 or (buttons & 4):
                    btn = 2  # middle click
                if action == 0:  # DOWN
                    pressed_btn = btn
                    inj.button(btn, True)
                elif action == 1:  # UP
                    inj.button(pressed_btn, False)
            elif msg_type == 3:  # INJECT_SCROLL_EVENT: x(4), y(4), w(2), h(2), hscroll(2), vscroll(2), buttons(4)
                # scrcpy v2.x/3.x uses 20 bytes after type
                data = recv_exact(ctrl_sock, 20)
                x, y, sw, sh, hs, vs, _btns = struct.unpack(">iiHHhhI", data)
                tx = int(x * width / sw) if sw else x
                ty = int(y * height / sh) if sh else y
                inj.move(tx, ty)
                if vs > 0:
                    inj.button(4, True); inj.button(4, False)
                elif vs < 0:
                    inj.button(5, True); inj.button(5, False)
                if hs > 0:
                    inj.button(7, True); inj.button(7, False)
                elif hs < 0:
                    inj.button(6, True); inj.button(6, False)
            elif msg_type == 4:  # BACK_OR_SCREEN_ON
                action = recv_exact(ctrl_sock, 1)[0]
                inj.keysym(0xFF1B, action == 0)
            elif msg_type in (5, 6, 7):  # EXPAND/COLLAPSE panels (0 payload)
                pass
            elif msg_type == 8:  # GET_CLIPBOARD: copy_key(1)
                recv_exact(ctrl_sock, 1)
            elif msg_type == 9:  # SET_CLIPBOARD: seq(8), paste(1), len(4), text
                _seq, paste, clen = struct.unpack(">QBI", recv_exact(ctrl_sock, 13))
                text = recv_exact(ctrl_sock, clen).decode("utf-8", "ignore")
                if paste:
                    inj.type_ascii(text)
            elif msg_type == 10:  # SET_DISPLAY_POWER: on(1)
                recv_exact(ctrl_sock, 1)
            elif msg_type == 11:  # ROTATE_DEVICE
                pass
            elif msg_type == 12:  # UHID_CREATE
                hdr = recv_exact(ctrl_sock, 6)
                nlen = recv_exact(ctrl_sock, 1)[0]
                if nlen:
                    recv_exact(ctrl_sock, nlen)
                dlen = struct.unpack(">H", recv_exact(ctrl_sock, 2))[0]
                if dlen:
                    recv_exact(ctrl_sock, dlen)
            elif msg_type == 13:  # UHID_INPUT
                _id, dlen = struct.unpack(">HH", recv_exact(ctrl_sock, 4))
                if dlen:
                    recv_exact(ctrl_sock, dlen)
            elif msg_type == 14:  # UHID_DESTROY
                recv_exact(ctrl_sock, 2)
            elif msg_type == 15:  # OPEN_HARD_KEYBOARD_SETTINGS
                pass
            elif msg_type == 16:  # START_APP
                alen = recv_exact(ctrl_sock, 1)[0]
                if alen:
                    recv_exact(ctrl_sock, alen)
            elif msg_type == 17:  # RESET_VIDEO
                pass
            else:
                break
    except Exception:
        pass


def parse_args(argv):
    opts = {
        "scid": None,
        "tunnel_forward": False,
        "video": True,
        "audio": True,
        "control": True,
        "send_device_meta": True,
        "send_codec_meta": True,
        "send_frame_meta": True,
        "send_dummy_byte": True,
        "max_fps": 0,
        "video_bit_rate": 0,
    }
    for a in argv[1:]:
        if "=" not in a:
            continue
        k, v = a.split("=", 1)
        if k == "scid":
            opts["scid"] = v
        elif k in ("tunnel_forward", "video", "audio", "control",
                   "send_device_meta", "send_codec_meta", "send_frame_meta", "send_dummy_byte"):
            opts[k] = (v.lower() == "true")
        elif k in ("max_fps", "video_bit_rate"):
            try:
                opts[k] = int(v)
            except Exception:
                pass
    return opts


def open_sockets(opts):
    sock_name = f"scrcpy_{opts['scid']}" if opts["scid"] else "scrcpy"
    abstract_addr = "\0" + sock_name
    socks = []
    need = int(opts["video"]) + int(opts["audio"]) + int(opts["control"])

    if opts["tunnel_forward"]:
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(abstract_addr)
        srv.listen(4)
        for idx in range(need):
            conn, _ = srv.accept()
            if idx == 0 and opts["send_dummy_byte"]:
                conn.sendall(b"\x00")
            socks.append(conn)
        srv.close()
    else:
        for _ in range(need):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            for _try in range(30):
                try:
                    s.connect(abstract_addr)
                    break
                except OSError:
                    time.sleep(0.1)
            socks.append(s)

    it = iter(socks)
    vsock = next(it) if opts["video"] else None
    asock = next(it) if opts["audio"] else None
    csock = next(it) if opts["control"] else None
    return vsock, asock, csock


def stream_h264(vsock, width, height, fps, bitrate, send_frame_meta):
    cmd = [
        "ffmpeg", "-loglevel", "error",
        "-f", "x11grab", "-framerate", str(fps), "-video_size", f"{width}x{height}",
        "-i", ":1.0",
        "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
        "-pix_fmt", "yuv420p", "-profile:v", "baseline",
        "-g", str(max(15, fps * 2)), "-b:v", str(bitrate),
        "-f", "h264", "pipe:1",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    buf = bytearray()
    config_nals = bytearray()
    t0 = time.monotonic()

    def send_nal(nal_bytes):
        nonlocal config_nals
        # Determine NAL type (skip 00 00 00 01 or 00 00 01)
        off = 4 if nal_bytes.startswith(b"\x00\x00\x00\x01") else 3
        if off >= len(nal_bytes):
            return
        ntype = nal_bytes[off] & 0x1F
        if ntype in (7, 8):  # SPS / PPS
            config_nals.extend(nal_bytes)
            if ntype == 8:
                pkt = bytes(config_nals)
                config_nals.clear()
                if send_frame_meta:
                    vsock.sendall(struct.pack(">QI", SC_PACKET_FLAG_CONFIG, len(pkt)) + pkt)
                else:
                    vsock.sendall(pkt)
            return
        if ntype in (1, 5):  # Coded slice / IDR
            if config_nals:
                pkt = bytes(config_nals)
                config_nals.clear()
                if send_frame_meta:
                    vsock.sendall(struct.pack(">QI", SC_PACKET_FLAG_CONFIG, len(pkt)) + pkt)
                else:
                    vsock.sendall(pkt)
            pts_us = int((time.monotonic() - t0) * 1_000_000)
            flags = (SC_PACKET_FLAG_KEY_FRAME | pts_us) if ntype == 5 else pts_us
            if send_frame_meta:
                vsock.sendall(struct.pack(">QI", flags, len(nal_bytes)) + nal_bytes)
            else:
                vsock.sendall(nal_bytes)

    try:
        while True:
            chunk = proc.stdout.read(32768)
            if not chunk:
                break
            buf.extend(chunk)
            # Split Annex-B start codes 00 00 00 01
            start = buf.find(b"\x00\x00\x00\x01")
            if start < 0:
                continue
            while True:
                nxt = buf.find(b"\x00\x00\x00\x01", start + 4)
                if nxt < 0:
                    if start > 0:
                        del buf[:start]
                    break
                nal = bytes(buf[start:nxt])
                send_nal(nal)
                start = nxt
    except Exception:
        pass
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def main():
    xc.ensure_android_groups()
    cfg = xc.load_settings()
    opts = parse_args(sys.argv)

    # Ensure JWM + TigerVNC :1 is running so X11 desktop exists
    if not xc.is_proc_running("Xtigervnc :1"):
        cfg["vnc"]["enabled"] = True
        xc.apply_vnc(cfg)
        time.sleep(1.2)

    geom = cfg["vnc"].get("geometry", "1024x600")
    try:
        w_s, h_s = geom.lower().split("x")
        width, height = int(w_s), int(h_s)
    except Exception:
        width, height = 1024, 600

    sc_cfg = cfg.get("scrcpy", {})
    fps = opts["max_fps"] or int(sc_cfg.get("fps", 18))
    bitrate = opts["video_bit_rate"] or int(sc_cfg.get("bitrate", 2000000))

    try:
        open(ACTIVE_FLAG, "w").write(str(os.getpid()))
    except Exception:
        pass

    vsock = asock = csock = None
    try:
        vsock, asock, csock = open_sockets(opts)

        # Device meta (64 bytes UTF-8 padded with NUL) goes on first socket
        first_sock = vsock or asock or csock
        if opts["send_device_meta"] and first_sock:
            name = "XiaomoCamera Debian 11 (JWM)".encode("utf-8")[:63]
            first_sock.sendall(name.ljust(64, b"\x00"))

        # Gracefully decline audio so bare `scrcpy` works without `--no-audio`!
        if asock:
            try:
                asock.sendall(struct.pack(">I", 0))
            except Exception:
                pass

        # Video codec metadata: codec_id("h264") + width + height
        if vsock and opts["send_codec_meta"]:
            vsock.sendall(b"h264" + struct.pack(">II", width, height))

        # Control thread (mouse / keyboard / scroll -> X11 :1)
        if csock:
            inj = X11Injector(":1")
            ct = threading.Thread(target=control_loop, args=(csock, inj, width, height), daemon=True)
            ct.start()

        # Stream H.264 desktop video
        if vsock:
            stream_h264(vsock, width, height, fps, bitrate, opts["send_frame_meta"])
        elif csock:
            while True:
                time.sleep(1)
    finally:
        for s in (vsock, asock, csock):
            if s:
                try:
                    s.close()
                except Exception:
                    pass
        try:
            os.unlink(ACTIVE_FLAG)
        except Exception:
            pass


if __name__ == "__main__":
    main()
