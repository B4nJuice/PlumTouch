# Touch ID on the M1 Air (J313) under Linux — decision & runbook

Read this before anything is installed. Nothing in it has been installed or run
against the Secure Enclave. The only things done so far are read-only.

## Where we are

- The gigalocker (shared SEP storage) was imaged read-only before and after a
  normal macOS session. macOS itself rewrote both shared roots and two kind-4
  session records in one session (unlock + sudo + add fingerprint), advancing
  the revision 27187 -> 27213, with no record lost and the APFS intact. So
  Linux writing the same class of record is in-protocol, not foreign.
- Linux boots under its own volume-group identity (a distinct stub identity), distinct
  from macOS's own identity. The "identity collision" risk is low here.
- The guard logic that protects macOS's records was modelled standalone and
  passes 26/26 tests, including: a foreign macOS record fails closed, the
  cold-boot keybag-create gets exactly one backed-up rewrite, a crash mid-write
  loses nothing, level 2 also shields the roots.

## The one real trade-off (yours to make): the guard level

On a cold-boot SEP (every M1), using Touch ID makes the enclave rewrite
pre-existing session records. The guard can protect macOS, but then a Linux
fingerprint match can be refused and **fail closed** (Touch ID stops until the
next boot). This is the behaviour seen in the closest real case (aurora #2765,
same J313 + sepOS 13.5).

| xart_guard | macOS records | Linux Touch ID | Use when |
| --- | --- | --- | --- |
| 0 (aurora default on M1) | not protected by the guard | most likely works day to day | macOS matters less to you; you accept the risk |
| 1 (hardened default here) | protected; roots still writable | setup works; a later match may fail closed | you want macOS shielded and will re-run setup if it blocks |
| 2 (strict) | roots also protected | most likely blocks after setup | maximum protection, Touch ID likely unusable |

My recommendation: start at **1**, with the monitoring below, and fall back to
**0** only if you decide macOS protection matters less than daily use.

## Package plan (separate, reversible)

- `linux-asahi-sep`: the current aurora SEP driver ported onto the AsahiLinux
  7.2.15 kernel (the one paid4j targets, closest to your ALARM 7.2.12). SEP is
  built as a **module, not auto-loaded**: installing the package changes nothing
  until you `modprobe apple_sep` yourself. Your current `linux-asahi` stays
  installed as the fallback boot entry.
- userspace (only if/when you proceed): `libfprint-aurora`, `fprintd` config,
  the PAM glue (keeps `pam_unix` password as fallback everywhere), and
  `aurora-xart` (status + `reset-touchid`).

## Runbook (NOT executed yet — each step is a separate decision)

Phase 2 — build only (no SEP writes):
1. `sudo pacman -S --needed base-devel rust rust-src clang llvm lld bindgen dtc pahole bc` (toolchain, ~2 GB).
2. Check out AsahiLinux/linux at `asahi-7.2.15-2`, apply the hardened patch series.
3. Build `linux-asahi-sep` + userspace packages. Install the kernel package
   (adds a boot entry; does not replace the default). Reboot into it — still no
   SEP activity, because the module is not loaded.

Phase 3 — the only steps that write to the SEP (do them deliberately, on AC power):
4. Snapshot first: `sudo dd if=/dev/nvme0n1p1 of=~/sep-research/isc-preSEP.img bs=4M` then
   `python3 tools/gl_snapshot.py isc-preSEP.img -o pre.json`.
5. `sudo modprobe apple_sep xart_guard=1` and check `aurora-sep status` /
   `dmesg` — this attaches the SEP and may do the one windowed rewrite.
6. Re-image + `gl_diff pre.json <new>`: confirm only the expected windowed
   rewrite (backed up) and new/own records changed; stop if anything else did.
7. Enroll a finger (`fprintd-enroll`). Re-image + diff again.
8. Only then wire PAM for sudo/greetd/hyprlock, password kept as fallback.
9. Boot macOS once and verify its Touch ID, keychain and FileVault still work
   before relying on Linux Touch ID.

## Hard rules

- Never restore an old gigalocker image over the partition (anti-replay will
  reject it and can desync state). Images are for diffing only.
- If a match starts failing closed: `aurora-xart status`, and recover with
  `aurora-xart reset-touchid` (new keybag), or set `xart_guard=0` knowingly.
- Keep `linux-asahi` as the fallback kernel until Touch ID is proven stable.
