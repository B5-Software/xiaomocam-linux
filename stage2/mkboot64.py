#!/usr/bin/env python3
"""
mkboot64.py — Pack an AArch64 Mainline Linux Image.gz + DTB + ARM64 initramfs
into an MT6737T LK-compatible 64-bit Android boot.img (K64 mode).

Key MT6737T LK K64 requirements:
  - kernel_addr = 0x40080000 (64-bit Image offset, NOT 32-bit 0x40008000!)
  - kernel payload = Image.gz + appended DTB (Image.gz-dtb)
  - cmdline includes `bootopt=64S3,32N2,64N2` so LK invokes BL31 EL1 AArch64 jump!
"""
import argparse
import hashlib
import os
import struct


def align_up(n, page):
    return ((n + page - 1) // page) * page


def main():
    ap = argparse.ArgumentParser(description="Build MT6737T 64-bit K64 Android boot.img")
    ap.add_argument("--kernel", required=True, help="Path to Image.gz (gzipped ARM64 Image)")
    ap.add_argument("--dtb", required=True, help="Path to compiled mt6737t-xiaomo-camera.dtb")
    ap.add_argument("--ramdisk", required=True, help="Path to initramfs.cpio.gz")
    ap.add_argument("--out", required=True, help="Output boot.img path")
    ap.add_argument("--cmdline", default=(
        "bootopt=64S3,32N2,64N2 console=ttyS0,921600n1 earlycon "
        "clk_ignore_unused pd_ignore_unused ignore_loglevel loglevel=8 rootwait rw"
    ))
    ap.add_argument("--pad-mib", type=int, default=16, help="Pad output to N MiB (default 16)")
    args = ap.parse_args()

    k_gz = open(args.kernel, "rb").read()
    dtb = open(args.dtb, "rb").read()
    rd = open(args.ramdisk, "rb").read()

    assert k_gz[:2] == b"\x1f\x8b", "Kernel must be gzip-compressed Image.gz!"
    assert dtb[:4] == b"\xd0\x0d\xfe\xed", "DTB must start with FDT magic 0xd00dfeed!"

    # Appended DTB right after Image.gz (standard MTK LK K64 Image.gz-dtb format)
    kernel_blob = k_gz + dtb

    page_sz = 2048
    k_addr = 0x40200000
    r_addr = 0x44000000
    s_addr = 0x40F00000
    tags_addr = 0x4E000000

    sha = hashlib.sha1()
    sha.update(kernel_blob)
    sha.update(struct.pack("<I", len(kernel_blob)))
    sha.update(rd)
    sha.update(struct.pack("<I", len(rd)))
    sha.update(b"")
    sha.update(struct.pack("<I", 0))
    boot_id = sha.digest().ljust(32, b"\x00")

    name = b"".ljust(16, b"\x00")
    cmdline = args.cmdline.encode("ascii")[:511].ljust(512, b"\x00")
    extra_cmdline = b"".ljust(1024, b"\x00")

    hdr = struct.pack(
        "<8s10I16s512s32s1024s",
        b"ANDROID!",
        len(kernel_blob), k_addr,
        len(rd), r_addr,
        0, s_addr,
        tags_addr, page_sz,
        0, 0,
        name, cmdline, boot_id, extra_cmdline,
    ).ljust(page_sz, b"\x00")

    k_pad = kernel_blob.ljust(align_up(len(kernel_blob), page_sz), b"\x00")
    r_pad = rd.ljust(align_up(len(rd), page_sz), b"\x00")

    img = hdr + k_pad + r_pad
    target_sz = args.pad_mib * 1024 * 1024
    assert len(img) <= target_sz, f"boot.img ({len(img)}B) exceeds {args.pad_mib} MiB partition!"
    img = img.ljust(target_sz, b"\x00")

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    open(args.out, "wb").write(img)
    print(f"[OK] Built 64-bit K64 boot.img: {args.out}")
    print(f"     Image.gz={len(k_gz)}B + DTB={len(dtb)}B = {len(kernel_blob)}B @ 0x{k_addr:08x}")
    print(f"     ramdisk ={len(rd)}B @ 0x{r_addr:08x}, tags=0x{tags_addr:08x}, total={len(img)//1048576} MiB")


if __name__ == "__main__":
    main()
