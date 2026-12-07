#!/usr/bin/env python3
"""
/usr/local/sbin/xiaomo-mtpd.py
Pure-Linux Native USB MTP 1.1 Responder directly over Android kernel /dev/mtp_usb (f_mtp).
Zero Android framework required (~4 MiB RAM)! Works simultaneously with ADB (`mtp,adb`).
Exposes /sdcard (DCIM photos, MP4 videos, configs) to Windows Explorer / macOS / Linux.
"""
import os
import sys
import stat
import time
import errno
import shutil
import signal
import struct
import ctypes
import datetime

sys.path.insert(0, "/usr/local/lib")
import xiaomo_cfg as xc

MTP_DEV = "/dev/mtp_usb"
ROOT_DIR = "/sdcard"
STORAGE_ID = 0x00010001
PID_FILE = "/run/xiaomo-mtpd.pid"

# MTP Container Types
CONT_CMD = 1
CONT_DATA = 2
CONT_RESP = 3

# MTP Response Codes
RESP_OK = 0x2001
RESP_GENERAL_ERROR = 0x2002
RESP_SESSION_NOT_OPEN = 0x2003
RESP_INVALID_TRANSACTION = 0x2004
RESP_OP_NOT_SUPPORTED = 0x2005
RESP_PARAM_NOT_SUPPORTED = 0x2006
RESP_INVALID_STORAGE_ID = 0x2008
RESP_INVALID_OBJECT_HANDLE = 0x2009
RESP_DEVICE_PROP_NOT_SUPPORTED = 0x200A
RESP_ACCESS_DENIED = 0x200F
RESP_SESSION_ALREADY_OPEN = 0x201E
RESP_INVALID_OBJECT_PROP_CODE = 0xA801
RESP_OBJECT_PROP_NOT_SUPPORTED = 0xA80A

# MTP Formats
FMT_UNDEF = 0x3000
FMT_ASSOC = 0x3001
FMT_TEXT = 0x3004
FMT_JPEG = 0x3801
FMT_PNG = 0x380B
FMT_MP4 = 0xB982
FMT_3GP = 0xB984

# MTP Object Properties
PROP_STORAGE_ID = 0xDC01
PROP_OBJECT_FORMAT = 0xDC02
PROP_PROTECTION = 0xDC03
PROP_OBJECT_SIZE = 0xDC04
PROP_OBJECT_FILENAME = 0xDC07
PROP_DATE_MODIFIED = 0xDC09
PROP_PARENT_OBJECT = 0xDC0B
PROP_PERSISTENT_UID = 0xDC41
PROP_NAME = 0xDC44

SUPPORTED_OPS = [
    0x1001, 0x1002, 0x1003, 0x1004, 0x1005, 0x1006, 0x1007, 0x1008,
    0x1009, 0x100B, 0x100C, 0x100D, 0x1014, 0x1015, 0x101B,
    0x9801, 0x9802, 0x9803, 0x9804, 0x9805,
]
SUPPORTED_FORMATS = [FMT_UNDEF, FMT_ASSOC, FMT_TEXT, FMT_JPEG, FMT_PNG, FMT_MP4, FMT_3GP]
SUPPORTED_OBJ_PROPS = [
    PROP_STORAGE_ID, PROP_OBJECT_FORMAT, PROP_PROTECTION, PROP_OBJECT_SIZE,
    PROP_OBJECT_FILENAME, PROP_DATE_MODIFIED, PROP_PARENT_OBJECT,
    PROP_PERSISTENT_UID, PROP_NAME,
]


def mtp_str(s):
    if not s:
        return b"\x00"
    u = s.encode("utf-16le") + b"\x00\x00"
    n = len(u) // 2
    if n > 255:
        u = u[:254 * 2] + b"\x00\x00"
        n = 255
    return bytes([n]) + u


def parse_mtp_str(buf, off):
    if off >= len(buf):
        return "", off
    n = buf[off]
    off += 1
    if n == 0:
        return "", off
    raw = buf[off:off + n * 2]
    return raw.decode("utf-16le", "ignore").rstrip("\x00"), off + n * 2


def mtp_arr(code, items):
    return struct.pack(f"<I{len(items)}{code}", len(items), *items)


