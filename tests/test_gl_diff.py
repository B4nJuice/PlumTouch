#!/usr/bin/env python3
"""
Tests for gl_diff.diff(): the status it returns for a pair of gigalocker
manifests. No SEP, no disk. Run: python3 -I test_gl_diff.py

The point under test: on M1 the SEP repacks the gigalocker on every write, so
records move between slots and bump revisions. That must read as REVIEW (status
1), not STOP (status 2). A real loss (a record that VANISHED), a ROLLBACK, slot
corruption, or a moved .gl extent must still read as DANGER (status 2).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from gl_diff import diff  # noqa: E402

SLOT = 0x9000
ok = 0
bad = 0


def check(name, cond):
    global ok, bad
    if cond:
        ok += 1
        print(f"  PASS  {name}")
    else:
        bad += 1
        print(f"  FAIL  {name}")


def vslot(index, kind, uuid, rev, payload="p", length=100):
    """A valid slot. The sha fields encode just enough to make equality and
    SLACK detection behave like the real parser (header carries kind/uuid/rev,
    payload sha carries the payload, slot sha carries the whole lot)."""
    return dict(
        index=index, offset=index * SLOT, state="valid",
        kind=kind, uuid=uuid, len=length, revision=rev,
        header_sha256=f"H:{kind}:{uuid}:{rev}:{length}",
        payload_sha256=f"P:{payload}",
        slot_sha256=f"S:{index}:{kind}:{uuid}:{rev}:{payload}:{length}")


def eslot(index):
    return dict(index=index, offset=index * SLOT, state="empty",
                slot_sha256=f"S:{index}:empty")


def mslot(index, reasons=("crc32 mismatch",)):
    return dict(index=index, offset=index * SLOT, state="malformed",
                slot_sha256=f"S:{index}:malformed", reasons=list(reasons))


def manifest(slots, extents="E0", tail="T0"):
    valid = [s for s in slots if s["state"] == "valid"]
    by_id = {}
    for s in valid:
        by_id.setdefault(f"{s['kind']}:{s['uuid']}", []).append(s["index"])
    return dict(
        format="gl-manifest-v1",
        slot_size=SLOT, slot_count=len(slots), slots=slots,
        source=dict(mode="offset", extents=extents, anomalies=[]),
        tail=dict(sha256=f"TAIL:{tail}"),
        summary=dict(
            malformed=sum(1 for s in slots if s["state"] == "malformed"),
            malformed_slots=[s["index"] for s in slots if s["state"] == "malformed"],
            duplicate_identities={k: v for k, v in by_id.items() if len(v) > 1},
            max_revision=max((s["revision"] for s in valid), default=None)))


def status(before, after):
    return diff(manifest(before), manifest(after))["status"]


# A, B are two pre-existing records (e.g. Linux's keybag + a catacomb).
A = ("4", "aaaa")
B = ("4", "bbbb")

print("== repack: records move slots + bump revision (normal M1 enrolment) ==")
# A: slot0->slot1, B: slot1->slot0, both rev+1, payloads change. Nothing lost.
before = [vslot(0, *A, rev=10, payload="a0"), vslot(1, *B, rev=10, payload="b0")]
after = [vslot(0, *B, rev=11, payload="b1"), vslot(1, *A, rev=11, payload="a1")]
check("a pure slot reshuffle is REVIEW (1), not STOP (2)", status(before, after) == 1)

print("== repack with an extra new record created by Linux ==")
before = [vslot(0, *A, rev=10, payload="a0"), eslot(1), eslot(2)]
after = [vslot(1, *A, rev=11, payload="a1"), vslot(2, *B, rev=1, payload="b0"), eslot(0)]
check("moved record + a brand-new record is REVIEW (1)", status(before, after) == 1)

print("== in-place rewrite: same slot, same identity, rev up ==")
before = [vslot(0, *A, rev=10, payload="a0")]
after = [vslot(0, *A, rev=11, payload="a1")]
check("in-place rev bump is REVIEW (1)", status(before, after) == 1)

print("== no change ==")
same = [vslot(0, *A, rev=10, payload="a0"), eslot(1)]
check("identical manifests are OK (0)", status(same, [dict(s) for s in same]) == 0)

print("== DANGER: a pre-existing record VANISHES ==")
before = [vslot(0, *A, rev=10, payload="a0"), vslot(1, *B, rev=10, payload="b0")]
after = [vslot(0, *A, rev=10, payload="a0"), eslot(1)]   # B is gone, nowhere
check("a vanished record is DANGER (2)", status(before, after) == 2)

print("== DANGER: revision ROLLBACK (anti-replay went backwards) ==")
before = [vslot(0, *A, rev=10, payload="a0")]
after = [vslot(0, *A, rev=5, payload="a0old")]
check("a rolled-back record is DANGER (2)", status(before, after) == 2)

print("== DANGER: a pre-existing record is corrupted ==")
before = [vslot(0, *A, rev=10, payload="a0")]
after = [mslot(0)]
check("valid -> malformed is DANGER (2)", status(before, after) == 2)

print("== DANGER: the .gl extents moved (never expected) ==")
before = [vslot(0, *A, rev=10, payload="a0")]
after = [vslot(0, *A, rev=11, payload="a1")]
d = diff(manifest(before, extents="E0"), manifest(after, extents="E9"))
check("a moved .gl extent is DANGER (2)", d["status"] == 2)

print("== DANGER: slot geometry differs ==")
d = diff(manifest([vslot(0, *A, rev=10)]),
         manifest([vslot(0, *A, rev=10), eslot(1)]))
check("a changed slot_count is DANGER (2)", d["status"] == 2)

print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
