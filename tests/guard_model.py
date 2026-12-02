#!/usr/bin/env python3
"""
Faithful standalone model of the aurora SEP xART guard + record store.

Purpose: exercise, with no Secure Enclave and no disk writes, the exact logic
that decides whether an enclave write to the shared gigalocker is allowed,
adopted or refused — and the write/scan ordering that must survive a crash.

It mirrors, line for line in behaviour:
  - decide()            drivers/soc/apple/xart_guard.rs  (Verdict logic)
  - level()             same (xart_guard param -> effective level)
  - Store.write/scan    drivers/soc/apple/xart_store.rs  (fresh-slot then delete)
  - the keybag/policy window (one pre-existing kind-4 rewrite per boot, backed up)

Nothing here touches /dev, the SEP, or any real partition. Run: python3 -I guard_model.py
"""

from dataclasses import dataclass, field

# ---- record identity (xart_store.rs Key) --------------------------------
@dataclass(frozen=True)
class Key:
    kind: int          # 1,2 = shared roots; 3,4 = session records
    uuid: bytes        # 16 bytes; roots use all-zero

def root(kind): return Key(kind, b"\x00" * 16)
def session(b): return Key(4, bytes([b]) * 16)

# ---- guard decision (xart_guard.rs decide / level) ----------------------
ALLOW, ADOPT, REFUSE = "Allow", "Adopt", "Refuse"

def level(param, platform):
    """xart_guard=param on a platform defaulting to `platform`. None = no guard."""
    lvl = param if param >= 0 else platform
    return None if lvl == 0 else min(lvl, 2)

def decide(lvl, key, existed, owned):
    """Exact port of decide(): roots follow level; sessions by ownership."""
    if key.kind <= 2:
        return REFUSE if lvl >= 2 else ALLOW
    if owned:
        return ALLOW
    return REFUSE if existed else ADOPT

# ---- the store, with crash points (xart_store.rs write/scan) -------------
SLOTS = 170

@dataclass
class Slot:
    key: Key = None
    length: int = 0
    revision: int = 0
    used: bool = False

class Store:
    """
    Models the on-disk slot grid and the write path that writes a fresh slot
    (fsync) BEFORE zeroing the old one (fsync). A crash can be injected between
    the two durable points; scan() must still resolve to the higher revision.
    """
    def __init__(self):
        self.slots = [Slot() for _ in range(SLOTS)]
        self.revision = 0

    def load(self, records):
        """Seed pre-existing records (e.g. the 11 real ones)."""
        for i, (k, length, rev) in enumerate(records):
            self.slots[i] = Slot(k, length, rev, True)
            self.revision = max(self.revision, rev)

    def find(self, key):
        best = None
        for i, s in enumerate(self.slots):
            if s.used and s.key == key:
                if best is None or s.revision >= self.slots[best].revision:
                    best = i
        return best

    def free(self, skip):
        n = 0
        for i, s in enumerate(self.slots):
            if not s.used:
                if n == skip:
                    return i
                n += 1
        return None

    def write(self, key, length, crash_after_new=False):
        """
        Returns the list of durable states a power-cut could leave. With
        crash_after_new=True we stop right after the new slot is durable and
        BEFORE the old slot is deleted -> duplicates on disk.
        """
        old = self.find(key)
        fresh = self.free(0 if old is not None else 1)
        assert fresh is not None, "ENOSPC"
        self.revision += 1
        self.slots[fresh] = Slot(key, length, self.revision, True)
        # <-- new slot is fsync'd here (durable)
        if crash_after_new:
            return  # power lost before old-slot delete: duplicate remains
        if old is not None:
            self.slots[old] = Slot()  # zero + fsync

    def scan(self):
        """Re-derive the live set the way the driver does at probe."""
        live = {}
        dups = 0
        for s in self.slots:
            if not s.used:
                continue
            if s.key in live:
                dups += 1
                if s.revision >= live[s.key].revision:
                    live[s.key] = s
            else:
                live[s.key] = s
        return live, dups


# ---- a boot's guard state (owned list + one-shot window) ----------------
class Guard:
    def __init__(self, lvl, pre_existing_keys):
        self.level = lvl
        self.existed = set(pre_existing_keys)   # records present when opened
        self.owned = set()                      # Linux's list (OWNED_PATH)
        self.window_used = False                # one pre-existing rewrite/boot
        self.backups = {}                       # PREVIOUS_PATH: key -> saved
        self.refusals = 0

    def request(self, key, write, store_value=None, in_window=False):
        """
        One enclave write request. `in_window` marks the single keybag-create
        or policy-change exchange where one pre-existing kind-4 rewrite is
        allowed, but only once per boot and only after its value is saved.
        Returns the Verdict actually applied.
        """
        existed = key in self.existed and key not in self.owned
        owned = key in self.owned
        v = decide(self.level, key, existed, owned)
        if v == REFUSE and write and in_window and key.kind == 4 and not self.window_used:
            # windowed allowance: back up first (fail closed if we cannot)
            if store_value is None:
                self.refusals += 1
                return REFUSE
            self.backups[key] = store_value
            self.window_used = True
            return ALLOW
        if v == ADOPT:
            self.owned.add(key)
            return ADOPT
        if v == REFUSE:
            self.refusals += 1
        return v
