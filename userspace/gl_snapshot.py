#!/usr/bin/env python3
"""Dump a canonical JSON manifest of the xART gigalocker (.gl). Read-only.

Usage:
    python3 -I gl_snapshot.py IMAGE [-o OUT.json]          # iSC image, APFS-located
    python3 -I gl_snapshot.py --raw GLFILE [-o OUT.json]   # raw dump of the .gl file
    python3 -I gl_snapshot.py --offset BYTES --length BYTES IMAGE   # manual extent

In IMAGE mode the .gl is located with apfs_gl_locate.py (same directory),
which verifies every APFS object checksum; the file is read through its
extents and truncated to the inode size.

Record format (as used by gl_scan.py / the aurora driver): 0x9000-byte slots,
each starting with a 0x22-byte header
    +0x00 u8  b0        +0x01 u8 kind (1..4)   +0x02 16B uuid
    +0x12 u32 len       +0x16 u32 crc32(payload)  +0x1a u64 revision
followed by `len` payload bytes.  Validity = kind 1..4, 1 <= len <= 0x8000,
uuid all-zero for kinds 1/2, CRC32 matches.  A slot is "empty" if all
zero, "valid" if it passes, otherwise "malformed" (with reasons).

The manifest is canonical (sorted keys, no timestamps) so two dumps of the
same bytes are byte-identical and can be compared with gl_diff.py.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import struct
import sys
import zlib

SLOT = 0x9000
HDR = 0x22
MAXLEN = 0x8000
FORMAT = "gl-manifest-v1"


def load_locator():
    """Import apfs_gl_locate.py from this script's own directory.

    python3 -I does not put the script directory on sys.path, so load it by
    absolute path (deliberately: no search path, no surprise modules).
    """
    sys.dont_write_bytecode = True  # keep the tools directory free of __pycache__
    here = os.path.dirname(os.path.realpath(__file__))
    spec = importlib.util.spec_from_file_location(
        "apfs_gl_locate", os.path.join(here, "apfs_gl_locate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(b):
    return hashlib.sha256(b).hexdigest()


def parse_slot(index, blob):
    """Classify one 0x9000-byte slot."""
    s = dict(index=index, offset=index * SLOT)
    if blob == bytes(len(blob)):
        s["state"] = "empty"
        return s
    b0, kind = blob[0], blob[1]
    uuid = blob[2:0x12]
    length, crc, rev = struct.unpack_from("<IIQ", blob, 0x12)
    s.update(b0=b0, kind=kind, uuid=uuid.hex(), len=length, crc=f"{crc:08x}",
             revision=rev, header_sha256=sha(blob[:HDR]))
    reasons = []
    if not 1 <= kind <= 4:
        reasons.append(f"kind {kind} not in 1..4")
    if not 1 <= length <= MAXLEN:
        reasons.append(f"len {length} out of range")
    if kind in (1, 2) and uuid != bytes(16):
        reasons.append("non-zero uuid on root record")
    payload = blob[HDR:HDR + min(length, SLOT - HDR)]
    calc = zlib.crc32(payload)
    s["crc_ok"] = calc == crc
    if calc != crc:
        reasons.append(f"crc32 mismatch (computed {calc:08x})")
    if b0 != 0:
        reasons.append(f"b0 = {b0} (always 0 so far)")  # informational only
    s["payload_sha256"] = sha(payload)
    slack = blob[HDR + len(payload):]
    s["slack_nonzero"] = slack != bytes(len(slack))
    if s["slack_nonzero"]:
        s["slack_sha256"] = sha(slack)
    s["slot_sha256"] = sha(blob)
    hard = [r for r in reasons if not r.startswith("b0")]
    s["state"] = "malformed" if hard else "valid"
    if reasons:
        s["reasons"] = reasons
    return s


def manifest(data, source):
    nslots = len(data) // SLOT
    slots = [parse_slot(i, data[i * SLOT:(i + 1) * SLOT]) for i in range(nslots)]
    tail = data[nslots * SLOT:]
    valid = [s for s in slots if s["state"] == "valid"]
    # Duplicates: same record identity (kind, uuid) or same payload in >1 slot.
    by_id, by_payload = {}, {}
    for s in valid:
        by_id.setdefault(f"{s['kind']}:{s['uuid']}", []).append(s["index"])
        by_payload.setdefault(s["payload_sha256"], []).append(s["index"])
    dup_id = {k: v for k, v in by_id.items() if len(v) > 1}
    dup_payload = {k: v for k, v in by_payload.items() if len(v) > 1}
    kinds = {}
    for s in valid:
        kinds[str(s["kind"])] = kinds.get(str(s["kind"]), 0) + 1
    return dict(
        format=FORMAT, source=source, size=len(data), sha256=sha(data),
        slot_size=SLOT, slot_count=nslots,
        tail=dict(offset=nslots * SLOT, len=len(tail), nonzero=tail != bytes(len(tail)),
                  sha256=sha(tail)),
        slots=slots,
        summary=dict(
            valid=len(valid),
            empty=sum(1 for s in slots if s["state"] == "empty"),
            malformed=sum(1 for s in slots if s["state"] == "malformed"),
            malformed_slots=[s["index"] for s in slots if s["state"] == "malformed"],
            kinds=kinds,
            max_revision=max((s["revision"] for s in valid), default=None),
            duplicate_identities=dup_id, duplicate_payloads=dup_payload,
            highest_used_slot=max((s["index"] for s in slots if s["state"] != "empty"),
                                  default=None)))


def main():
    ap = argparse.ArgumentParser(description="gigalocker manifest (read-only)")
    ap.add_argument("image", nargs="?", help="iBootSystemContainer image")
    ap.add_argument("--raw", help="raw .gl file instead of a container image")
    ap.add_argument("--offset", type=lambda x: int(x, 0), help="manual byte offset in IMAGE")
    ap.add_argument("--length", type=lambda x: int(x, 0), default=0x600000)
    ap.add_argument("-o", "--output", help="write manifest here (default stdout)")
    args = ap.parse_args()

    if args.raw:
        with open(args.raw, "rb") as f:
            data = f.read()
        source = dict(mode="raw", file=os.path.basename(args.raw))
    elif args.image and args.offset is not None:
        with open(args.image, "rb") as f:
            f.seek(args.offset)
            data = f.read(args.length)
        if len(data) != args.length:
            sys.exit("FATAL: short read")
        source = dict(mode="offset", file=os.path.basename(args.image),
                      offset=args.offset, length=args.length)
    elif args.image:
        loc = load_locator()
        try:
            nx = loc.Container(args.image)
            vol, path, inode, exts = loc.locate_gl(nx)
            data = loc.read_file(nx, exts, inode["size"])
        except (loc.ApfsError, struct.error) as e:
            print(f"FATAL: {type(e).__name__}: {e}", file=sys.stderr)
            sys.exit(2)
        source = dict(mode="apfs", file=os.path.basename(args.image),
                      container_xid=nx.xid, volume=vol.name, path=path,
                      inode=inode["ino"], private_id=inode["private_id"],
                      write_gen=inode["write_gen"], size=inode["size"],
                      extents=[[e["logical"], e["pblock"], e["length"]] for e in exts],
                      anomalies=nx.anomalies)
    else:
        ap.error("give IMAGE or --raw")

    text = json.dumps(manifest(data, source), indent=1, sort_keys=True) + "\n"
    if args.output:
        with open(args.output, "x") as f:  # refuse to overwrite anything
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
