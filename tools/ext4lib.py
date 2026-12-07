import struct

class Ext4Reader:
    def __init__(self, path, mode="rb"):
        self.path = path
        self.f = open(path, mode)
        self.f.seek(1024)
        sb = self.f.read(1024)
        (self.inodes_count, self.blocks_count_lo, self.r_blocks_count_lo,
         self.free_blocks_count_lo, self.free_inodes_count, self.first_data_block,
         self.log_block_size, self.log_cluster_size, self.blocks_per_group,
         self.clusters_per_group, self.inodes_per_group) = struct.unpack("<11I", sb[:44])
        self.magic = struct.unpack("<H", sb[56:58])[0]
        assert self.magic == 0xEF53
        self.rev_level = struct.unpack("<I", sb[76:80])[0]
        self.inode_size = struct.unpack("<H", sb[88:90])[0] if self.rev_level >= 1 else 128
        self.feature_incompat = struct.unpack("<I", sb[96:100])[0]
        self.desc_size = struct.unpack("<H", sb[254:256])[0] if (self.feature_incompat & 0x80) else 32
        if self.desc_size < 32: self.desc_size = 32
        self.block_size = 1024 << self.log_block_size
        self.bgdt_offset = self.block_size if self.block_size > 1024 else 2048

    def close(self):
        self.f.close()

    def read_block(self, blk):
        self.f.seek(blk * self.block_size)
        return self.f.read(self.block_size)

    def get_group_desc(self, group):
        self.f.seek(self.bgdt_offset + group * self.desc_size)
        gd = self.f.read(self.desc_size)
        lo = struct.unpack("<I", gd[8:12])[0]
        hi = struct.unpack("<I", gd[40:44])[0] if self.desc_size >= 64 else 0
        return (hi << 32) | lo

    def read_inode(self, ino):
        group = (ino - 1) // self.inodes_per_group
        index = (ino - 1) % self.inodes_per_group
        itable_blk = self.get_group_desc(group)
        self.f.seek(itable_blk * self.block_size + index * self.inode_size)
        raw = self.f.read(self.inode_size)
        mode, uid, size_lo = struct.unpack("<HHI", raw[:8])
        flags = struct.unpack("<I", raw[32:36])[0]
        block = raw[40:100]
        size_hi = struct.unpack("<I", raw[108:112])[0]
        size = size_lo | (size_hi << 32) if (mode & 0xF000) == 0x8000 else size_lo
        return {"mode": mode, "size": size, "flags": flags, "block": block}

    def get_extents(self, ino):
        inode = self.read_inode(ino)
        assert inode["flags"] & 0x80000
        def walk(data):
            magic, entries, max_entries, depth = struct.unpack("<HHHH", data[:8])
            assert magic == 0xF30A
            out = []
            if depth == 0:
                for i in range(entries):
                    ee_block, ee_len, ee_start_hi, ee_start_lo = struct.unpack("<IHHI", data[12+i*12:24+i*12])
                    if ee_len > 32768: out.append((ee_block, ee_len - 32768, 0))
                    else: out.append((ee_block, ee_len, (ee_start_hi << 32) | ee_start_lo))
            else:
                for i in range(entries):
                    ei_block, ei_leaf_lo, ei_leaf_hi = struct.unpack("<IIH", data[12+i*12:22+i*12])
                    out.extend(walk(self.read_block((ei_leaf_hi << 32) | ei_leaf_lo)))
            return out
        return sorted(walk(inode["block"]), key=lambda x: x[0]), inode["size"]

    def read_file_by_inode(self, ino):
        extents, size = self.get_extents(ino)
        out = bytearray()
        cur_blk = 0
        for ee_block, ee_len, start in extents:
            if len(out) >= size: break
            if ee_block > cur_blk: out.extend(b"\x00" * ((ee_block - cur_blk) * self.block_size))
            if start == 0: out.extend(b"\x00" * (ee_len * self.block_size))
            else:
                self.f.seek(start * self.block_size)
                out.extend(self.f.read(min(ee_len * self.block_size, max(0, size - len(out)))))
            cur_blk = ee_block + ee_len
        return bytes(out[:size])

    def write_file_inplace_by_inode(self, ino, new_data):
        extents, size = self.get_extents(ino)
        assert len(new_data) == size, f"Size mismatch: {len(new_data)} != {size}"
        for ee_block, ee_len, start in extents:
            assert start != 0, "Cannot patch sparse hole in-place"
            file_off = ee_block * self.block_size
            if file_off >= size: break
            chunk_len = min(ee_len * self.block_size, size - file_off)
            self.f.seek(start * self.block_size)
            self.f.write(new_data[file_off:file_off+chunk_len])
        self.f.flush()

    def list_dir_inode(self, ino):
        raw = self.read_file_by_inode(ino)
        entries, pos = [], 0
        while pos + 8 <= len(raw):
            e_ino, rec_len, name_len, ft = struct.unpack("<IHBB", raw[pos:pos+8])
            if rec_len == 0: break
            if e_ino != 0:
                name = raw[pos+8:pos+8+name_len].decode("utf-8", "ignore")
                if name not in (".", ".."): entries.append((name, e_ino, ft))
            pos += rec_len
        return entries

    def resolve(self, path):
        ino = 2
        for p in [x for x in path.strip("/").split("/") if x]:
            found = next((e_ino for n, e_ino, _ in self.list_dir_inode(ino) if n == p), None)
            if found is None: return None
            ino = found
        return ino

    def read_bytes(self, path):
        ino = self.resolve(path)
        return None if ino is None else self.read_file_by_inode(ino)
