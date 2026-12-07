"""
gen_repart_gpt.py — Generate & mathematically verify repartitioned GPT (Primary + Backup),
SP Flash Tool scatter file, and MOXREPART01 staging header for XiaomoCamera (MT6737T).

Preserves p01..p18 (proinfo..nvdata) and p23 (flashinfo) 100% IDENTICAL to stock!
Shrinks:
  - p19 metadata :  37.0 MiB ->   1.0 MiB (LBA 284672 .. 286719)
  - p20 system   : 1536.0 MiB -> 224.0 MiB (LBA 286720 .. 745471)
  - p21 cache    : 400.0 MiB ->  16.0 MiB (LBA 745472 .. 778239)
Expands:
  - p22 userdata : 5327.5 MiB (5.20 GiB) -> 7059.5 MiB (6.89 GiB, +1.69 GiB!) (LBA 778240 .. 15236095)
"""
import os
import struct
import zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD_DIR = os.environ.get("XIAOMO_BUILD_DIR", os.path.join(REPO_ROOT, "build"))
OUT_DIR = os.environ.get("XIAOMO_OUT_DIR", os.path.join(REPO_ROOT, "release_firmware"))
STOCK_DIR = os.environ.get("XIAOMO_STOCK_DIR", os.path.join(REPO_ROOT, "stock_readback"))
os.makedirs(BUILD_DIR, exist_ok=True); os.makedirs(OUT_DIR, exist_ok=True)

orig_pri = open(os.path.join(BUILD_DIR, "gpt_orig_primary.bin"), "rb").read()
orig_bak = open(os.path.join(BUILD_DIR, "gpt_orig_backup.bin"), "rb").read()
assert len(orig_pri) == 34 * 512, len(orig_pri)
assert len(orig_bak) == 33 * 512, len(orig_bak)

mbr = orig_pri[:512]
hdr_pri = bytearray(orig_pri[512:1024])
tbl_pri = bytearray(orig_pri[1024:34 * 512])
hdr_bak = bytearray(orig_bak[32 * 512:33 * 512])

sig, rev, hsz, hcrc, res, clba, blba, flba, llba, guid, plba, nent, esz, pcrc = struct.unpack("<8sIIIIQQQQ16sQIII", hdr_pri[:92])
assert sig == b"EFI PART" and clba == 1 and blba == 15269887 and nent == 23 and esz == 128

# Verify original CRC32s first!
assert (zlib.crc32(tbl_pri[:nent * esz]) & 0xFFFFFFFF) == pcrc, "Orig partition CRC mismatch!"
tmp_h = bytearray(hdr_pri[:hsz]); tmp_h[16:20] = b"\x00\x00\x00\x00"
assert (zlib.crc32(tmp_h) & 0xFFFFFFFF) == hcrc, "Orig header CRC mismatch!"
print("[OK] Original Primary GPT CRC32 verified 100%!")

# New partition LBA bounds for p19..p22 (1-indexed -> 18..21 0-indexed)
# p20 system = 384 MiB (205 MiB MTK HAL/codec + 146.4 MiB XZ self-healing Debian backup + headroom!)
# p22 userdata = 6899.5 MiB (6.74 GiB, +1.54 GiB over stock 5.20 GiB!)
SYS_MIB = 384
NEW_BOUNDS = {
    18: ("metadata", 284672,   286719),     #   1.00 MiB
    19: ("system",   286720,   1073151),    # 384.00 MiB (786432 sectors)
    20: ("cache",    1073152,  1105919),    #  16.00 MiB (32768 sectors)
    21: ("userdata", 1105920,  15236095),   # 6899.50 MiB (6.74 GiB!)
}

new_tbl = bytearray(tbl_pri)
for idx, (exp_name, new_s, new_e) in NEW_BOUNDS.items():
    off = idx * esz
    nm = new_tbl[off + 56:off + 128].decode("utf-16le").rstrip("\x00")
    assert nm == exp_name, f"Slot {idx} name mismatch: {nm} != {exp_name}"
    struct.pack_into("<QQ", new_tbl, off + 32, new_s, new_e)

