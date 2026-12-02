# PlumTouch — Touch ID on Linux for the Apple M1 MacBook Air (J313)

> ⚠️ **Status: prepared, not yet compiled or run by the author.** The kernel
> patches are verified to *apply* and the safety logic is verified by tests,
> but no package here has been built or loaded on hardware. The CI compiles the
> kernel; treat the first green `build-packages` run — and your own testing — as
> the real validation. Read [`docs/DECISION-AND-RUNBOOK.md`](docs/DECISION-AND-RUNBOOK.md)
> before installing anything.

---

### En bref (français)

Ce dépôt prépare le Touch ID intégré sous Linux (login, sudo, hyprlock) sur le
MacBook Air M1 (J313), **sans modifier ta machine** : il ne fait que rassembler
les patches noyau, les paquets et une couche de sécurité qui surveille le
stockage partagé avec macOS.

- Le capteur passe par le Secure Enclave (SEP). Linux n'obtient qu'un oui/non.
- Sur M1, utiliser Touch ID **réécrit des enregistrements partagés avec macOS**.
  Un garde-fou (`xart_guard=1` par défaut) les protège : il refuse toute
  réécriture d'un enregistrement antérieur à Linux, sauf **une** réécriture de
  mise en place, sauvegardée. Un refus **échoue en sécurité** : macOS n'est
  jamais modifié, mais Touch ID peut se bloquer jusqu'au redémarrage.
- `plumtouch-setup` photographie le coffre **avant/après** (lecture seule) et
  s'arrête si autre chose que prévu a bougé.
- **On ne peut pas garantir à la fois « zéro réécriture » et « Touch ID qui
  marche » sur ce M1.** Détails et décision : `docs/DECISION-AND-RUNBOOK.md`.

---

## What this is

A reproducible way to build and try the built-in Touch ID sensor under Linux on
the 2020 M1 MacBook Air (J313 / T8103, sepOS 13.5), as a **separate** kernel
package that coexists with your stock `linux-asahi`, plus a userspace layer that
makes every change to macOS-shared storage **explicit and verifiable**.

It does **not** replace your kernel, auto-load anything, enrol anything, or
touch the Secure Enclave on its own. Each of those is a deliberate, separate
step you take.

## Hardware & scope

- **Target:** MacBook Air M1, model J313 / SoC T8103, Asahi stub sepOS 13.5.
- **Base kernel:** AsahiLinux `asahi-7.2.15-2` (commit `6ba0637`).
- Other M1 machines (J316, …) cold-boot the SEP the same way but are untested
  here. M2+ (warm-attach SEP) is out of scope.

## How it works (short version)

The fingerprint sensor ("Mesa", on SPI2) is paired to the Secure Enclave with a
factory key; Linux only ever receives a yes/no from the SEP. The SEP has no
storage of its own: it keeps anti-replay state in a **gigalocker** file inside
the `iBootSystemContainer` APFS partition — storage **shared with macOS,
recoveryOS and FileVault**. Fresh-ness is anchored in the M1's Secure Storage
Component, so **restoring an old image cannot roll state back** (never try).

On a cold-boot SEP (every M1), creating Linux's keybag and matching a finger
make the enclave **rewrite records that predate Linux**. The `xart_guard`
protects macOS's records; see the trade-off below. For the full mechanism read
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## The one real decision: the guard level

| `xart_guard` | macOS records | Linux Touch ID |
| --- | --- | --- |
| **0** | not protected by the guard | most reliable day to day |
| **1** (default) | protected; one backed-up setup rewrite allowed | setup works; a match may fail closed |
| **2** | roots also protected | will likely block after setup |

A refused write **fails closed**: macOS is never modified, but Touch ID may stop
until reboot. On this exact machine the closest real case (aurora #2765) blocked
at level 1. You start protected and can drop to 0 in one command. Full detail:
[`docs/DECISION-AND-RUNBOOK.md`](docs/DECISION-AND-RUNBOOK.md).

## Layout

```
kernel/      PKGBUILD for linux-asahi-sep + the 5 patches + config fragment + modprobe.d
userspace/   PKGBUILD for `plumtouch`: the monitored setup, PAM glue, and read-only tools
tools/       independent read-only APFS/gigalocker inspectors (gl_snapshot, gl_diff, apfs_gl_locate)
tests/       standalone safety model of the guard (26 tests, no SEP, no disk)
patches/     provenance of the kernel patches
docs/        decision & runbook, architecture, oracle findings, risks, building
.github/     CI: run the tests, verify the patches apply, build the packages
```

## Quick start

1. Read `docs/DECISION-AND-RUNBOOK.md`. Decide your guard level and whether you
   accept the trade-off.
2. Build the packages (locally or via the `build-packages` CI). See
   `docs/BUILDING.md`. You also need the aurora userspace stack
   (libfprint with the `aurora` driver, fprintd, `aurora-sep`) from
   [`aurora-silicon/alarm-aurora`](https://github.com/aurora-silicon/alarm-aurora).
3. Install `linux-asahi-sep` alongside your current kernel; keep the old entry.
4. Boot it. Nothing has touched the SEP yet.
5. Run `sudo plumtouch-setup` — it images the gigalocker, asks for consent,
   enrols, re-images, and shows exactly what changed.
6. If the diff is clean, `sudo plumtouch-pam --enable` (password kept as
   fallback). Boot macOS once and confirm its Touch ID, keychain and FileVault.

## Safety model

- Kernel SEP code is paid4j's tested patch set, **unmodified**. The extra
  "hardened level 1" safety lives in userspace, where it can be read and tested.
- `plumtouch-setup` never writes to the partition; it diffs read-only images.
- The guard logic is modelled and tested in `tests/` (run by CI): a foreign
  macOS record fails closed, exactly one backed-up setup rewrite is allowed, a
  crash mid-write loses nothing.
- Hard rule: **never restore a gigalocker image** over the partition.

## Credits & license

- SEP driver and xART guard: **aurora-silicon** (`aurora-silicon/linux`,
  `aurora-sep-userspace`).
- J313 port, SPI2/Mesa DTS, T8103 guard patch: **paid4j**
  (`paid4j/touchid-asahi-m1`).
- Base kernel: **Asahi Linux**.
- This repository (packaging, monitoring tools, safety model, docs): GPL-2.0-only,
  matching the kernel and driver it builds on. See `patches/README.md` for
  per-patch provenance.

**No warranty.** This touches storage shared with macOS. You accept the risk.
