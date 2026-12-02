# Oracle experiment: does macOS itself rewrite the shared records?

A read-only test on the target machine, to see whether rewriting the shared
gigalocker records is normal macOS behaviour or something only Linux would do.

## Method (all read-only, nothing written to disk)
1. Image `iBootSystemContainer` read-only, snapshot the gigalocker (baseline).
2. Boot macOS; unlock with Touch ID; one `sudo`; add a fingerprint; shut down.
3. Re-image read-only; diff against the baseline.

## Result
In that single macOS session the enclave rewrote **both shared roots** and
**two kind-4 session records**; the global revision advanced by 26. Eleven
records before and after — **none vanished, none appeared, no rollback** — and
the APFS container stayed intact (all object checksums verified).

## What it means
Rewriting the shared roots and session records is **normal macOS/SEP behaviour**,
so Linux doing the same class of write is in-protocol, not foreign. This lowers
the core risk. It does **not** prove that the specific record Linux rewrites when
it creates its keybag is one macOS also rewrites — that remains the residual
unknown the guard and the before/after diff are there to contain.

## Caveats
- After this, the baseline image is stale (anti-replay advanced). Images are for
  diffing only; never restore one.
- Revisions and counts here are from one machine and one session; your numbers
  will differ.