def guess_format(path, is_dir):
    if is_dir:
        return FMT_ASSOC
    ext = os.path.splitext(path)[1].lower()
    if ext in (".jpg", ".jpeg"):
        return FMT_JPEG
    if ext == ".png":
        return FMT_PNG
    if ext == ".mp4":
        return FMT_MP4
    if ext == ".3gp":
        return FMT_3GP
    if ext in (".txt", ".log", ".conf", ".json", ".md", ".sh", ".py"):
        return FMT_TEXT
    return FMT_UNDEF


def fmt_mtime(ts):
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y%m%dT%H%M%S")
    except Exception:
        return "20260101T000000"


class ObjectDB:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.next_handle = 1
        self.path_to_h = {}
        self.h_to_path = {}
        self.h_to_parent = {}

    def _ensure_handle(self, full_path, parent_h):
        h = self.path_to_h.get(full_path)
        if h is not None:
            self.h_to_parent[h] = parent_h
            return h
        h = self.next_handle
        self.next_handle += 1
        self.path_to_h[full_path] = h
        self.h_to_path[h] = full_path
        self.h_to_parent[h] = parent_h
        return h

    def scan_dir(self, parent_h):
        if parent_h in (0, 0xFFFFFFFF):
            base = self.root
            actual_parent = 0
        else:
            base = self.h_to_path.get(parent_h)
            actual_parent = parent_h
        if not base or not os.path.isdir(base):
            return []
        handles = []
        try:
            entries = sorted(os.listdir(base))
        except Exception:
            return []
        for name in entries:
            if name.startswith("."):
                continue
            fp = os.path.join(base, name)
            try:
                os.lstat(fp)
            except Exception:
                continue
            h = self._ensure_handle(fp, actual_parent)
            handles.append(h)
        return handles

    def scan_recursive(self, parent_h=0):
        res = []
        for h in self.scan_dir(parent_h):
            res.append(h)
            fp = self.h_to_path.get(h)
            if fp and os.path.isdir(fp):
                res.extend(self.scan_recursive(h))
        return res

    def get_path(self, h):
        p = self.h_to_path.get(h)
        if p and os.path.exists(p):
            return p
        return None

    def remove_handle(self, h):
        p = self.h_to_path.pop(h, None)
        self.h_to_parent.pop(h, None)
        if p:
            self.path_to_h.pop(p, None)