# Sanity check ALL 23 partitions: strictly contiguous, non-overlapping, within [flba, llba]
prev_end = flba - 1
print("\nNew Repartitioned GPT Layout:")
for i in range(nent):
    off = i * esz
    s, e = struct.unpack_from("<QQ", new_tbl, off + 32)
    nm = new_tbl[off + 56:off + 128].decode("utf-16le").rstrip("\x00")
    assert s == prev_end + 1, f"Gap/overlap at p{i+1} {nm}: {s} != {prev_end + 1}"
    assert e >= s and e <= llba
    prev_end = e
    print(f"  p{i+1:02d} {nm:12s} LBA {s:10d}..{e:10d}  {(e-s+1)*512/1048576:8.2f} MiB  (0x{s*512:x}..0x{(e+1)*512:x})")
assert prev_end == llba, f"Final LBA {prev_end} != {llba}"

new_pcrc = zlib.crc32(new_tbl[:nent * esz]) & 0xFFFFFFFF

# Rebuild Primary GPT Header (LBA 1)
new_hdr_pri = bytearray(hdr_pri)
struct.pack_into("<I", new_hdr_pri, 88, new_pcrc)
struct.pack_into("<I", new_hdr_pri, 16, 0)
pri_hcrc = zlib.crc32(new_hdr_pri[:hsz]) & 0xFFFFFFFF
struct.pack_into("<I", new_hdr_pri, 16, pri_hcrc)

# Rebuild Backup GPT Header (LBA 15269887, table at LBA 15269855)
new_hdr_bak = bytearray(hdr_bak)
struct.pack_into("<I", new_hdr_bak, 88, new_pcrc)
struct.pack_into("<I", new_hdr_bak, 16, 0)
bak_hcrc = zlib.crc32(new_hdr_bak[:hsz]) & 0xFFFFFFFF
struct.pack_into("<I", new_hdr_bak, 16, bak_hcrc)

# Assemble 33-sector blobs (Primary: LBA 1..33 = hdr + 32-sec tbl; Backup: LBA 15269855..15269887 = 32-sec tbl + hdr)
pri_33 = bytes(new_hdr_pri) + bytes(new_tbl)
bak_33 = bytes(new_tbl) + bytes(new_hdr_bak)
assert len(pri_33) == 16896 and len(bak_33) == 16896

open(os.path.join(BUILD_DIR, "gpt_new_primary33.bin"), "wb").write(pri_33)
open(os.path.join(BUILD_DIR, "gpt_new_backup33.bin"), "wb").write(bak_33)
# Full 34-sector PGPT image (MBR + Primary GPT) for SP Flash Tool
open(os.path.join(OUT_DIR, "pgpt.bin"), "wb").write(mbr + pri_33)
print("\n[OK] Wrote gpt_new_primary33.bin, gpt_new_backup33.bin, and debian_firmware/pgpt.bin!")

# Build MOXREPART01 64 KiB staging header for 384 MiB self-healing system.img
slim_sys_path = os.path.join(OUT_DIR, "system.img")
if os.path.exists(slim_sys_path) and os.path.getsize(slim_sys_path) == SYS_MIB * 1024 * 1024:
    sys_data = open(slim_sys_path, "rb").read()
    sys_crc = zlib.crc32(sys_data) & 0xFFFFFFFF
    hdr = bytearray(65536)
    hdr[0:16] = b"MOXREPART01\x00\x00\x00\x00\x00"
    struct.pack_into("<IIQQQQQ", hdr, 16,
        len(sys_data),
        sys_crc,
        286720 * 512,       # NEW system offset (384 MiB)
        284672 * 512,       # NEW metadata offset (1 MiB)
        1073152 * 512,      # NEW cache offset (16 MiB)
        1105920 * 512,      # NEW userdata offset (6.74 GiB)
        15269855 * 512,     # Backup GPT offset
    )
    hdr[512:512 + 16896] = pri_33
    hdr[512 + 16896:512 + 33792] = bak_33
    hcrc_stage = zlib.crc32(hdr[0:64])
    hcrc_stage = zlib.crc32(hdr[512:512 + 33792], hcrc_stage) & 0xFFFFFFFF
    struct.pack_into("<I", hdr, 64, hcrc_stage)
    open(os.path.join(BUILD_DIR, "repart_stage_hdr.bin"), "wb").write(hdr)
    print(f"[OK] Built repart_stage_hdr.bin ({SYS_MIB} MiB system.img={len(sys_data)}B, crc=0x{sys_crc:08x}, hcrc=0x{hcrc_stage:08x})")
else:
    print(f"[INFO] Waiting for {SYS_MIB} MiB debian_firmware/system.img before writing repart_stage_hdr.bin")
