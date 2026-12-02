#!/usr/bin/env python3
"""Independent, read-only, minimal APFS parser that locates the xART `.gl` file.

Usage:
    python3 -I apfs_gl_locate.py IMAGE [--json] [--name REGEX] [--expect-block N]
                                       [--gl-scan PATH/TO/gl_scan.py] [--window N]

Operates only on an image file (opened read-only). It never writes anything.

Implemented from the Apple File System Reference:
  * NXSB container superblock; checkpoint descriptor ring scanned, every
    checkpoint validated (map blocks + ephemeral objects), newest valid xid wins
  * Fletcher-64 verified on EVERY object read (nodes, superblocks, maps, CIBs)
  * container object map -> APSB volume superblocks (name, role, flags, crypto)
  * volume object map -> fs-tree (inodes, dir records, xattrs, file extents)
  * extent-reference tree (ownership/refcount of the .gl physical extent)
  * snapshot metadata tree, space manager bitmap (allocation of neighbours)

Anything unexpected (bad checksum, wrong type/oid/xid, broken B-tree shape,
inconsistent counts, unsupported feature) raises ApfsError and the tool
exits with status 2.  Use it as a library: `Container(path)`.
"""
import argparse
import json
import os
import re
import struct
import subprocess
import sys

# --------------------------------------------------------------------------
# Constants (Apple File System Reference)
# --------------------------------------------------------------------------
NX_MAGIC = b"NXSB"
APFS_MAGIC = b"APSB"

OBJ_TYPE_MASK = 0x0000FFFF
OBJ_STORAGE_MASK = 0xC0000000
OBJ_VIRTUAL = 0x00000000
OBJ_EPHEMERAL = 0x80000000
OBJ_PHYSICAL = 0x40000000
OBJ_ENCRYPTED = 0x10000000

T_NX_SUPERBLOCK = 0x01
T_BTREE = 0x02
T_BTREE_NODE = 0x03
T_SPACEMAN = 0x05
T_SPACEMAN_CAB = 0x06
T_SPACEMAN_CIB = 0x07
T_OMAP = 0x0B
T_CHECKPOINT_MAP = 0x0C
T_FS = 0x0D
T_FSTREE = 0x0E
T_BLOCKREFTREE = 0x0F
T_SNAPMETATREE = 0x10

BTNODE_ROOT = 1
BTNODE_LEAF = 2
BTNODE_FIXED_KV_SIZE = 4
BTREE_INFO_SIZE = 40
KVOFF_INVALID = 0xFFFF

CHECKPOINT_MAP_LAST = 1
OMAP_VAL_DELETED = 1
OMAP_VAL_ENCRYPTED = 4  # spec: DELETED=1, SAVED=2, ENCRYPTED=4, NOHEADER=8

# j_key_t record types
J_SNAP_METADATA = 1
J_EXTENT = 2
J_INODE = 3
J_XATTR = 4
J_SIBLING_LINK = 5
J_DSTREAM_ID = 6
J_CRYPTO_STATE = 7
J_FILE_EXTENT = 8
J_DIR_REC = 9
J_DIR_STATS = 10
J_SNAP_NAME = 11
J_SIBLING_MAP = 12
J_FILE_INFO = 13
OBJ_ID_MASK = 0x0FFFFFFFFFFFFFFF
OBJ_TYPE_SHIFT = 60

ROOT_DIR_INO = 2
PRIV_DIR_INO = 3

INO_EXT_TYPE_NAME = 4
INO_EXT_TYPE_DSTREAM = 8

APFS_INCOMPAT_CASE_INSENSITIVE = 0x1
APFS_INCOMPAT_NORMALIZATION_INSENSITIVE = 0x8
APFS_INCOMPAT_SEALED_VOLUME = 0x20
APFS_FS_UNENCRYPTED = 0x1

ROLES = {
    0x000: "NONE", 0x001: "SYSTEM", 0x002: "USER", 0x004: "RECOVERY",
    0x008: "VM", 0x010: "PREBOOT", 0x020: "INSTALLER", 0x040: "DATA",
    0x080: "BASEBAND", 0x0C0: "UPDATE", 0x100: "XART", 0x140: "HARDWARE",
    0x180: "BACKUP", 0x1C0: "SIDECAR", 0x200: "RESERVED_10",
    0x240: "ENTERPRISE", 0x280: "RESERVED_12", 0x2C0: "PRELOGIN",
}
FS_FLAGS = {
    0x1: "UNENCRYPTED", 0x2: "EFFACEABLE", 0x4: "RESERVED_4", 0x8: "ONEKEY",
    0x10: "SPILLEDOVER", 0x20: "RUN_SPILLOVER_CLEANER",
    0x40: "ALWAYS_CHECK_EXTENTREF", 0x80: "PREVIOUSLY_SEALED", 0x100: "PFK",
    0x200: "UNKNOWN_200",
}
VOL_INCOMPAT = {
    0x1: "CASE_INSENSITIVE", 0x2: "DATALESS_SNAPS", 0x4: "ENC_ROLLED",
    0x8: "NORMALIZATION_INSENSITIVE", 0x10: "INCOMPLETE_RESTORE",
    0x20: "SEALED_VOLUME", 0x40: "PFK", 0x80: "EXTENT_PREALLOC_FLAG",
    0x100: "SECONDARY_FSROOT",
}
INODE_FLAGS = {
    0x1: "IS_APFS_PRIVATE", 0x2: "MAINTAIN_DIR_STATS", 0x4: "DIR_STATS_ORIGIN",
    0x8: "PROT_CLASS_EXPLICIT", 0x10: "WAS_CLONED", 0x20: "FLAG_UNUSED",
    0x40: "HAS_SECURITY_EA", 0x80: "BEING_TRUNCATED", 0x100: "HAS_FINDER_INFO",
    0x200: "IS_SPARSE", 0x400: "WAS_EVER_CLONED", 0x800: "ACTIVE_FILE_TRIMMED",
    0x1000: "PINNED_TO_MAIN", 0x2000: "PINNED_TO_TIER2",
    0x4000: "HAS_RSRC_FORK", 0x8000: "NO_RSRC_FORK",
    0x10000: "ALLOCATION_SPILLEDOVER", 0x20000: "FAST_PROMOTE",
    0x40000: "HAS_UNCOMPRESSED_SIZE", 0x80000: "IS_PURGEABLE",
    0x100000: "WANTS_TO_BE_PURGEABLE", 0x200000: "IS_SYNC_ROOT",
    0x400000: "SNAPSHOT_COW_EXEMPTION",
}
PEXT_KINDS = {0: "ANY", 1: "NEW", 2: "UPDATE", 3: "DEAD"}
DT_NAMES = {1: "fifo", 2: "chr", 4: "dir", 6: "blk", 8: "file", 10: "lnk",
            12: "sock", 14: "wht"}


class ApfsError(Exception):
    """Any inconsistency. The tool fails loudly rather than guessing."""


def flag_names(value, table):
    names = [n for bit, n in sorted(table.items()) if value & bit]
    rest = value & ~sum(table)
    if rest:
        names.append(f"0x{rest:x}")
    return names