class MTPResponder:
    def __init__(self, fd):
        self.fd = fd
        self.db = ObjectDB(ROOT_DIR)
        self.session_id = 0
        self.pending_send = None  # (handle, path, size)

    def write_all(self, data):
        mv = memoryview(data)
        sent = 0
        total = len(data)
        while sent < total:
            n = os.write(self.fd, mv[sent:sent + 16384])
            if n <= 0:
                raise OSError(errno.EIO, "short write")
            sent += n

    def send_container(self, ctype, code, tx_id, payload=b""):
        total_len = 12 + len(payload)
        pkt = struct.pack("<IHHI", total_len, ctype, code, tx_id) + payload
        self.write_all(pkt)
        # USB 2.0 High-Speed Bulk IN ZLP when exact multiple of 512 bytes
        if total_len > 0 and (total_len % 512) == 0:
            try:
                os.write(self.fd, b"")
            except Exception:
                pass

    def send_resp(self, code, tx_id, params=()):
        payload = struct.pack(f"<{len(params)}I", *params) if params else b""
        self.send_container(CONT_RESP, code, tx_id, payload)

    def send_file_data(self, code, tx_id, path, offset=0, max_len=None):
        st = os.stat(path)
        fsize = st.st_size
        if offset > fsize:
            offset = fsize
        send_len = fsize - offset
        if max_len is not None and max_len < send_len:
            send_len = max_len
        total_len = 12 + send_len
        hdr = struct.pack("<IHHI", total_len, CONT_DATA, code, tx_id)
        with open(path, "rb") as f:
            if offset:
                f.seek(offset)
            first = f.read(min(16384 - 12, send_len))
            self.write_all(hdr + first)
            rem = send_len - len(first)
            while rem > 0:
                chunk = f.read(min(16384, rem))
                if not chunk:
                    break
                self.write_all(chunk)
                rem -= len(chunk)
        if total_len > 0 and (total_len % 512) == 0:
            try:
                os.write(self.fd, b"")
            except Exception:
                pass
        return send_len

    def read_data_container(self):
        first = os.read(self.fd, 16384)
        if len(first) < 12:
            raise OSError(errno.EIO, "EOF on data container")
        total_len, ctype, code, tx_id = struct.unpack("<IHHI", first[:12])
        chunks = [first[12:]]
        got = len(first)
        while got < total_len:
            d = os.read(self.fd, min(16384, total_len - got))
            if not d:
                break
            chunks.append(d)
            got += len(d)
        return ctype, code, tx_id, b"".join(chunks)

    def build_object_info(self, h):
        path = self.db.get_path(h)
        if not path:
            return None
        st = os.stat(path)
        is_dir = stat.S_ISDIR(st.st_mode)
        fmt = guess_format(path, is_dir)
        fsize = 0 if is_dir else min(st.st_size, 0xFFFFFFFF)
        parent = self.db.h_to_parent.get(h, 0)
        name = os.path.basename(path)
        mt = fmt_mtime(st.st_mtime)
        assoc_type = 1 if is_dir else 0
        return (
            struct.pack(
                "<IHHIIHIIIIIIHII",
                STORAGE_ID, fmt, 0, fsize,
                0, 0, 0, 0, 0, 0, 0,
                parent, assoc_type, 0, 0,
            )
            + mtp_str(name)
            + mtp_str(mt)
            + mtp_str(mt)
            + mtp_str("")
        )

    def build_prop_value(self, h, prop):
        path = self.db.get_path(h)
        if not path:
            return None
        st = os.stat(path)
        is_dir = stat.S_ISDIR(st.st_mode)
        name = os.path.basename(path)
        if prop == PROP_STORAGE_ID:
            return struct.pack("<I", STORAGE_ID)
        if prop == PROP_OBJECT_FORMAT:
            return struct.pack("<H", guess_format(path, is_dir))
        if prop == PROP_PROTECTION:
            return struct.pack("<H", 0)
        if prop == PROP_OBJECT_SIZE:
            return struct.pack("<Q", 0 if is_dir else st.st_size)
        if prop in (PROP_OBJECT_FILENAME, PROP_NAME):
            return mtp_str(name)
        if prop == PROP_DATE_MODIFIED:
            return mtp_str(fmt_mtime(st.st_mtime))
        if prop == PROP_PARENT_OBJECT:
            return struct.pack("<I", self.db.h_to_parent.get(h, 0))
        if prop == PROP_PERSISTENT_UID:
            return struct.pack("<QQ", h, st.st_ino)
        return None

    def build_prop_desc(self, prop):
        # prop_code(u16), data_type(u16), get_set(u8), default_val, group_code(u32), form_flag(u8)
        if prop == PROP_STORAGE_ID:
            return struct.pack("<HHBII B", prop, 0x0006, 0, STORAGE_ID, 0, 0)
        if prop == PROP_OBJECT_FORMAT:
            return struct.pack("<HHBHIB", prop, 0x0004, 0, FMT_UNDEF, 0, 0)
        if prop == PROP_PROTECTION:
            return struct.pack("<HHBHIB", prop, 0x0004, 0, 0, 0, 0)
        if prop == PROP_OBJECT_SIZE:
            return struct.pack("<HHBQIB", prop, 0x0008, 0, 0, 0, 0)
        if prop in (PROP_OBJECT_FILENAME, PROP_NAME):
            return struct.pack("<HHB", prop, 0xFFFF, 1) + b"\x00" + struct.pack("<IB", 0, 0)
        if prop == PROP_DATE_MODIFIED:
            return struct.pack("<HHB", prop, 0xFFFF, 0) + b"\x00" + struct.pack("<IB", 0, 0)
        if prop == PROP_PARENT_OBJECT:
            return struct.pack("<HHBII B", prop, 0x0006, 0, 0, 0, 0)
        if prop == PROP_PERSISTENT_UID:
            return struct.pack("<HHBQQIB", prop, 0x000A, 0, 0, 0, 0, 0)
        return None

    def handle_command(self, code, tx_id, params):
        if code == 0x1001:  # GetDeviceInfo
            data = (
                struct.pack("<HIH", 100, 6, 100)
                + mtp_str("microsoft.com: 1.0;")
                + struct.pack("<H", 0)
                + mtp_arr("H", SUPPORTED_OPS)
                + mtp_arr("H", [])
                + mtp_arr("H", [0xD402])
                + mtp_arr("H", [])
                + mtp_arr("H", SUPPORTED_FORMATS)
                + mtp_str("Xiaomo")
                + mtp_str("XiaomoCamera Debian 11")
                + mtp_str("1.0")
                + mtp_str("0123456789ABCDEF")
            )
            self.send_container(CONT_DATA, code, tx_id, data)
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x1002:  # OpenSession
            self.session_id = params[0] if params else 1
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x1003:  # CloseSession
            self.session_id = 0
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x1004:  # GetStorageIDs
            self.send_container(CONT_DATA, code, tx_id, mtp_arr("I", [STORAGE_ID]))
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x1005:  # GetStorageInfo
            sv = os.statvfs(ROOT_DIR)
            cap = sv.f_frsize * sv.f_blocks
            free = sv.f_frsize * sv.f_bavail
            data = (
                struct.pack("<HHHQQI", 3, 2, 0, cap, free, 0xFFFFFFFF)
                + mtp_str("Xiaomo Storage")
                + mtp_str("SDCARD")
            )
            self.send_container(CONT_DATA, code, tx_id, data)
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x1006:  # GetNumObjects
            parent = params[2] if len(params) >= 3 else 0xFFFFFFFF
            handles = self.db.scan_recursive(0) if parent == 0 else self.db.scan_dir(parent)
            self.send_resp(RESP_OK, tx_id, (len(handles),))

        elif code == 0x1007:  # GetObjectHandles
            parent = params[2] if len(params) >= 3 else 0xFFFFFFFF
            handles = self.db.scan_recursive(0) if parent == 0 else self.db.scan_dir(parent)
            self.send_container(CONT_DATA, code, tx_id, mtp_arr("I", handles))
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x1008:  # GetObjectInfo
            h = params[0] if params else 0
            info = self.build_object_info(h)
            if info is None:
                self.send_resp(RESP_INVALID_OBJECT_HANDLE, tx_id)
            else:
                self.send_container(CONT_DATA, code, tx_id, info)
                self.send_resp(RESP_OK, tx_id)

        elif code == 0x1009:  # GetObject
            h = params[0] if params else 0
            path = self.db.get_path(h)
            if not path or not os.path.isfile(path):
                self.send_resp(RESP_INVALID_OBJECT_HANDLE, tx_id)
            else:
                self.send_file_data(code, tx_id, path)
                self.send_resp(RESP_OK, tx_id)

        elif code == 0x101B:  # GetPartialObject
            h = params[0] if len(params) >= 1 else 0
            off = params[1] if len(params) >= 2 else 0
            mlen = params[2] if len(params) >= 3 else 0
            path = self.db.get_path(h)
            if not path or not os.path.isfile(path):
                self.send_resp(RESP_INVALID_OBJECT_HANDLE, tx_id)
            else:
                sent = self.send_file_data(code, tx_id, path, offset=off, max_len=mlen)
                self.send_resp(RESP_OK, tx_id, (sent,))

        elif code == 0x100B:  # DeleteObject
            h = params[0] if params else 0
            path = self.db.get_path(h)
            if not path:
                self.send_resp(RESP_INVALID_OBJECT_HANDLE, tx_id)
            else:
                try:
                    if os.path.isdir(path):
                        shutil.rmtree(path)
                    else:
                        os.unlink(path)
                    self.db.remove_handle(h)
                    self.send_resp(RESP_OK, tx_id)
                except Exception:
                    self.send_resp(RESP_ACCESS_DENIED, tx_id)

        elif code == 0x100C:  # SendObjectInfo
            parent = params[1] if len(params) >= 2 else 0xFFFFFFFF
            parent_dir = ROOT_DIR if parent in (0, 0xFFFFFFFF) else self.db.get_path(parent)
            _, _, _, payload = self.read_data_container()
            if not parent_dir or not os.path.isdir(parent_dir) or len(payload) < 52:
                self.send_resp(RESP_GENERAL_ERROR, tx_id)
                return
            fmt = struct.unpack("<H", payload[4:6])[0]
            fsize = struct.unpack("<I", payload[8:12])[0]
            fname, _ = parse_mtp_str(payload, 52)
            fname = os.path.basename(fname.strip())
            if not fname:
                self.send_resp(RESP_GENERAL_ERROR, tx_id)
                return
            dest = os.path.join(parent_dir, fname)
            actual_parent = 0 if parent in (0, 0xFFFFFFFF) else parent
            if fmt == FMT_ASSOC:
                os.makedirs(dest, exist_ok=True)
                h = self.db._ensure_handle(dest, actual_parent)
                self.pending_send = None
            else:
                open(dest, "wb").close()
                h = self.db._ensure_handle(dest, actual_parent)
                self.pending_send = (h, dest, fsize)
            self.send_resp(RESP_OK, tx_id, (STORAGE_ID, actual_parent, h))

        elif code == 0x100D:  # SendObject
            if not self.pending_send:
                self.send_resp(RESP_GENERAL_ERROR, tx_id)
                return
            h, dest, _ = self.pending_send
            self.pending_send = None
            first = os.read(self.fd, 16384)
            if len(first) < 12:
                self.send_resp(RESP_GENERAL_ERROR, tx_id)
                return
            total_len = struct.unpack("<I", first[:4])[0]
            with open(dest, "wb") as f:
                f.write(first[12:])
                got = len(first)
                while got < total_len:
                    d = os.read(self.fd, min(16384, total_len - got))
                    if not d:
                        break
                    f.write(d)
                    got += len(d)
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x1014:  # GetDevicePropDesc
            pcode = params[0] if params else 0
            if pcode == 0xD402:
                data = struct.pack("<HHB", 0xD402, 0xFFFF, 0) + mtp_str("XiaomoCamera Debian") + mtp_str("XiaomoCamera Debian") + b"\x00"
                self.send_container(CONT_DATA, code, tx_id, data)
                self.send_resp(RESP_OK, tx_id)
            else:
                self.send_resp(RESP_DEVICE_PROP_NOT_SUPPORTED, tx_id)

        elif code == 0x1015:  # GetDevicePropValue
            pcode = params[0] if params else 0
            if pcode == 0xD402:
                self.send_container(CONT_DATA, code, tx_id, mtp_str("XiaomoCamera Debian"))
                self.send_resp(RESP_OK, tx_id)
            else:
                self.send_resp(RESP_DEVICE_PROP_NOT_SUPPORTED, tx_id)

        elif code == 0x9801:  # GetObjectPropsSupported
            self.send_container(CONT_DATA, code, tx_id, mtp_arr("H", SUPPORTED_OBJ_PROPS))
            self.send_resp(RESP_OK, tx_id)

        elif code == 0x9802:  # GetObjectPropDesc
            pcode = params[0] if params else 0
            desc = self.build_prop_desc(pcode)
            if desc is None:
                self.send_resp(RESP_OBJECT_PROP_NOT_SUPPORTED, tx_id)
            else:
                self.send_container(CONT_DATA, code, tx_id, desc)
                self.send_resp(RESP_OK, tx_id)

        elif code == 0x9803:  # GetObjectPropValue
            h = params[0] if len(params) >= 1 else 0
            pcode = params[1] if len(params) >= 2 else 0
            val = self.build_prop_value(h, pcode)
            if val is None:
                self.send_resp(RESP_INVALID_OBJECT_HANDLE, tx_id)
            else:
                self.send_container(CONT_DATA, code, tx_id, val)
                self.send_resp(RESP_OK, tx_id)

        elif code == 0x9804:  # SetObjectPropValue (Rename)
            h = params[0] if len(params) >= 1 else 0
            pcode = params[1] if len(params) >= 2 else 0
            _, _, _, payload = self.read_data_container()
            path = self.db.get_path(h)
            if not path or pcode not in (PROP_OBJECT_FILENAME, PROP_NAME):
                self.send_resp(RESP_INVALID_OBJECT_PROP_CODE, tx_id)
                return
            new_name, _ = parse_mtp_str(payload, 0)
            new_name = os.path.basename(new_name.strip())
            if not new_name:
                self.send_resp(RESP_GENERAL_ERROR, tx_id)
                return
            new_path = os.path.join(os.path.dirname(path), new_name)
            try:
                os.rename(path, new_path)
                parent = self.db.h_to_parent.get(h, 0)
                self.db.path_to_h.pop(path, None)
                self.db.path_to_h[new_path] = h
                self.db.h_to_path[h] = new_path
                self.db.h_to_parent[h] = parent
                self.send_resp(RESP_OK, tx_id)
            except Exception:
                self.send_resp(RESP_ACCESS_DENIED, tx_id)

        elif code == 0x9805:  # GetObjectPropList
            h = params[0] if len(params) >= 1 else 0
            prop = params[2] if len(params) >= 3 else 0xFFFFFFFF
            depth = params[4] if len(params) >= 5 else 0
            if h in (0, 0xFFFFFFFF):
                targets = self.db.scan_recursive(0) if depth == 0xFFFFFFFF else self.db.scan_dir(0xFFFFFFFF)
            elif depth == 0:
                targets = [h]
            else:
                targets = self.db.scan_dir(h)

            props = SUPPORTED_OBJ_PROPS if prop in (0, 0xFFFFFFFF) else [prop]
            type_map = {
                PROP_STORAGE_ID: 0x0006, PROP_OBJECT_FORMAT: 0x0004,
                PROP_PROTECTION: 0x0004, PROP_OBJECT_SIZE: 0x0008,
                PROP_OBJECT_FILENAME: 0xFFFF, PROP_DATE_MODIFIED: 0xFFFF,
                PROP_PARENT_OBJECT: 0x0006, PROP_PERSISTENT_UID: 0x000A,
                PROP_NAME: 0xFFFF,
            }
            elems = []
            for th in targets:
                for p in props:
                    v = self.build_prop_value(th, p)
                    if v is not None and p in type_map:
                        elems.append(struct.pack("<IHH", th, p, type_map[p]) + v)
            payload = struct.pack("<I", len(elems)) + b"".join(elems)
            self.send_container(CONT_DATA, code, tx_id, payload)
            self.send_resp(RESP_OK, tx_id)

        else:
            self.send_resp(RESP_OP_NOT_SUPPORTED, tx_id)

    def serve_loop(self):
        while True:
            raw = os.read(self.fd, 16384)
            if not raw or len(raw) < 12:
                raise OSError(errno.EIO, "MTP disconnect")
            total_len, ctype, code, tx_id = struct.unpack("<IHHI", raw[:12])
            if ctype != CONT_CMD:
                continue
            pbytes = raw[12:total_len]
            nparams = len(pbytes) // 4
            params = struct.unpack(f"<{nparams}I", pbytes[:nparams * 4]) if nparams else ()
            if code in (0x1001, 0x1002, 0x1004, 0x1005, 0x1007, 0x100C, 0x100B):
                print(f"[xiaomo-mtpd] op=0x{code:04x} tx={tx_id} params={params}", flush=True)
            self.handle_command(code, tx_id, params)


