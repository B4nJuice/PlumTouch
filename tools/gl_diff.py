#!/usr/bin/env python3
"""Compare two gigalocker manifests produced by gl_snapshot.py.

Usage:
    python3 -I gl_diff.py BEFORE.json AFTER.json [--json]

Per slot (same index in both manifests):
    untouched     identical slot bytes (or both empty)
    NEW           empty -> valid record
    NEW-MALFORMED empty -> non-empty but invalid
    REWRITTEN     valid -> valid, same (kind, uuid); revision and size deltas shown
    REPLACED      valid -> valid with a DIFFERENT (kind, uuid)
    SLACK-CHANGED header+payload identical, bytes after the payload changed
    DELETED       valid -> empty
    CORRUPTED     valid -> malformed
    MALFORMED-CHANGED / REPAIRED   for slots that were malformed before
Per record identity (kind, uuid), across slots: moved / vanished / appeared,
and revision ROLLBACK (newest revision went down: never expected). This
identity view is authoritative. The SEP repacks the gigalocker on every write,
so a record often moves to a new slot; that makes its old slot read DELETED and
whatever lands in that slot read REPLACED, even though nothing was lost. A
move-explained slot change is NOT a danger -- a real loss shows up here as a
record that VANISHED (present before, gone after) or a ROLLBACK.

Any change to a record that was valid in BEFORE is flagged "!! PRE-EXISTING".
Exit status: 0 = nothing pre-existing changed, 1 = a pre-existing record
changed (expected on M1: enrolling repacks the slots and bumps revisions on the
SKS keybag/catacomb records and the roots -- review it), 2 = danger (a record
VANISHED or was corrupted, a revision ROLLBACK, slot geometry or .gl extents
moved, invalid input).
"""
import argparse
import json
import sys


def ident(s):
    return f"{s['kind']}:{s['uuid']}"


def classify(a, b):
    """Return (class, details, pre_existing, danger) for one slot pair."""
    sa, sb = a["state"], b["state"]
    same = a.get("slot_sha256") == b.get("slot_sha256") and sa == sb
    if same or (sa == sb == "empty"):
        return "untouched", "", False, False
    if sa == "empty":
        if sb == "valid":
            return "NEW", f"kind {b['kind']} uuid {b['uuid']} len {b['len']} rev {b['revision']}", False, False
        return "NEW-MALFORMED", "; ".join(b.get("reasons", [])), False, True
    if sa == "valid":
        if sb == "empty":
            return "DELETED", f"was {ident(a)} rev {a['revision']}", True, True
        if sb == "malformed":
            return "CORRUPTED", f"was {ident(a)}: " + "; ".join(b.get("reasons", [])), True, True
        if a["header_sha256"] == b["header_sha256"] and a["payload_sha256"] == b["payload_sha256"]:
            # Record itself intact; only bytes after the payload changed.
            return "SLACK-CHANGED", f"{ident(a)} rev {a['revision']}: bytes after payload " \
                                    "changed", True, True
        dr = b["revision"] - a["revision"]
        dl = b["len"] - a["len"]
        det = (f"kind {a['kind']} uuid {a['uuid']} rev {a['revision']}->{b['revision']} "
               f"(d{dr:+d}) len {a['len']}->{b['len']} (d{dl:+d})")
        if a["payload_sha256"] == b["payload_sha256"]:
            det += " payload unchanged"
        if ident(a) != ident(b):
            return "REPLACED", f"{ident(a)} -> {ident(b)}; " + det, True, True
        return "REWRITTEN", det, True, dr <= 0
    # previously malformed
    if sb == "valid":
        return "REPAIRED", f"now {ident(b)} rev {b['revision']}", False, False
    return "MALFORMED-CHANGED", sb, False, True