def u16(b, o): return struct.unpack_from("<H", b, o)[0]
def u32(b, o): return struct.unpack_from("<I", b, o)[0]
def u64(b, o): return struct.unpack_from("<Q", b, o)[0]
def i32(b, o): return struct.unpack_from("<i", b, o)[0]


def fletcher64(data):
    """APFS object checksum over data[8:] (little-endian 32-bit words)."""
    mod = 0xFFFFFFFF
    s1 = s2 = 0
    # Summing in chunks keeps this fast enough in pure Python: the modular
    # reduction can be deferred for a few thousand words without overflow
    # concerns (Python ints are unbounded anyway).
    words = struct.unpack_from(f"<{(len(data) - 8) // 4}I", data, 8)
    for w in words:
        s1 += w
        s2 += s1
    s1 %= mod
    s2 %= mod
    c1 = mod - ((s1 + s2) % mod)
    c2 = mod - ((s1 + c1) % mod)
    return ((c2 % mod) << 32) | (c1 % mod)


def guid(b):
    """Format 16 raw bytes as an RFC-4122 UUID string (big-endian, as Apple prints)."""
    h = b.hex()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}".upper()


class ObjHeader:
    __slots__ = ("cksum", "oid", "xid", "type", "subtype")

    def __init__(self, b):
        self.cksum, self.oid, self.xid, self.type, self.subtype = \
            struct.unpack_from("<QQQII", b, 0)

    @property
    def otype(self):
        return self.type & OBJ_TYPE_MASK

    @property
    def storage(self):
        return self.type & OBJ_STORAGE_MASK


# --------------------------------------------------------------------------
# Image access
# --------------------------------------------------------------------------
class Image:
    """Read-only block reader. Every object read is checksum-verified."""

    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")  # read-only, never anything else
        self.size = os.fstat(self.f.fileno()).st_size
        self.bs = 4096  # replaced once the superblock is parsed
        self.reads = 0

    def raw(self, paddr, nblocks=1):
        if paddr < 0 or nblocks < 1 or (paddr + nblocks) * self.bs > self.size:
            raise ApfsError(f"block {paddr}+{nblocks} outside image "
                            f"({self.size // self.bs} blocks)")
        self.f.seek(paddr * self.bs)
        data = self.f.read(nblocks * self.bs)
        if len(data) != nblocks * self.bs:
            raise ApfsError(f"short read at block {paddr}")
        self.reads += 1
        return data

    def obj(self, paddr, *, otype=None, oid=None, xid_max=None, xid=None,
            subtype=None, storage=None, nblocks=1, what="object"):
        """Read an object, verify checksum and (optionally) header fields."""
        data = self.raw(paddr, nblocks)
        h = ObjHeader(data)
        if data == bytes(len(data)):
            raise ApfsError(f"{what} at block {paddr}: all zeroes")
        calc = fletcher64(data)
        if calc != h.cksum:
            raise ApfsError(f"{what} at block {paddr}: Fletcher-64 mismatch "
                            f"(stored {h.cksum:016x}, computed {calc:016x})")
        if otype is not None and h.otype != otype:
            raise ApfsError(f"{what} at block {paddr}: type 0x{h.otype:x}, "
                            f"expected 0x{otype:x}")
        if storage is not None and h.storage != storage:
            raise ApfsError(f"{what} at block {paddr}: storage 0x{h.storage:x}, "
                            f"expected 0x{storage:x}")
        if subtype is not None and h.subtype != subtype:
            raise ApfsError(f"{what} at block {paddr}: subtype 0x{h.subtype:x}, "
                            f"expected 0x{subtype:x}")
        if oid is not None and h.oid != oid:
            raise ApfsError(f"{what} at block {paddr}: oid 0x{h.oid:x}, "
                            f"expected 0x{oid:x}")
        if xid is not None and h.xid != xid:
            raise ApfsError(f"{what} at block {paddr}: xid {h.xid}, expected {xid}")
        if xid_max is not None and h.xid > xid_max:
            raise ApfsError(f"{what} at block {paddr}: xid {h.xid} is newer "
                            f"than checkpoint xid {xid_max}")
        return h, data


# --------------------------------------------------------------------------
# Generic B-tree walker
# --------------------------------------------------------------------------
class BTree:
    """Walks a whole B-tree, verifying every node.

    resolve(child_oid) -> (paddr, expected_xid_or_None) maps a child pointer
    to a physical block (identity for physical trees, omap for virtual ones).
    """

    def __init__(self, img, root_oid, resolve, *, subtype, physical, xid_max,
                 what, cmp_key=None):
        self.img, self.resolve = img, resolve
        self.subtype, self.physical, self.xid_max = subtype, physical, xid_max
        self.what, self.cmp_key = what, cmp_key
        self.node_paddrs = []   # every block this tree occupies
        self.records = []       # (key bytes, value bytes) in leaf order
        self.info = None
        self._walk(root_oid, is_root=True, level=None)
        # Cross-check the counts recorded in the root's btree_info_t.
        if self.info["key_count"] != len(self.records):
            raise ApfsError(f"{what}: btree_info key_count "
                            f"{self.info['key_count']} != {len(self.records)} leaf records")
        if self.info["node_count"] != len(self.node_paddrs):
            raise ApfsError(f"{what}: btree_info node_count "
                            f"{self.info['node_count']} != {len(self.node_paddrs)} nodes")
        if cmp_key:
            keys = [cmp_key(k) for k, _ in self.records]
            for a, b in zip(keys, keys[1:]):
                if a > b:
                    raise ApfsError(f"{what}: leaf keys out of order ({a} > {b})")

    def _walk(self, oid, is_root, level):
        paddr, exp_xid = self.resolve(oid)
        storage = OBJ_PHYSICAL if self.physical else OBJ_VIRTUAL
        h, node = self.img.obj(
            paddr, otype=T_BTREE if is_root else T_BTREE_NODE, oid=oid,
            subtype=self.subtype, storage=storage, xid_max=self.xid_max,
            xid=exp_xid, what=f"{self.what} node")
        self.node_paddrs.append(paddr)
        flags, lvl, nkeys = struct.unpack_from("<HHI", node, 32)
        if bool(flags & BTNODE_ROOT) != is_root:
            raise ApfsError(f"{self.what}: node {paddr} root flag mismatch")
        if level is not None and lvl != level:
            raise ApfsError(f"{self.what}: node {paddr} level {lvl}, expected {level}")
        if bool(flags & BTNODE_LEAF) != (lvl == 0):
            raise ApfsError(f"{self.what}: node {paddr} leaf flag/level mismatch")
        if is_root:
            bi = node[-BTREE_INFO_SIZE:]
            bflags, nsize, ksize, vsize, lkey, lval, kcount, ncount = \
                struct.unpack_from("<IIIIIIQQ", bi, 0)
            if nsize != self.img.bs:
                raise ApfsError(f"{self.what}: node_size {nsize} unsupported")
            self.info = dict(flags=bflags, node_size=nsize, key_size=ksize,
                             val_size=vsize, longest_key=lkey, longest_val=lval,
                             key_count=kcount, node_count=ncount)
        fixed = bool(flags & BTNODE_FIXED_KV_SIZE)
        toff, tlen = struct.unpack_from("<HH", node, 40)
        toc = 56 + toff
        key_start = toc + tlen
        val_end = len(node) - (BTREE_INFO_SIZE if is_root else 0)
        stride = 4 if fixed else 8
        if toc + nkeys * stride > key_start or key_start > val_end:
            raise ApfsError(f"{self.what}: node {paddr} table of contents overflow")
        if nkeys == 0 and not (is_root and lvl == 0):
            raise ApfsError(f"{self.what}: empty non-root node {paddr}")
        for i in range(nkeys):
            e = toc + i * stride
            if fixed:
                ko, vo = struct.unpack_from("<HH", node, e)
                kl = self.info["key_size"]
                vl = 8 if lvl > 0 else self.info["val_size"]
            else:
                ko, kl, vo, vl = struct.unpack_from("<HHHH", node, e)
            k0 = key_start + ko
            key = node[k0:k0 + kl]
            if len(key) != kl or k0 + kl > val_end:
                raise ApfsError(f"{self.what}: node {paddr} key {i} out of bounds")
            if vo == KVOFF_INVALID:
                raise ApfsError(f"{self.what}: node {paddr} entry {i} has no value")
            v0 = val_end - vo
            if v0 < key_start or v0 + vl > val_end:
                raise ApfsError(f"{self.what}: node {paddr} value {i} out of bounds")
            val = node[v0:v0 + vl]
            if lvl > 0:
                if vl != 8:
                    raise ApfsError(f"{self.what}: index value length {vl}")
                self._walk(u64(val, 0), is_root=False, level=lvl - 1)
            else:
                self.records.append((key, val))