def main():
    # MediaTek kernel f_mtp.c literally checks current->comm == "MtpServer" in mtp_read()!
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.prctl(15, b"MtpServer\x00", 0, 0, 0)  # PR_SET_NAME
    except Exception:
        pass
    os.makedirs("/run", exist_ok=True)
    with open(PID_FILE, "w") as f:
        f.write(str(os.getpid()) + "\n")

    running = [True]

    def on_sig(_s, _f):
        running[0] = False

    signal.signal(signal.SIGTERM, on_sig)
    signal.signal(signal.SIGINT, on_sig)

    print("[xiaomo-mtpd] Native Linux USB MTP Responder started on /dev/mtp_usb -> /sdcard", flush=True)
    try:
        while running[0]:
            if not os.path.exists(MTP_DEV):
                time.sleep(1.5)
                continue
            # Yield /dev/mtp_usb if Android MtpService is running
            if xc.is_proc_running("android.process.media"):
                time.sleep(2.0)
                continue
            fd = None
            try:
                fd = os.open(MTP_DEV, os.O_RDWR)
                resp = MTPResponder(fd)
                resp.serve_loop()
            except OSError as e:
                if e.errno not in (errno.EIO, errno.ENODEV, errno.ECANCELED, errno.EBUSY):
                    print(f"[xiaomo-mtpd] loop: {e}", flush=True)
                time.sleep(1.0)
            except Exception as e:
                print(f"[xiaomo-mtpd] err: {e}", flush=True)
                time.sleep(1.0)
            finally:
                if fd is not None:
                    try:
                        os.close(fd)
                    except Exception:
                        pass
    finally:
        try:
            os.unlink(PID_FILE)
        except Exception:
            pass


if __name__ == "__main__":
    main()
