#!/usr/bin/env python3
"""
Safety tests for the xART guard model. No SEP, no disk. Run: python3 -I test_guard.py

Covers: the aurora KUnit assertions, the macOS-record protection that matters
for THIS machine, the cold-boot keybag-create window, and crash-during-write.
"""
import sys
from guard_model import (Key, root, session, level, decide,
                          ALLOW, ADOPT, REFUSE, Store, Guard)

T8103 = 0          # aurora profile default for M1/J313 (guard off)
ok = 0; bad = 0
def check(name, cond):
    global ok, bad
    if cond: ok += 1; print(f"  PASS  {name}")
    else:    bad += 1; print(f"  FAIL  {name}")

print("== 1. level() mapping ==")
check("guard off by default on M1 (param -1, platform 0)", level(-1, T8103) is None)
check("param 1 forces level 1 on M1",                      level(1, T8103) == 1)
check("param 2 forces level 2 (strict, protects roots)",   level(2, T8103) == 2)
check("param above 2 is clamped to 2",                     level(5, T8103) == 2)

print("== 2. decide(): mirror of aurora KUnit ==")
check("another OS's session record is refused",   decide(1, session(1), True,  False) == REFUSE)
check("another OS's kind-3 record is refused",    decide(2, Key(3,b'\x01'*16), True, False) == REFUSE)
check("Linux's own record stays writable",        decide(1, session(2), True,  True)  == ALLOW)
check("Linux's own new record stays writable",    decide(1, session(2), False, True)  == ALLOW)
check("a brand-new record is adopted",            decide(1, session(3), False, False) == ADOPT)
check("roots allowed at level 1",                 decide(1, root(1),    True,  False) == ALLOW)
check("roots allowed at level 1 (kind2)",         decide(1, root(2),    True,  False) == ALLOW)
check("roots REFUSED at level 2",                 decide(2, root(1),    True,  False) == REFUSE)
check("roots REFUSED at level 2 (new)",           decide(2, root(2),    False, False) == REFUSE)

print("== 3. THIS machine: a foreign macOS record is never silently rewritten ==")
# Load the 8 real kind-4 UUIDs the oracle saw macOS own (abbreviated as distinct bytes).
macos = [session(b) for b in (0x21,0x13,0xe4,0x0b,0x92,0x31,0x3e,0xba)]
g = Guard(level(1, T8103), macos + [root(1), root(2)])
# Linux, newly installed, tries to rewrite one of macOS's records outside any window:
v = g.request(macos[4], write=True)          # the 92ba.. record macOS rewrote in our oracle run
check("Linux match on a macOS record is REFUSED (fails closed)", v == REFUSE and g.refusals == 1)
check("no macOS record entered Linux's owned list",             len(g.owned) == 0)

print("== 4. cold-boot keybag create: exactly one pre-existing rewrite, backed up ==")
g = Guard(level(1, T8103), macos + [root(1), root(2)])
# The enclave, creating Linux's identity keybag, must rewrite ONE pre-Linux kind-4
# record. That happens inside the window and only if its old value is saved.
victim = macos[0]
v1 = g.request(victim, write=True, store_value=b"OLD-VALUE", in_window=True)
check("the one cold-boot rewrite is allowed in the window", v1 == ALLOW)
check("its previous value was backed up",                   g.backups.get(victim) == b"OLD-VALUE")
# A SECOND pre-existing rewrite in the same boot must be refused.
v2 = g.request(macos[1], write=True, store_value=b"X", in_window=True)
check("a second pre-existing rewrite same boot is REFUSED", v2 == REFUSE)
# Backup missing -> refuse rather than rewrite blind.
g2 = Guard(level(1, T8103), macos)
vb = g2.request(macos[2], write=True, store_value=None, in_window=True)
check("rewrite without a usable backup is REFUSED",         vb == REFUSE)

print("== 5. Linux adopts its own new records, then may rewrite them freely ==")
g = Guard(level(1, T8103), macos)
new = session(0xAA)
check("first write of a new record -> Adopt", g.request(new, write=True) == ADOPT)
check("it is now on the owned list",          new in g.owned)
check("a later match rewrite of it -> Allow", g.request(new, write=True) == ALLOW)

print("== 6. crash during write leaves duplicates; scan keeps the newer; nothing lost ==")
st = Store()
st.load([(session(0x10), 64, 100), (root(1), 1249, 90), (root(2), 850, 95)])
st.write(session(0x10), 80, crash_after_new=True)   # power lost before old-slot delete
live, dups = st.scan()
check("a duplicate is present on disk after the crash", dups == 1)
check("scan resolves to the NEWER revision",            live[session(0x10)].length == 80)
check("no record vanished",                             set(live) == {session(0x10), root(1), root(2)})

print("== 7. strict level 2 also shields the two shared roots ==")
g = Guard(level(2, T8103), macos + [root(1), root(2)])
check("root rewrite REFUSED at level 2", g.request(root(1), write=True) == REFUSE)

print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