# --------------------------------------------------------------------------
# Object map
# --------------------------------------------------------------------------
class Omap:
    def __init__(self, img, paddr, xid_max, what):
        self.paddr = paddr
        h, b = img.obj(paddr, otype=T_OMAP, storage=OBJ_PHYSICAL, oid=paddr,
                       xid_max=xid_max, what=f"{what} omap")
        self.flags, self.snap_count, self.tree_type, self.snap_tree_type = \
            struct.unpack_from("<IIII", b, 32)
        self.tree_oid, self.snap_tree_oid, self.most_recent_snap = \
            struct.unpack_from("<QQQ", b, 48)
        if self.tree_type & OBJ_STORAGE_MASK != OBJ_PHYSICAL:
            raise ApfsError(f"{what} omap tree is not physical")
        self.tree = BTree(img, self.tree_oid, lambda o: (o, None),
                          subtype=T_OMAP, physical=True, xid_max=xid_max,
                          what=f"{what} omap tree",
                          cmp_key=lambda k: struct.unpack("<QQ", k))
        self.map = {}  # oid -> list of (xid, flags, size, paddr)
        for k, v in self.tree.records:
            if len(k) != 16 or len(v) != 16:
                raise ApfsError(f"{what} omap: bad record size")
            oid, xid = struct.unpack("<QQ", k)
            vflags, size, pa = struct.unpack("<IIQ", v)
            self.map.setdefault(oid, []).append((xid, vflags, size, pa))
        self.what = what

    def lookup(self, oid, xid):
        """Newest mapping of oid with xid <= the given xid."""
        best = None
        for e in self.map.get(oid, []):
            if e[0] <= xid and (best is None or e[0] > best[0]):
                best = e
        if best is None:
            raise ApfsError(f"{self.what} omap: no mapping for oid 0x{oid:x} @xid {xid}")
        exid, vflags, size, pa = best
        if vflags & OMAP_VAL_DELETED:
            raise ApfsError(f"{self.what} omap: oid 0x{oid:x} is deleted")
        if vflags & OMAP_VAL_ENCRYPTED:
            raise ApfsError(f"{self.what} omap: oid 0x{oid:x} is software-encrypted "
                            "(unsupported)")
        if size != 4096:
            raise ApfsError(f"{self.what} omap: oid 0x{oid:x} size {size}")
        return pa, exid


