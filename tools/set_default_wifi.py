"""
Bake a default Wi-Fi SSID and Password directly into debian_firmware/boot.img.
Usage:
    python set_default_wifi.py "YourWiFiSSID" "YourWiFiPassword"
(Leave password empty "" for an open Wi-Fi network.)
"""
import os, sys, struct, zlib, gzip, hashlib, re

if len(sys.argv) < 2:
    print('Usage: python set_default_wifi.py "SSID" ["PASSWORD"]')
    sys.exit(1)

ssid = sys.argv[1].replace('"', '\\"')
psk = sys.argv[2].replace('"', '\\"') if len(sys.argv) >= 3 else ""

boot_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "boot.img")
orig_boot = open(boot_path, "rb").read()
(magic, k_sz, k_addr, r_sz, r_addr, s_sz, s_addr, tags_addr, page_sz,
 unused1, unused2, name_bytes, cmdline_bytes, id_bytes, extra_cmdline) = struct.unpack(
    "<8s10I16s512s32s1024s", orig_boot[:1632]
)
assert magic == b"ANDROID!"
k_off = page_sz
k_aligned = ((k_sz + page_sz - 1) // page_sz) * page_sz
r_off = page_sz + k_aligned
kernel_data = orig_boot[k_off : k_off + k_sz]
cpio_raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(orig_boot[r_off : r_off + r_sz])

entries = []
pos = 0
while pos < len(cpio_raw):
    assert cpio_raw[pos:pos+6] == b"070701"
    hdr = cpio_raw[pos:pos+110].decode("ascii")
    fsize = int(hdr[54:62], 16)
    nsize = int(hdr[94:102], 16)
    fname = cpio_raw[pos+110 : pos+110+nsize-1].decode("utf-8")
    ds = (pos + 110 + nsize + 3) & ~3
    fdata = cpio_raw[ds : ds + fsize]
    pos = (ds + fsize + 3) & ~3
    if fname == "TRAILER!!!": break
    if fname == "sbin/mox_debian_init.sh":
        txt = fdata.decode("utf-8")
        txt = re.sub(r'^DEFAULT_SSID=".*"$', f'DEFAULT_SSID="{ssid}"', txt, flags=re.M)
        txt = re.sub(r'^DEFAULT_PSK=".*"$', f'DEFAULT_PSK="{psk}"', txt, flags=re.M)
        txt = re.sub(r'^SSID=.*$', f'SSID={ssid}', txt, count=1, flags=re.M)
        txt = re.sub(r'^PSK=.*$', f'PSK={psk}', txt, count=1, flags=re.M)
        fdata = txt.replace("\r\n", "\n").encode("utf-8")
    entries.append((hdr, fname, fdata))

out_cpio = bytearray()
for hdr, fname, fdata in entries:
    nb = fname.encode("utf-8") + b"\x00"
    new_hdr = (hdr[:54] + f"{len(fdata):08x}" + hdr[62:94] + f"{len(nb):08x}" + hdr[102:110]).encode("ascii")
    out_cpio.extend(new_hdr); out_cpio.extend(nb)
    while len(out_cpio) % 4 != 0: out_cpio.append(0)
    out_cpio.extend(fdata)
    while len(out_cpio) % 4 != 0: out_cpio.append(0)
out_cpio.extend(b"070701" + b"0"*48 + b"00000001" + b"0"*32 + b"0000000b" + b"00000000" + b"TRAILER!!!\x00")
while len(out_cpio) % 512 != 0: out_cpio.append(0)

new_rd = gzip.compress(bytes(out_cpio), compresslevel=9, mtime=0)
sha = hashlib.sha1()
sha.update(kernel_data); sha.update(struct.pack("<I", len(kernel_data)))
sha.update(new_rd); sha.update(struct.pack("<I", len(new_rd)))
sha.update(b""); sha.update(struct.pack("<I", 0))
new_id = sha.digest().ljust(32, b"\x00")

hdr_bytes = struct.pack(
    "<8s10I16s512s32s1024s", b"ANDROID!", len(kernel_data), k_addr, len(new_rd), r_addr,
    0, s_addr, tags_addr, page_sz, unused1, unused2, name_bytes, cmdline_bytes, new_id, extra_cmdline
).ljust(page_sz, b"\x00")
k_pad = kernel_data.ljust(k_aligned, b"\x00")
r_pad = new_rd.ljust(((len(new_rd) + page_sz - 1) // page_sz) * page_sz, b"\x00")
new_boot = (hdr_bytes + k_pad + r_pad).ljust(len(orig_boot), b"\x00")
open(boot_path, "wb").write(new_boot)
print(f"Updated default Wi-Fi in {boot_path}: SSID={ssid!r} (PSK_len={len(psk)})")
