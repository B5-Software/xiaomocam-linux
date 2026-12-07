#!/usr/bin/env python3
"""
update_system_tarxz.py — Pure-Python e2fsck-clean in-place updater for
`/etc/xiaomo/debian.tar.xz` inside the 384 MiB XiaomoCamera ext4 `system.img`.

Preserves 100% of Android HAL/codec files, Unix modes, symlinks, UIDs/GIDs,
and SELinux security.selinux xattrs without requiring root or Linux mount!
Supports growing/shrinking within contiguous free blocks after the last extent,
updates primary + backup superblocks/GDTs + block bitmap + ext4 GDT CRC16,
and verifies full SHA-256 readback before exiting.
"""
import argparse
import hashlib
import os
import struct
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
from ext4lib import Ext4Reader


def ext4_crc16(crc, data):
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc >> 1) ^ 0xA001) if (crc & 1) else (crc >> 1)
    return crc & 0xFFFF


def update_tarxz_in_system_img(sys_img_path, tar_xz_path, target_path="/etc/xiaomo/debian.tar.xz"):
    new_data = open(tar_xz_path, "rb").read()
    new_sha = hashlib.sha256(new_data).hexdigest()
    new_size = len(new_data)
    assert new_data[:6] == b"\xfd7zXZ\x00", "Input file is not a valid XZ archive!"

    r = Ext4Reader(sys_img_path, "r+b")
    try:
        bs = r.block_size
        assert bs == 4096, f"Expected 4096-byte ext4 blocks, got {bs}"
        ino = r.resolve(target_path)
        assert ino is not None, f"{target_path} not found in {sys_img_path}"

        # Read superblock metadata
        r.f.seek(1024)
        sb = bytearray(r.f.read(1024))
        uuid = bytes(sb[0x68:0x78])
        bpg = struct.unpack_from("<I", sb, 0x20)[0]
        feat_ro = struct.unpack_from("<I", sb, 0x64)[0]
        assert not (feat_ro & 0x0400), "METADATA_CSUM ext4 images require e2fsprogs"
        num_groups = (r.blocks_count_lo + bpg - 1) // bpg

        # Locate raw inode
        grp_i = (ino - 1) // r.inodes_per_group
        idx_i = (ino - 1) % r.inodes_per_group
        itable_blk = r.get_group_desc(grp_i)
        ino_off = itable_blk * bs + idx_i * r.inode_size
        r.f.seek(ino_off)
        ino_raw = bytearray(r.f.read(r.inode_size))

        eh_magic, eh_entries, eh_max, eh_depth = struct.unpack_from("<HHHH", ino_raw, 40)
        assert eh_magic == 0xF30A and eh_depth == 0 and eh_entries >= 1, (
            f"Unsupported extent tree: magic={hex(eh_magic)} depth={eh_depth} entries={eh_entries}"
        )

        exts = []
        for k in range(eh_entries):
            ee_block, ee_len, ee_start_hi, ee_start_lo = struct.unpack_from("<IHHI", ino_raw, 52 + k * 12)
            assert ee_len <= 32768
            exts.append([ee_block, ee_len, (ee_start_hi << 32) | ee_start_lo])

        old_blocks = sum(e[1] for e in exts)
        new_blocks = (new_size + bs - 1) // bs
        delta = new_blocks - old_blocks
        print(f"[ext4-update] {target_path}: ino={ino}, old={old_blocks} blks, new={new_blocks} blks (delta={delta:+d})")

        last = exts[-1]
        last_grp = last[2] // bpg
        # Read group descriptor for last_grp
        r.f.seek(r.bgdt_offset + last_grp * r.desc_size)
        gd = bytearray(r.f.read(r.desc_size))
        blk_bmp_blk = struct.unpack_from("<I", gd, 0)[0]
        grp_free_blks = struct.unpack_from("<H", gd, 12)[0]

        if delta != 0:
            r.f.seek(blk_bmp_blk * bs)
            bmp = bytearray(r.f.read(bs))
            if delta > 0:
                new_len = last[1] + delta
                assert new_len <= 32768, f"Extent length overflow: {new_len}"
                first_new = last[2] + last[1]
                assert (first_new + delta - 1) // bpg == last_grp, "Growth crosses block group boundary!"
                for blk in range(first_new, first_new + delta):
                    rel = blk - last_grp * bpg
                    assert ((bmp[rel >> 3] >> (rel & 7)) & 1) == 0, f"Block {blk} is already allocated!"
                for blk in range(first_new, first_new + delta):
                    rel = blk - last_grp * bpg
                    bmp[rel >> 3] |= (1 << (rel & 7))
                last[1] = new_len
            else:
                shrink = -delta
                assert shrink < last[1], "Shrink exceeds last extent length!"
                first_free = last[2] + last[1] - shrink
                for blk in range(first_free, first_free + shrink):
                    rel = blk - last_grp * bpg
                    bmp[rel >> 3] &= ~(1 << (rel & 7))
                last[1] -= shrink

            # Write updated block bitmap
            r.f.seek(blk_bmp_blk * bs)
            r.f.write(bmp)

            # Update superblock free blocks count (primary + sparse backup groups: powers of 3, 5, 7, and 1)
            sb_free = struct.unpack_from("<I", sb, 0x0C)[0]
            struct.pack_into("<I", sb, 0x0C, sb_free - delta)
            struct.pack_into("<H", gd, 12, grp_free_blks - delta)
            csum = ext4_crc16(0xFFFF, uuid)
            csum = ext4_crc16(csum, struct.pack("<I", last_grp))
            csum = ext4_crc16(csum, bytes(gd[:30]))
            struct.pack_into("<H", gd, 30, csum)

            # Write primary superblock & GDT entry
            r.f.seek(1024)
            r.f.write(sb)
            r.f.seek(r.bgdt_offset + last_grp * r.desc_size)
            r.f.write(gd)

            # Update sparse_super backup superblocks & GDTs (group 1, 3, 5, 7, 9...)
            backup_grps = {1}
            for base in (3, 5, 7):
                v = base
                while v < num_groups:
                    backup_grps.add(v)
                    v *= base
            for bg in sorted(backup_grps):
                if bg >= num_groups:
                    continue
                sb_off = bg * bpg * bs
                r.f.seek(sb_off)
                bsb = bytearray(r.f.read(1024))
                if struct.unpack_from("<H", bsb, 56)[0] == 0xEF53:
                    struct.pack_into("<I", bsb, 0x0C, sb_free - delta)
                    r.f.seek(sb_off)
                    r.f.write(bsb)
                    gdt_off = (bg * bpg + 1) * bs + last_grp * r.desc_size
                    r.f.seek(gdt_off)
                    r.f.write(gd)

        # Update inode i_size_lo, i_blocks_lo (512B sectors), and last extent length
        struct.pack_into("<I", ino_raw, 4, new_size & 0xFFFFFFFF)
        struct.pack_into("<I", ino_raw, 108, (new_size >> 32) & 0xFFFFFFFF)
        struct.pack_into("<I", ino_raw, 28, new_blocks * 8)
        k_last = eh_entries - 1
        struct.pack_into("<H", ino_raw, 52 + k_last * 12 + 4, last[1])
        r.f.seek(ino_off)
        r.f.write(ino_raw)

        # Write archive payload across all extents (zero-pad final partial block)
        padded = new_data + (b"\x00" * (new_blocks * bs - new_size))
        pos = 0
        for ee_block, ee_len, phys in exts:
            chunk_sz = ee_len * bs
            r.f.seek(phys * bs)
            r.f.write(padded[pos:pos + chunk_sz])
            pos += chunk_sz
        assert pos == len(padded)
        r.f.flush()
    finally:
        r.close()

    # Full readback SHA-256 & GDT CRC16 verification
    vr = Ext4Reader(sys_img_path, "rb")
    try:
        readback = vr.read_bytes(target_path)
        assert readback is not None and len(readback) == new_size, (
            f"Readback size mismatch: {len(readback) if readback else None} != {new_size}"
        )
        rb_sha = hashlib.sha256(readback).hexdigest()
        assert rb_sha == new_sha, f"Readback SHA-256 mismatch: {rb_sha} != {new_sha}"
        # Verify GDT checksums on all block groups
        vr.f.seek(1024)
        vsb = vr.f.read(1024)
        vuuid = vsb[0x68:0x78]
        vbpg = struct.unpack_from("<I", vsb, 0x20)[0]
        vng = (vr.blocks_count_lo + vbpg - 1) // vbpg
        for g in range(vng):
            vr.f.seek(vr.bgdt_offset + g * vr.desc_size)
            vgd = vr.f.read(vr.desc_size)
            stored = struct.unpack_from("<H", vgd, 30)[0]
            c = ext4_crc16(ext4_crc16(ext4_crc16(0xFFFF, vuuid), struct.pack("<I", g)), vgd[:30])
            assert stored == c, f"Group {g} GDT CRC16 mismatch: {hex(stored)} != {hex(c)}"
        free_mib = struct.unpack_from("<I", vsb, 0x0C)[0] * vr.block_size / 1048576.0
    finally:
        vr.close()

    print(f"[PASS] Updated {target_path} inside {sys_img_path}")
    print(f"       Size   : {new_size / 1048576:.2f} MiB ({new_size} bytes)")
    print(f"       SHA-256: {rb_sha} (100% bit-exact readback verified!)")
    print(f"       System : {free_mib:.2f} MiB free, all {vng} GDT CRC16 checksums verified!")


def main():
    ap = argparse.ArgumentParser(description="Inject debian-armhf.tar.xz into 384 MiB ext4 system.img")
    ap.add_argument("system_img", help="Path to 384 MiB ext4 system.img")
    ap.add_argument("tar_xz", help="Path to debian-armhf.tar.xz")
    ap.add_argument("--target", default="/etc/xiaomo/debian.tar.xz", help="Target path inside ext4")
    args = ap.parse_args()
    update_tarxz_in_system_img(args.system_img, args.tar_xz, args.target)


if __name__ == "__main__":
    main()