# --------------------------------------------------------------------------
# Container
# --------------------------------------------------------------------------
class Container:
    def __init__(self, path):
        self.img = Image(path)
        self.anomalies = []
        self.owners = []  # (start, count, label): known users of blocks
        self._load_superblock()
        self._load_ephemeral()
        self.omap = Omap(self.img, self.omap_oid, self.xid, "container")
        self._own(self.omap.paddr, 1, "container omap_phys")
        for pa in self.omap.tree.node_paddrs:
            self._own(pa, 1, "container omap B-tree node")
        self._load_spaceman()
        self.volumes = []
        for idx, oid in enumerate(self.fs_oids):
            if oid:
                self.volumes.append(Volume(self, idx, oid))

    def _own(self, start, count, label):
        self.owners.append((start, count, label))

    # -- superblock / checkpoint ------------------------------------------------
    def _parse_nxsb(self, b):
        sb = {}
        sb["magic"] = b[32:36]
        sb["block_size"], sb["block_count"] = struct.unpack_from("<IQ", b, 36)
        sb["features"], sb["ro_compat"], sb["incompat"] = struct.unpack_from("<QQQ", b, 48)
        sb["uuid"] = guid(b[72:88])
        sb["next_oid"], sb["next_xid"] = struct.unpack_from("<QQ", b, 88)
        (sb["xp_desc_blocks"], sb["xp_data_blocks"], sb["xp_desc_base"],
         sb["xp_data_base"], sb["xp_desc_next"], sb["xp_data_next"],
         sb["xp_desc_index"], sb["xp_desc_len"], sb["xp_data_index"],
         sb["xp_data_len"]) = struct.unpack_from("<IIQQIIIIII", b, 104)
        sb["spaceman_oid"], sb["omap_oid"], sb["reaper_oid"] = \
            struct.unpack_from("<QQQ", b, 152)
        sb["max_file_systems"] = u32(b, 180)
        sb["fs_oids"] = list(struct.unpack_from("<100Q", b, 184))
        sb["blocked_out"] = struct.unpack_from("<QQ", b, 1240)
        sb["flags"] = u64(b, 1264)
        sb["efi_jumpstart"] = u64(b, 1272)
        sb["keylocker"] = struct.unpack_from("<QQ", b, 1296)
        sb["mkb_locked"] = struct.unpack_from("<QQ", b, 1392)
        return sb

    def _load_superblock(self):
        img = self.img
        h0, b0 = img.obj(0, otype=T_NX_SUPERBLOCK, storage=OBJ_EPHEMERAL,
                         what="block-0 NXSB")
        sb0 = self._parse_nxsb(b0)
        if sb0["magic"] != NX_MAGIC:
            raise ApfsError("block 0 is not an NXSB")
        if sb0["block_size"] != 4096:
            raise ApfsError(f"block size {sb0['block_size']} unsupported")
        if sb0["block_count"] * 4096 > img.size:
            raise ApfsError(f"image ({img.size} B) smaller than container "
                            f"({sb0['block_count']} blocks)")
        if sb0["xp_desc_blocks"] & 0x80000000:
            raise ApfsError("checkpoint descriptor area is a B-tree (unsupported)")
        self.block0_xid = h0.xid
        base, nblk = sb0["xp_desc_base"], sb0["xp_desc_blocks"]
        self.cp_scan = []  # (paddr, xid, status)
        best = None
        for i in range(nblk):
            pa = base + i
            try:
                h, b = img.obj(pa, what="checkpoint descriptor")
            except ApfsError as e:
                if img.raw(pa) == bytes(img.bs):
                    continue
                self.cp_scan.append((pa, None, f"bad: {e}"))
                continue
            if h.otype != T_NX_SUPERBLOCK:
                continue
            sb = self._parse_nxsb(b)
            try:
                if sb["magic"] != NX_MAGIC:
                    raise ApfsError("bad magic")
                self._validate_checkpoint(sb, h, pa, base, nblk)
                self.cp_scan.append((pa, h.xid, "valid"))
                if best is None or h.xid > best[1].xid:
                    best = (pa, h, b, sb)
            except ApfsError as e:
                self.cp_scan.append((pa, h.xid, f"invalid: {e}"))
        if best is None:
            raise ApfsError("no valid checkpoint found")
        newest_any = max((x for _, x, _ in self.cp_scan if x), default=None)
        if newest_any is not None and newest_any > best[1].xid:
            self.anomalies.append(f"a newer NXSB (xid {newest_any}) exists in the "
                                  "descriptor ring but its checkpoint is invalid")
        if self.block0_xid > best[1].xid:
            self.anomalies.append(f"block-0 NXSB xid {self.block0_xid} is newer than "
                                  f"newest valid checkpoint {best[1].xid}")
        self.sb_paddr, h, _, sb = best
        self.xid = h.xid
        self.sb = sb
        self.bs = sb["block_size"]
        self.block_count = sb["block_count"]
        self.omap_oid = sb["omap_oid"]
        self.fs_oids = sb["fs_oids"][:sb["max_file_systems"]]
        self.uuid = sb["uuid"]
        self._own(0, 1, "NXSB (block 0)")
        self._own(base, nblk, "checkpoint descriptor ring")
        self._own(sb["xp_data_base"], sb["xp_data_blocks"], "checkpoint data ring")
        if sb["keylocker"][1]:
            self._own(sb["keylocker"][0], sb["keylocker"][1], "container keybag")
        if sb["mkb_locked"][1]:
            self._own(sb["mkb_locked"][0], sb["mkb_locked"][1], "media keybag (locked)")
        if sb["blocked_out"][1]:
            self._own(sb["blocked_out"][0], sb["blocked_out"][1], "blocked-out range")
        if sb["efi_jumpstart"]:
            self._own(sb["efi_jumpstart"], 1, "EFI jumpstart")

    def _validate_checkpoint(self, sb, h, pa, base, nblk):
        """A checkpoint = len-1 map blocks + the NXSB, contiguous (mod ring)."""
        idx, ln = sb["xp_desc_index"], sb["xp_desc_len"]
        if sb["xp_desc_base"] != base or sb["xp_desc_blocks"] != nblk:
            raise ApfsError("descriptor area geometry differs from block 0")
        if idx >= nblk or not 2 <= ln <= nblk:
            raise ApfsError(f"bad desc index/len {idx}/{ln}")
        if base + (idx + ln - 1) % nblk != pa:
            raise ApfsError("NXSB is not the last block of its checkpoint")
        self._cp_maps = []
        for j in range(ln - 1):
            mpa = base + (idx + j) % nblk
            mh, mb = self.img.obj(mpa, otype=T_CHECKPOINT_MAP, xid=h.xid,
                                  storage=OBJ_PHYSICAL, what="checkpoint map")
            cflags, count = struct.unpack_from("<II", mb, 32)
            if bool(cflags & CHECKPOINT_MAP_LAST) != (j == ln - 2):
                raise ApfsError("checkpoint LAST flag misplaced")
            if 40 + count * 40 > len(mb):
                raise ApfsError("checkpoint map count overflow")
            for i in range(count):
                t, st, size, _, fs_oid, oid, epa = struct.unpack_from("<IIIIQQQ", mb, 40 + i * 40)
                if size % 4096:
                    raise ApfsError(f"ephemeral object size {size}")
                self.img.obj(epa, otype=t & OBJ_TYPE_MASK, oid=oid, xid=h.xid,
                             nblocks=size // 4096, what="ephemeral object")
                self._cp_maps.append(dict(type=t, subtype=st, size=size,
                                          fs_oid=fs_oid, oid=oid, paddr=epa))
        self.cp_maps = list(self._cp_maps)

    def _load_ephemeral(self):
        # re-run validation of the chosen checkpoint so cp_maps belong to it
        sb = self.sb
        h = ObjHeader(self.img.raw(self.sb_paddr))
        self._validate_checkpoint(sb, h, self.sb_paddr, sb["xp_desc_base"],
                                  sb["xp_desc_blocks"])
        self.ephemeral = {m["oid"]: m for m in self.cp_maps}

    # -- space manager -------------------------------------------------------
    def _load_spaceman(self):
        m = self.ephemeral.get(self.sb["spaceman_oid"])
        if m is None:
            raise ApfsError("spaceman oid not in checkpoint map")
        _, b = self.img.obj(m["paddr"], otype=T_SPACEMAN, oid=m["oid"],
                            nblocks=m["size"] // 4096, what="spaceman")
        bs, bpc, cpc, cpcab = struct.unpack_from("<IIII", b, 32)
        blk_count, chunk_count, cib_count, cab_count, free_count, addr_off = \
            struct.unpack_from("<QQIIQI", b, 48)
        if bs != self.bs:
            raise ApfsError("spaceman block size mismatch")
        self.sm = dict(blocks_per_chunk=bpc, chunks_per_cib=cpc,
                       block_count=blk_count, chunk_count=chunk_count,
                       cib_count=cib_count, cab_count=cab_count,
                       free_count=free_count)
        n = cab_count if cab_count else cib_count
        addrs = list(struct.unpack_from(f"<{n}Q", b, addr_off))
        if cab_count:
            cibs = []
            for pa in addrs:
                _, cb = self.img.obj(pa, otype=T_SPACEMAN_CAB, xid_max=self.xid,
                                     what="spaceman CAB")
                self._own(pa, 1, "spaceman CAB")
                cnt = u32(cb, 36)
                cibs += list(struct.unpack_from(f"<{cnt}Q", cb, 40))
            addrs = cibs
        self.chunks = []  # (start_block, block_count, free_count, bitmap_paddr)
        for pa in addrs:
            _, cb = self.img.obj(pa, otype=T_SPACEMAN_CIB, xid_max=self.xid,
                                 what="spaceman CIB")
            self._own(pa, 1, "spaceman chunk-info block")
            cnt = u32(cb, 36)
            for i in range(cnt):
                cxid, caddr, cbc, cfree, cbm = struct.unpack_from("<QQIIQ", cb, 40 + 32 * i)
                self.chunks.append((caddr, cbc, cfree, cbm))
                if cbm:
                    self._own(cbm, 1, "spaceman bitmap block")
        total_free = sum(c[2] for c in self.chunks)
        if total_free != free_count:
            self.anomalies.append(f"spaceman free_count {free_count} != sum of "
                                  f"chunk free counts {total_free}")
        self._bitmaps = {}

    def allocated(self, paddr):
        """True/False from the space-manager bitmap (None if unknown)."""
        for start, cnt, free, bm in self.chunks:
            if start <= paddr < start + cnt:
                if bm == 0:
                    return False
                if bm not in self._bitmaps:
                    raw = self.img.raw(bm)
                    # recount free bits to verify the bitmap against the CIB
                    used = sum(bin(x).count("1") for x in raw[:(cnt + 7) // 8])
                    if cnt - used != free:
                        self.anomalies.append(
                            f"bitmap {bm}: {cnt - used} free bits, CIB says {free}")
                    self._bitmaps[bm] = raw
                i = paddr - start
                return bool(self._bitmaps[bm][i // 8] >> (i % 8) & 1)
        return None

    def owners_of(self, paddr):
        return sorted({lbl for s, c, lbl in self.owners if s <= paddr < s + c})


# --------------------------------------------------------------------------
# Volume
# --------------------------------------------------------------------------
class Volume:
    def __init__(self, nx, index, fs_oid):
        self.nx, self.index, self.fs_oid = nx, index, fs_oid
        img = nx.img
        pa, exid = nx.omap.lookup(fs_oid, nx.xid)
        h, b = img.obj(pa, otype=T_FS, oid=fs_oid, xid=exid, storage=OBJ_VIRTUAL,
                       xid_max=nx.xid, what=f"APSB vol{index}")
        if b[32:36] != APFS_MAGIC:
            raise ApfsError(f"vol{index}: bad APSB magic")
        self.apsb_paddr, self.apsb_xid = pa, h.xid
        fs_index = u32(b, 36)
        if fs_index != index:
            raise ApfsError(f"vol{index}: apfs_fs_index {fs_index}")
        self.features, self.ro_compat, self.incompat = struct.unpack_from("<QQQ", b, 40)
        self.crypt_major, self.crypt_minor, self.crypt_flags, self.pclass = \
            struct.unpack_from("<HHII", b, 96)
        (self.root_tree_type, self.extentref_tree_type, self.snap_meta_tree_type) = \
            struct.unpack_from("<III", b, 116)
        (self.omap_oid, self.root_tree_oid, self.extentref_tree_oid,
         self.snap_meta_tree_oid) = struct.unpack_from("<QQQQ", b, 128)
        self.next_obj_id, self.num_files, self.num_dirs, self.num_symlinks, \
            self.num_other, self.num_snapshots = struct.unpack_from("<QQQQQQ", b, 176)
        self.uuid = guid(b[240:256])
        self.fs_flags = u64(b, 264)
        self.formatted_by = b[272:304].split(b"\0")[0].decode("utf-8", "replace")
        self.modified_by = []
        for i in range(8):
            o = 320 + 48 * i
            name = b[o:o + 32].split(b"\0")[0].decode("utf-8", "replace")
            if name:
                self.modified_by.append(dict(id=name, xid=u64(b, o + 40)))
        self.name = b[704:960].split(b"\0")[0].decode("utf-8", "replace")
        self.role = u16(b, 964)
        self.er_state_oid = u64(b, 976)
        self.volume_group_id = guid(b[1008:1024])
        self.integrity_meta_oid, self.fext_tree_oid = struct.unpack_from("<QQ", b, 1024)

        nx._own(pa, 1, f"APSB vol{index} '{self.name}'")
        if self.incompat & APFS_INCOMPAT_SEALED_VOLUME:
            raise ApfsError(f"vol{index} '{self.name}' is sealed (unsupported)")
        self.omap = Omap(img, self.omap_oid, nx.xid, f"vol{index}")
        nx._own(self.omap.paddr, 1, f"vol{index} '{self.name}' omap_phys")
        for npa in self.omap.tree.node_paddrs:
            nx._own(npa, 1, f"vol{index} '{self.name}' omap node")
        # Every object version mapped by the volume omap (incl. ones kept for
        # snapshots) is a metadata block of this volume.
        for oid, ents in self.omap.map.items():
            for exid2, _, size, mpa in ents:
                nx._own(mpa, size // 4096, f"vol{index} '{self.name}' virtual obj "
                                           f"0x{oid:x}@{exid2}")
        self.hashed_names = bool(self.incompat & (APFS_INCOMPAT_CASE_INSENSITIVE |
                                                  APFS_INCOMPAT_NORMALIZATION_INSENSITIVE))
        if self.root_tree_type & OBJ_STORAGE_MASK != OBJ_VIRTUAL:
            raise ApfsError(f"vol{index}: fs-tree is not virtual (unsupported)")
        self.fstree = BTree(img, self.root_tree_oid,
                            lambda o: self.omap.lookup(o, nx.xid),
                            subtype=T_FSTREE, physical=False, xid_max=nx.xid,
                            what=f"vol{index} fs-tree",
                            cmp_key=lambda k: (u64(k, 0) & OBJ_ID_MASK, u64(k, 0) >> 60))
        self._parse_fs_records()
        # Extent-reference tree (physical).
        self.extentrefs = []
        if self.extentref_tree_oid:
            if self.extentref_tree_type & OBJ_STORAGE_MASK != OBJ_PHYSICAL:
                raise ApfsError(f"vol{index}: extentref tree not physical")
            t = BTree(img, self.extentref_tree_oid, lambda o: (o, None),
                      subtype=T_BLOCKREFTREE, physical=True, xid_max=nx.xid,
                      what=f"vol{index} extentref tree",
                      cmp_key=lambda k: u64(k, 0) & OBJ_ID_MASK)
            for npa in t.node_paddrs:
                nx._own(npa, 1, f"vol{index} '{self.name}' extentref node")
            for k, v in t.records:
                kt = u64(k, 0) >> OBJ_TYPE_SHIFT
                if kt != J_EXTENT or len(v) != 20:
                    raise ApfsError(f"vol{index}: unexpected extentref record")
                lk, owner, refcnt = struct.unpack("<QQi", v)
                self.extentrefs.append(dict(
                    paddr=u64(k, 0) & OBJ_ID_MASK, blocks=lk & OBJ_ID_MASK,
                    kind=PEXT_KINDS.get(lk >> 60, lk >> 60), owner=owner,
                    refcnt=refcnt))
        # Snapshot metadata tree (physical).
        self.snapshots = []
        if self.snap_meta_tree_oid:
            t = BTree(img, self.snap_meta_tree_oid, lambda o: (o, None),
                      subtype=T_SNAPMETATREE, physical=True, xid_max=nx.xid,
                      what=f"vol{index} snap-meta tree")
            for npa in t.node_paddrs:
                nx._own(npa, 1, f"vol{index} '{self.name}' snap-meta node")
            for k, v in t.records:
                kt = u64(k, 0) >> OBJ_TYPE_SHIFT
                if kt == J_SNAP_METADATA:
                    er_oid, sb_oid, ctime, chtime, inum, ertype, sflags, nlen = \
                        struct.unpack_from("<QQQQQIIH", v, 0)
                    self.snapshots.append(dict(
                        xid=u64(k, 0) & OBJ_ID_MASK, extentref_tree=er_oid,
                        sblock=sb_oid, flags=sflags,
                        name=v[50:50 + nlen].split(b"\0")[0].decode("utf-8", "replace")))
        if len(self.snapshots) != self.num_snapshots:
            raise ApfsError(f"vol{index}: {len(self.snapshots)} snapshots in tree, "
                            f"APSB says {self.num_snapshots}")

    @property
    def role_name(self):
        return ROLES.get(self.role, f"0x{self.role:x}")

    @property
    def encrypted(self):
        return not (self.fs_flags & APFS_FS_UNENCRYPTED)

    # -- fs-tree records -------------------------------------------------------
    def _parse_fs_records(self):
        self.inodes, self.children, self.extents = {}, {}, {}
        self.xattrs, self.dstream_refs, self.other_types = {}, {}, {}
        for k, v in self.fstree.records:
            hdr = u64(k, 0)
            oid, typ = hdr & OBJ_ID_MASK, hdr >> OBJ_TYPE_SHIFT
            if typ == J_INODE:
                self.inodes[oid] = self._parse_inode(oid, v)
            elif typ == J_DIR_REC:
                if self.hashed_names:
                    nlh = u32(k, 8)
                    nlen, name = nlh & 0x3FF, k[12:]
                else:
                    nlen, name = u16(k, 8), k[10:]
                if len(name) != nlen or not name.endswith(b"\0"):
                    raise ApfsError(f"vol{self.index}: malformed dir-rec key {k.hex()}")
                file_id, date_added, dflags = struct.unpack_from("<QQH", v, 0)
                self.children.setdefault(oid, []).append(dict(
                    name=name[:-1].decode("utf-8", "replace"), ino=file_id,
                    dtype=DT_NAMES.get(dflags & 0xF, dflags & 0xF)))
            elif typ == J_FILE_EXTENT:
                laddr = u64(k, 8)
                lf, pblk, crypto = struct.unpack_from("<QQQ", v, 0)
                self.extents.setdefault(oid, []).append(dict(
                    logical=laddr, length=lf & 0x00FFFFFFFFFFFFFF, flags=lf >> 56,
                    pblock=pblk, crypto_id=crypto))
            elif typ == J_XATTR:
                nlen = u16(k, 8)
                xname = k[10:10 + nlen].split(b"\0")[0].decode("utf-8", "replace")
                xflags, xlen = struct.unpack_from("<HH", v, 0)
                self.xattrs.setdefault(oid, []).append(dict(name=xname, flags=xflags,
                                                            len=xlen))
            elif typ == J_DSTREAM_ID:
                self.dstream_refs[oid] = u32(v, 0)
            else:
                self.other_types[typ] = self.other_types.get(typ, 0) + 1
        # Record file extents in the ownership map.
        for priv, exts in self.extents.items():
            label = self.path_of_private(priv)
            for e in exts:
                if e["pblock"]:
                    self.nx._own(e["pblock"], -(-e["length"] // 4096),
                                 f"vol{self.index} '{self.name}' file {label}")

    def _parse_inode(self, ino, v):
        (parent, private, ctime, mtime, chtime, atime, iflags, nlink, pclass,
         wgen, bsd, uid, gid, mode, _, usize) = struct.unpack_from(
            "<QQQQQQQiIIIIIHHQ", v, 0)
        r = dict(ino=ino, parent=parent, private_id=private, internal_flags=iflags,
                 flags=flag_names(iflags, INODE_FLAGS), nlink=nlink,
                 protection_class=pclass, write_gen=wgen, bsd_flags=bsd,
                 uid=uid, gid=gid, mode=f"0o{mode:o}", mtime_ns=mtime,
                 name=None, size=None, alloced=None, default_crypto_id=None)
        if len(v) > 92:
            nx, used = struct.unpack_from("<HH", v, 92)
            data = 96 + 4 * nx
            off = data
            for i in range(nx):
                xt, xf, xs = struct.unpack_from("<BBH", v, 96 + 4 * i)
                field = v[off:off + xs]
                if len(field) != xs:
                    raise ApfsError(f"inode {ino}: xfield overflow")
                if xt == INO_EXT_TYPE_NAME:
                    r["name"] = field.split(b"\0")[0].decode("utf-8", "replace")
                elif xt == INO_EXT_TYPE_DSTREAM:
                    r["size"], r["alloced"], r["default_crypto_id"] = \
                        struct.unpack_from("<QQQ", field, 0)
                off += (xs + 7) & ~7
            if off - data != used:
                raise ApfsError(f"inode {ino}: xf_used_data {used} != {off - data}")
        return r

    def walk(self, ino=ROOT_DIR_INO, prefix="", seen=None):
        """Yield (path, dirent, inode) for the whole tree under ino."""
        seen = seen if seen is not None else set()
        if ino in seen:
            raise ApfsError(f"vol{self.index}: directory cycle at {ino}")
        seen.add(ino)
        for d in sorted(self.children.get(ino, []), key=lambda d: d["name"]):
            path = f"{prefix}/{d['name']}"
            node = self.inodes.get(d["ino"])
            if node is None:
                raise ApfsError(f"vol{self.index}: dir-rec {path} -> missing inode {d['ino']}")
            yield path, d, node
            if d["dtype"] == "dir":
                yield from self.walk(d["ino"], path, seen)

    def path_of_private(self, priv):
        for ino, n in self.inodes.items():
            if n["private_id"] == priv and n["size"] is not None:
                names = []
                cur, guard = ino, 0
                while cur not in (1, ROOT_DIR_INO) and guard < 64:
                    nn = self.inodes.get(cur)
                    if nn is None:
                        break
                    names.append(nn["name"] or f"#{cur}")
                    cur, guard = nn["parent"], guard + 1
                return "/" + "/".join(reversed(names))
        return f"<private {priv}>"


# --------------------------------------------------------------------------
# .gl location
# --------------------------------------------------------------------------
def locate_gl(nx, name_re=r"\.gl$"):
    """Return (volume, path, inode, extents) for the xART gigalocker file."""
    xart = [v for v in nx.volumes if v.role == 0x100]
    if len(xart) != 1:
        raise ApfsError(f"expected exactly one xART-role volume, found {len(xart)}")
    vol = xart[0]
    rx = re.compile(name_re)
    hits = [(p, d, n) for p, d, n in vol.walk() if d["dtype"] == "file" and rx.search(p)]
    if len(hits) != 1:
        raise ApfsError(f"expected exactly one file matching {name_re!r} in xART, "
                        f"found {[h[0] for h in hits]}")
    path, _, inode = hits[0]
    exts = sorted(vol.extents.get(inode["private_id"], []), key=lambda e: e["logical"])
    if not exts:
        raise ApfsError(f"{path}: no file extents")
    pos = 0
    for e in exts:
        if e["logical"] != pos:
            raise ApfsError(f"{path}: extent gap/overlap at logical {pos}")
        if e["length"] % nx.bs or e["pblock"] == 0:
            raise ApfsError(f"{path}: unaligned or sparse extent {e}")
        if e["flags"]:
            raise ApfsError(f"{path}: extent flags 0x{e['flags']:x}")
        pos += e["length"]
    if inode["size"] is None or pos < inode["size"]:
        raise ApfsError(f"{path}: extents cover {pos} B < size {inode['size']}")
    return vol, path, inode, exts


def read_file(nx, exts, size):
    """Concatenate a file's extents (logical order) and truncate to size."""
    out = bytearray()
    for e in exts:
        out += nx.img.raw(e["pblock"], e["length"] // nx.bs)
    return bytes(out[:size])


def extentref_for(vol, pblock, nblocks):
    """Extent-ref records overlapping [pblock, pblock+nblocks)."""
    return [r for r in vol.extentrefs
            if r["paddr"] < pblock + nblocks and pblock < r["paddr"] + r["blocks"]]


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------
def neighbourhood(nx, start, count, window):
    """Runs of blocks around [start, start+count) with owner and alloc state."""
    lo, hi = max(0, start - window), min(nx.block_count, start + count + window)
    runs = []
    for pa in range(lo, hi):
        key = (tuple(nx.owners_of(pa)), nx.allocated(pa))
        if runs and runs[-1]["key"] == key and runs[-1]["end"] == pa:
            runs[-1]["end"] = pa + 1
        else:
            runs.append(dict(start=pa, end=pa + 1, key=key))
    return [dict(start=r["start"], end=r["end"] - 1, owners=list(r["key"][0]),
                 allocated=r["key"][1]) for r in runs]


def nearest_owner(nx, start, end, direction, gl_label):
    """Nearest block outside the .gl extent carrying any owner/allocation."""
    pa = start - 1 if direction < 0 else end + 1
    while 0 <= pa < nx.block_count:
        own = [o for o in nx.owners_of(pa) if o != gl_label]
        if own or nx.allocated(pa):
            return dict(block=pa, distance=abs(pa - (start if direction < 0 else end)),
                        owners=own, allocated=nx.allocated(pa))
        pa += direction
    return None


def gl_scan_crosscheck(gl_scan, image):
    out = subprocess.run([sys.executable, "-I", gl_scan, image], capture_output=True,
                         text=True, timeout=600)
    m = re.search(r"first record at byte 0x([0-9a-f]+) \(APFS block (\d+)\)", out.stdout)
    if out.returncode != 0 or not m:
        raise ApfsError(f"gl_scan.py failed: rc={out.returncode} {out.stderr[-300:]}")
    nrec = re.search(r"records: (\d+) valid", out.stdout)
    return dict(first_record_block=int(m.group(2)), valid_records=int(nrec.group(1)))


def build_report(nx, args):
    rep = dict(image=nx.img.path, container=dict(
        uuid=nx.uuid, block_size=nx.bs, block_count=nx.block_count, xid=nx.xid,
        superblock_paddr=nx.sb_paddr, block0_xid=nx.block0_xid,
        checkpoint_desc=[nx.sb["xp_desc_base"], nx.sb["xp_desc_blocks"]],
        checkpoint_data=[nx.sb["xp_data_base"], nx.sb["xp_data_blocks"]],
        checkpoints_seen=[dict(paddr=p, xid=x, status=s) for p, x, s in nx.cp_scan],
        omap_paddr=nx.omap.paddr, omap_entries=sum(len(v) for v in nx.omap.map.values()),
        spaceman=nx.sm, keylocker=list(nx.sb["keylocker"]),
        ephemeral=[dict(oid=m["oid"], type=f"0x{m['type']:x}", paddr=m["paddr"],
                        size=m["size"]) for m in nx.cp_maps]))
    rep["volumes"] = []
    for v in nx.volumes:
        rep["volumes"].append(dict(
            index=v.index, name=v.name, role=v.role_name, role_raw=v.role,
            uuid=v.uuid, fs_oid=v.fs_oid, apsb_paddr=v.apsb_paddr, apsb_xid=v.apsb_xid,
            fs_flags=flag_names(v.fs_flags, FS_FLAGS), encrypted=v.encrypted,
            crypto=dict(major=v.crypt_major, minor=v.crypt_minor,
                        cpflags=v.crypt_flags, persistent_class=v.pclass),
            incompat=flag_names(v.incompat, VOL_INCOMPAT),
            files=v.num_files, dirs=v.num_dirs, snapshots=v.snapshots,
            formatted_by=v.formatted_by, modified_by=v.modified_by,
            volume_group=v.volume_group_id, fstree_nodes=len(v.fstree.node_paddrs),
            fstree_records=len(v.fstree.records), extentref_records=len(v.extentrefs),
            tree=[dict(path=p, ino=n["ino"], type=d["dtype"], size=n["size"])
                  for p, d, n in v.walk()]))
        # Soft consistency checks: everything reachable from the root, counts agree.
        reach = {n["ino"] for _, _, n in v.walk()} | {ROOT_DIR_INO, PRIV_DIR_INO}
        orphans = sorted(set(v.inodes) - reach)
        nfiles = sum(1 for _, d, _ in v.walk() if d["dtype"] == "file")
        rep["volumes"][-1]["unreachable_inodes"] = orphans
        if orphans:
            nx.anomalies.append(f"vol{v.index}: inodes not reachable from root: {orphans}")
        if nfiles != v.num_files:
            nx.anomalies.append(f"vol{v.index}: {nfiles} files in tree, APSB num_files "
                                f"{v.num_files}")
        if v.other_types:
            rep["volumes"][-1]["other_record_types"] = v.other_types
    vol, path, inode, exts = locate_gl(nx, args.name)
    start = exts[0]["pblock"]
    nblocks = sum(e["length"] for e in exts) // nx.bs
    contiguous = all(a["pblock"] + a["length"] // nx.bs == b["pblock"]
                     for a, b in zip(exts, exts[1:]))
    gl_label = f"vol{vol.index} '{vol.name}' file {path}"
    gl = dict(volume=vol.name, path=path, inode=inode, xattrs=vol.xattrs.get(inode["ino"], []),
              dstream_refcnt=vol.dstream_refs.get(inode["private_id"]),
              extents=exts, contiguous=contiguous, first_block=start, blocks=nblocks,
              byte_offset=start * nx.bs,
              cloned=bool(inode["internal_flags"] & 0x410),
              extentref=extentref_for(vol, start, nblocks),
              volume_snapshots=len(vol.snapshots),
              allocated_in_spaceman=all(nx.allocated(e["pblock"] + i)
                                        for e in exts for i in range(e["length"] // nx.bs)))
    # Every block of the .gl must be owned by the .gl only.
    shared = set()
    for e in exts:
        for i in range(e["length"] // nx.bs):
            for o in nx.owners_of(e["pblock"] + i):
                if o != gl_label:
                    shared.add(o)
    gl["other_owners_of_gl_blocks"] = sorted(shared)
    if shared:
        nx.anomalies.append(f".gl blocks also claimed by: {sorted(shared)}")
    if gl["cloned"]:
        nx.anomalies.append(".gl inode has WAS_CLONED/WAS_EVER_CLONED")
    if not gl["allocated_in_spaceman"]:
        nx.anomalies.append(".gl blocks not all marked allocated in spaceman bitmap")
    for r in gl["extentref"]:
        if r["owner"] != inode["private_id"] or r["refcnt"] != 1:
            nx.anomalies.append(f".gl extentref owner/refcnt unexpected: {r}")
    if any(e["crypto_id"] for e in exts):
        nx.anomalies.append(".gl extents carry a non-zero crypto_id")
    # Cross-check against gl_scan's heuristic result.
    if args.expect_block is not None:
        eb = args.expect_block
        inside = start <= eb < start + nblocks
        on_grid = inside and ((eb - start) * nx.bs) % 0x9000 == 0
        gl["expect_block"] = dict(block=eb, inside_extent=inside, on_slot_grid=on_grid,
                                  slot_index=((eb - start) * nx.bs) // 0x9000 if on_grid else None)
        if not on_grid:
            raise ApfsError(f"cross-check FAILED: block {eb} not on the .gl slot grid "
                            f"(extent {start}+{nblocks})")
    if args.gl_scan:
        gs = gl_scan_crosscheck(args.gl_scan, nx.img.path)
        b = gs["first_record_block"]
        gs["inside_extent"] = start <= b < start + nblocks
        gs["on_slot_grid"] = gs["inside_extent"] and ((b - start) * nx.bs) % 0x9000 == 0
        gl["gl_scan"] = gs
        if not gs["on_slot_grid"]:
            raise ApfsError(f"cross-check FAILED: gl_scan block {b} vs extent {start}+{nblocks}")
    rep["gl"] = gl
    rep["adjacency"] = dict(
        window=args.window,
        before=nearest_owner(nx, start, start + nblocks - 1, -1, gl_label),
        after=nearest_owner(nx, start, start + nblocks - 1, +1, gl_label),
        runs=neighbourhood(nx, start, nblocks, args.window))
    rep["anomalies"] = nx.anomalies
    rep["blocks_read"] = nx.img.reads
    return rep


def print_text(rep):
    c = rep["container"]
    print(f"Container {c['uuid']}  {c['block_count']} x {c['block_size']} B  "
          f"xid {c['xid']} (NXSB @ block {c['superblock_paddr']}, block-0 xid {c['block0_xid']})")
    ok = sum(1 for x in c["checkpoints_seen"] if x["status"] == "valid")
    print(f"  checkpoint desc ring {c['checkpoint_desc']}, data ring {c['checkpoint_data']}, "
          f"{ok} valid checkpoints, {len(c['checkpoints_seen']) - ok} invalid")
    for x in c["checkpoints_seen"]:
        if x["status"] != "valid":
            print(f"    ! desc block {x['paddr']} xid {x['xid']}: {x['status']}")
    print(f"  container omap @ {c['omap_paddr']} ({c['omap_entries']} entries); "
          f"spaceman: {c['spaceman']['free_count']} free blocks; keybag {c['keylocker']}")
    print("\nVolumes:")
    for v in rep["volumes"]:
        print(f"  [{v['index']}] {v['name']!r:16} role={v['role']:<9} "
              f"{'ENCRYPTED' if v['encrypted'] else 'unencrypted'} "
              f"flags={','.join(v['fs_flags']) or '-'} incompat={','.join(v['incompat']) or '-'}")
        print(f"      uuid {v['uuid']}  APSB @ {v['apsb_paddr']} (xid {v['apsb_xid']})  "
              f"files={v['files']} dirs={v['dirs']} snapshots={len(v['snapshots'])} "
              f"fs-tree {v['fstree_nodes']} nodes/{v['fstree_records']} recs  "
              f"extentrefs={v['extentref_records']}")
        print(f"      formatted_by {v['formatted_by']!r}; last modified_by "
              f"{v['modified_by'][0] if v['modified_by'] else None}")
        for s in v["snapshots"]:
            print(f"      snapshot xid {s['xid']} {s['name']!r}")
    for v in rep["volumes"]:
        if v["role"] == "XART":
            print(f"\nxART volume '{v['name']}' tree:")
            for t in v["tree"]:
                size = "" if t["size"] is None else f" {t['size']} B"
                print(f"  {t['type']:4} ino {t['ino']:<6} {t['path']}{size}")
    g = rep["gl"]
    i = g["inode"]
    print(f"\n.gl = {g['volume']}:{g['path']}")
    print(f"  inode {i['ino']}  private_id {i['private_id']}  parent {i['parent']}  "
          f"nlink {i['nlink']}  mode {i['mode']}  uid/gid {i['uid']}/{i['gid']}")
    print(f"  size {i['size']} (0x{i['size']:x}) alloced {i['alloced']}  "
          f"prot class {i['protection_class']}  write_gen {i['write_gen']}")
    print(f"  internal flags: {','.join(i['flags']) or '-'}  -> cloned={g['cloned']}; "
          f"dstream refcnt {g['dstream_refcnt']}; xattrs {[x['name'] for x in g['xattrs']]}")
    for e in g["extents"]:
        print(f"  extent logical 0x{e['logical']:x} len 0x{e['length']:x} -> "
              f"block {e['pblock']} ({e['length'] // 4096} blocks) crypto_id {e['crypto_id']}")
    print(f"  => blocks {g['first_block']}..{g['first_block'] + g['blocks'] - 1}, "
          f"byte offset 0x{g['byte_offset']:x}, contiguous={g['contiguous']}, "
          f"allocated in spaceman={g['allocated_in_spaceman']}")
    for r in g["extentref"]:
        print(f"  extentref: blocks {r['paddr']}+{r['blocks']} kind {r['kind']} "
              f"owner {r['owner']} refcnt {r['refcnt']}")
    if not g["extentref"]:
        print("  extentref: none covering the .gl")
    print(f"  other owners of .gl blocks: {g['other_owners_of_gl_blocks'] or 'none'}")
    print(f"  volume snapshots that could pin old .gl blocks: {g['volume_snapshots']}")
    if "expect_block" in g:
        e = g["expect_block"]
        print(f"  cross-check block {e['block']}: inside={e['inside_extent']} "
              f"on 0x9000 grid={e['on_slot_grid']} slot {e['slot_index']}")
    if "gl_scan" in g:
        s = g["gl_scan"]
        print(f"  gl_scan.py: first record block {s['first_record_block']}, "
              f"{s['valid_records']} records, inside={s['inside_extent']} "
              f"on grid={s['on_slot_grid']}")
    a = rep["adjacency"]
    print(f"\nAdjacency (+/- {a['window']} blocks):")
    for side in ("before", "after"):
        n = a[side]
        print(f"  nearest non-.gl user {side}: {n}")
    for r in a["runs"]:
        print(f"  {r['start']:>7}..{r['end']:<7} alloc={str(r['allocated']):5} "
              f"{'; '.join(r['owners']) or '(no known owner)'}")
    print(f"\nAnomalies: {rep['anomalies'] or 'none'}")
    print(f"({rep['blocks_read']} block reads, all objects Fletcher-64 verified)")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("image")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    ap.add_argument("--name", default=r"\.gl$", help="regex for the gigalocker path")
    ap.add_argument("--expect-block", type=int, default=None,
                    help="block that must be a slot start inside the .gl (e.g. 1236)")
    ap.add_argument("--gl-scan", default=None, help="path to gl_scan.py to cross-check")
    ap.add_argument("--window", type=int, default=32, help="adjacency window in blocks")
    args = ap.parse_args()
    try:
        nx = Container(args.image)
        rep = build_report(nx, args)
    except (ApfsError, struct.error) as e:
        print(f"FATAL: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)
    if args.json:
        json.dump(rep, sys.stdout, indent=1, sort_keys=True)
        print()
    else:
        print_text(rep)
    sys.exit(1 if rep["anomalies"] else 0)


if __name__ == "__main__":
    main()