def diff(ma, mb):
    out = dict(slots=[], identities=[], warnings=[], counts={})
    for m in (ma, mb):
        if m.get("format") != "gl-manifest-v1":
            raise ValueError("not a gl-manifest-v1 file")
    if ma["slot_size"] != mb["slot_size"] or ma["slot_count"] != mb["slot_count"]:
        out["warnings"].append(("DANGER", "slot geometry differs"))
    sa, sb = ma["source"], mb["source"]
    if sa.get("extents") != sb.get("extents"):
        out["warnings"].append(("DANGER", f".gl extents changed: {sa.get('extents')} -> "
                                          f"{sb.get('extents')}"))
    if ma["tail"]["sha256"] != mb["tail"]["sha256"]:
        out["warnings"].append(("DANGER", "bytes after the last slot changed"))
    for m, tag in ((ma, "before"), (mb, "after")):
        if m["summary"]["malformed"]:
            out["warnings"].append(("NOTE", f"{tag}: malformed slots "
                                            f"{m['summary']['malformed_slots']}"))
        for k, v in m["summary"]["duplicate_identities"].items():
            out["warnings"].append(("NOTE", f"{tag}: identity {k} in slots {v}"))
        for an in m["source"].get("anomalies") or []:
            out["warnings"].append(("NOTE", f"{tag}: APFS anomaly: {an}"))
    n = min(ma["slot_count"], mb["slot_count"])
    for i in range(n):
        a, b = ma["slots"][i], mb["slots"][i]
        cls, det, pre, danger = classify(a, b)
        out["counts"][cls] = out["counts"].get(cls, 0) + 1
        if cls != "untouched":
            out["slots"].append(dict(index=i, offset=a["offset"], cls=cls, detail=det,
                                     pre_existing=pre, danger=danger))
    # Identity-level view: newest valid copy of each (kind, uuid).
    def newest(m):
        d = {}
        for s in m["slots"]:
            if s["state"] == "valid":
                k = ident(s)
                if k not in d or s["revision"] > d[k]["revision"]:
                    d[k] = s
        return d
    na, nb = newest(ma), newest(mb)
    for k in sorted(set(na) | set(nb)):
        a, b = na.get(k), nb.get(k)
        if a and not b:
            out["identities"].append(dict(id=k, change="VANISHED", danger=True,
                                          detail=f"was slot {a['index']} rev {a['revision']}"))
        elif b and not a:
            out["identities"].append(dict(id=k, change="appeared", danger=False,
                                          detail=f"slot {b['index']} rev {b['revision']}"))
        else:
            notes = []
            if a["index"] != b["index"]:
                notes.append(f"moved slot {a['index']}->{b['index']}")
            if b["revision"] < a["revision"]:
                notes.append(f"ROLLBACK rev {a['revision']}->{b['revision']}")
            elif b["revision"] > a["revision"]:
                notes.append(f"rev +{b['revision'] - a['revision']}")
            if a["payload_sha256"] != b["payload_sha256"]:
                notes.append(f"payload changed, len {a['len']}->{b['len']}")
            if notes:
                out["identities"].append(dict(
                    id=k, change="changed", detail=", ".join(notes),
                    danger=b["revision"] < a["revision"]))
    # The SEP repacks the gigalocker on every write, so a record can move to a
    # new slot. That makes its old slot read DELETED and whatever lands there
    # read REPLACED -- the shadow of a move, not a loss. Clear those slot-level
    # dangers when the displaced record's identity still exists in AFTER; a
    # genuine loss or rollback is still flagged by the identity view above
    # (VANISHED / ROLLBACK), which is what drives the danger status.
    for s in out["slots"]:
        if s["cls"] in ("DELETED", "REPLACED"):
            old = ident(ma["slots"][s["index"]])
            if old in nb:
                s["danger"] = False
                s["moved"] = True
                s["detail"] += f"  (record {old} moved to slot {nb[old]['index']}, not lost)"
    out["max_revision"] = [ma["summary"]["max_revision"], mb["summary"]["max_revision"]]
    pre = any(s["pre_existing"] for s in out["slots"])
    danger = (any(s["danger"] for s in out["slots"]) or
              any(i["danger"] for i in out["identities"]) or
              any(w[0] == "DANGER" for w in out["warnings"]))
    out["status"] = 2 if danger else (1 if pre else 0)
    return out


def main():
    ap = argparse.ArgumentParser(description="diff two gigalocker manifests")
    ap.add_argument("before")
    ap.add_argument("after")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    try:
        with open(args.before) as f:
            ma = json.load(f)
        with open(args.after) as f:
            mb = json.load(f)
        d = diff(ma, mb)
    except (ValueError, KeyError, OSError) as e:
        print(f"FATAL: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)
    if args.json:
        print(json.dumps(d, indent=1, sort_keys=True))
        sys.exit(d["status"])
    print(f"slot summary: " + ", ".join(f"{k}={v}" for k, v in sorted(d["counts"].items())))
    print(f"max revision: {d['max_revision'][0]} -> {d['max_revision'][1]}")
    for lvl, w in d["warnings"]:
        print(f"[{lvl}] {w}")
    for s in d["slots"]:
        mark = "!! PRE-EXISTING " if s["pre_existing"] else ""
        mark += "!! DANGER " if s["danger"] else ""
        print(f"  slot {s['index']:3} @0x{s['offset']:06x} {s['cls']:14} {mark}{s['detail']}")
    for i in d["identities"]:
        print(f"  record {i['id']}: {i['change']} {i['detail']}"
              f"{'  !! DANGER' if i['danger'] else ''}")
    print(["OK: no pre-existing record changed",
           "REVIEW: pre-existing record(s) changed",
           "DANGER: see flagged lines"][d["status"]])
    sys.exit(d["status"])


if __name__ == "__main__":
    main()
