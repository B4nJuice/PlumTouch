#!/usr/bin/env python3
"""Read-only scanner for the xART gigalocker inside an iBootSystemContainer image.

Finds every 4 KiB-aligned block that looks like a gigalocker record header
(kind 1..4, sane length, payload CRC32 matches), then groups them into the
0x9000-byte slot grid of the .gl extent. Never writes anything.
"""
import struct
import sys
import zlib

BLOCK = 0x1000
SLOT = 0x9000
HDR = 0x22
MAXV = 0x8000

path = sys.argv[1]
data = open(path, "rb").read()

hits = []
for off in range(0, len(data) - SLOT + 1, BLOCK):
    kind = data[off + 1]
    if not 1 <= kind <= 4:
        continue
    uuid = data[off + 2:off + 0x12]
    length, crc = struct.unpack_from("<II", data, off + 0x12)
    rev, = struct.unpack_from("<Q", data, off + 0x1a)
    if not 1 <= length <= MAXV:
        continue
    if kind <= 2 and uuid != bytes(16):
        continue
    if zlib.crc32(data[off + HDR:off + HDR + length]) != crc:
        continue
    hits.append((off, data[off], kind, uuid, length, crc, rev))

if not hits:
    print("no records found")
    sys.exit(1)

# The .gl base is the offset all records share modulo the slot size.
bases = {}
for h in hits:
    bases.setdefault(h[0] % SLOT, []).append(h)
base_mod, recs = max(bases.items(), key=lambda kv: len(kv[1]))
first = min(r[0] for r in recs)
print(f"records: {len(hits)} valid, {len(recs)} on one 0x9000 grid")
print(f"first record at byte 0x{first:x} (APFS block {first // BLOCK})")
print(f"{'offset':>10} {'b0':>3} kind {'uuid':32} {'len':>6} {'rev':>6}")
for off, b0, kind, uuid, length, crc, rev in sorted(recs, key=lambda r: r[6]):
    print(f"0x{off:08x} {b0:3d}   {kind}  {uuid.hex()} {length:6d} {rev:6d}")
others = [h for h in hits if h not in recs]
if others:
    print(f"{len(others)} record-like blocks off the grid (ignored)")
