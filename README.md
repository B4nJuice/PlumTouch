# PlumTouch — Touch ID for Asahi Linux on the M1 MacBook Air

Use the built-in Touch ID fingerprint sensor on Asahi Linux (Arch Linux ARM) for sudo, login, polkit and the lock screen.

**Use the built-in Touch ID fingerprint sensor of the 2020 M1 MacBook Air (J313)
under Asahi Linux / Arch Linux ARM** — for `sudo`, login, polkit and (with
[WayTouch](https://github.com/B4nJuice/WayTouch)) the Wayland lock screen —
while keeping macOS's own Touch ID and keychain intact.

[![tests](https://github.com/B4nJuice/PlumTouch/actions/workflows/test.yml/badge.svg)](https://github.com/B4nJuice/PlumTouch/actions/workflows/test.yml)
[![license: GPL-2.0](https://img.shields.io/badge/license-GPL--2.0-blue.svg)](LICENSE)
![platform: MacBook Air M1 (J313)](https://img.shields.io/badge/hardware-MacBook%20Air%20M1%20(J313)-lightgrey)

## Status: working on real hardware ✅

Installed and used daily on a MacBook Air M1 (J313, sepOS 13.5, Arch Linux ARM,
GRUB, Hyprland):

| Checked on the machine | Result |
| --- | --- |
| `linux-asahi-sep` boots next to the stock kernel, `apple_sep` loads | ✅ |
| Monitored enrolment (`plumtouch-setup`): read-only before/after diff of the macOS-shared storage | ✅ |
| `sudo`, login and polkit with a finger; Ctrl-C or 10 s → password | ✅ |
| hyprlock unlocks with a finger (WayTouch), password still works | ✅ |
| **Back in macOS: Touch ID, keychain and FileVault still work** | ✅ |
| Daily matching with the guard on (`xart_guard=1`) | ✅ no fail-closed blocking seen |

Continuously checked by CI on every change: the guard safety model (26 tests),
the gigalocker diff logic (9 tests), the kernel patches applying on their pinned
base, shell/Python lint, and an installer dry-run of every path. The kernel, the
`plumtouch` package and the six aurora driver-stack packages are compiled by CI
on an arm64 runner for each release.

New in 0.2.0 and so far verified only in CI and in dry-run on the machine (the
same steps were done by hand there): the one-command installer, and
`plumtouch-enroll --remove`.

## Install

On the MacBook Air, from your normal Asahi kernel:

**1. Download the installer:**

```sh
curl -fLO https://github.com/B4nJuice/PlumTouch/releases/latest/download/plumtouch-install.sh
```

**2. Then pick ONE of the two:**

- **Full install (recommended)** — PlumTouch + WayTouch (lock screen + Touch ID window):

  ```sh
  bash plumtouch-install.sh
  ```

- **Minimal install** — PlumTouch only, without WayTouch:

  ```sh
  bash plumtouch-install.sh --minimal
  ```

It works in **two phases with one reboot**, and you just run it again after the
reboot:

1. **Phase A — on your current kernel.** Installs the `linux-asahi-sep` kernel
   **next to** `linux-asahi` and adds a GRUB entry. Your usual kernel stays the
   default; nothing touches the Secure Enclave. Reboot and pick
   `linux-asahi-sep` in the GRUB menu.
2. **Phase B — on the Touch ID kernel.** Installs the driver stack
   (`libfprint-aurora`, `fprintd-aurora`, `aurora-sep`, …) and `plumtouch`,
   runs the **monitored enrolment** (you type `I CONSENT`, then touch the
   sensor), enables Touch ID for `sudo`/login with the password as fallback,
   and — unless `--minimal` — installs **WayTouch**.

| | `bash plumtouch-install.sh` (default) | `--minimal` |
| --- | --- | --- |
| Kernel + SEP driver + fprintd stack | ✅ | ✅ |
| Monitored enrol, `plumtouch-enroll` for more fingers | ✅ | ✅ |
| Touch ID for `sudo`, login, polkit (password kept) | ✅ | ✅ |
| Lock screen (hyprlock, swaylock, gtklock, waylock) | ✅ via WayTouch | hyprlock only, via `plumtouch-pam` |
| **"Touch ID" window** to list, test, add and remove fingers | ✅ | — (CLI only) |
| polkit agent for Hyprland if missing, quick password fallback on the locker | ✅ | — |

Options: `--from DIR` (offline, packages already downloaded), `--version vX.Y.Z`,
`--no-enroll`, `--yes`, `--dry-run` (show the plan, change nothing). Manual
step-by-step install, other bootloaders and **rollback**:
[`docs/INSTALL.md`](docs/INSTALL.md).

## Everyday use

```sh
sudo -k; sudo true                          # touch the sensor (Ctrl-C = password)
sudo plumtouch-enroll left-index-finger     # add a finger (monitored)
sudo plumtouch-enroll --remove left-index-finger
fprintd-list "$USER"                        # what is enrolled
sudo plumtouch-pam --enable | --disable     # Touch ID for sudo/login on or off
```

With WayTouch, all of this is also in the **Touch ID** window (`waytouch manage`).

## How it works

The sensor ("Mesa", on SPI2) is paired to the **Secure Enclave (SEP)** with a
factory key: Linux never sees a fingerprint, only a yes/no from the SEP.
Fingerprint templates stay inside the enclave.

The SEP has no storage of its own: it keeps its anti-replay state in a
**gigalocker** file in the `iBootSystemContainer` APFS partition — storage
**shared with macOS, recoveryOS and FileVault**. Freshness is anchored in the
M1's Secure Storage Component, so **an old image can never be restored** (do
not try). On a cold-boot SEP (every M1), creating Linux's keybag and matching a
finger make the enclave rewrite records there.

PlumTouch makes those writes safe and visible:

- **`xart_guard=1`** (kernel, default): the driver refuses to rewrite or delete
  any record that predates Linux, except the single backed-up rewrite needed to
  create Linux's keybag. A refused write fails closed — macOS is never touched.
- **Monitored enrolment** (`plumtouch-setup`, `plumtouch-enroll`): image the
  gigalocker **read-only** before and after, then diff it **record by record**
  and print `OK`, `REVIEW` or `STOP`. Nothing here writes to the partition.
- **Measured, not guessed:** booting macOS and using its Touch ID showed that
  macOS itself rewrites the same classes of record
  ([`docs/ORACLE-FINDINGS.md`](docs/ORACLE-FINDINGS.md)), and Linux boots under a
  different volume-group identity than macOS on this machine.

Full mechanism: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · guard levels and
the trade-off: [`docs/DECISION-AND-RUNBOOK.md`](docs/DECISION-AND-RUNBOOK.md) ·
risks: [`docs/RISKS.md`](docs/RISKS.md).

| `xart_guard` | macOS records | Linux Touch ID |
| --- | --- | --- |
| 0 | not protected by the guard | most reliable day to day |
| **1** (default) | protected; one backed-up setup rewrite allowed | works (verified daily on J313) |
| 2 | shared roots also protected | will likely block after setup |

## What gets installed

| Package | From | Role |
| --- | --- | --- |
| `linux-asahi-sep` | this repo, `kernel/` | AsahiLinux 7.2.15 + the `apple_sep` driver (module, not auto-loaded at install) |
| `libfprint-aurora`, `fprintd-aurora` | [aurora-silicon/alarm-aurora](https://github.com/aurora-silicon/alarm-aurora) (pinned) | fingerprint library with the SEP driver, fprintd with durable delete + password fallback |
| `aurora-sep`, `aurora-xart`, `aurora-touchid-rearm`, `aurora-sep-host-state` | same | driver loading and calibration, xART inspection, lockout re-arm, power-cut repair |
| `plumtouch` | this repo, `userspace/` | `plumtouch-setup`, `plumtouch-enroll`, `plumtouch-pam`, read-only gigalocker tools |
| `waytouch` (default) | [WayTouch](https://github.com/B4nJuice/WayTouch) | lock screen + the Touch ID window |

The aurora packages are built by CI from aurora's own, unmodified PKGBUILDs at a
pinned commit (`ci/build-aurora.sh`) — no fork, their provenance and licences
stay theirs.

## Repository layout

```
install.sh   the installer (released as plumtouch-install.sh)
kernel/      PKGBUILD for linux-asahi-sep + patches + config fragment + modprobe.d
userspace/   PKGBUILD for plumtouch: monitored setup/enrol/remove, PAM glue, read-only tools
ci/          build-aurora.sh (pinned aurora driver stack) and its build dependencies
tools/       read-only APFS/gigalocker inspectors (gl_snapshot, gl_diff, apfs_gl_locate)
tests/       guard safety model (26 tests) + gigalocker diff tests (9), no SEP, no disk
docs/        install, decision & runbook, architecture, oracle findings, risks, building
.github/     CI: tests + lint + installer dry-run on each change; arm64 package builds; releases
```

## Hardware & scope

- **Supported:** MacBook Air M1 2020 — J313 / T8103, Asahi stub sepOS 13.5,
  Arch Linux ARM with `linux-asahi` and GRUB.
- Other M1 machines (J274 Mac mini, J293 MacBook Pro 13") cold-boot the SEP the
  same way but need their own device tree and are untested. M2 and later
  (warm-attach SEP) are out of scope.
- Fedora Asahi Remix: not packaged here (pacman/PKGBUILD only).

## FAQ

**Does Touch ID work on Asahi Linux?** Not in official Asahi Linux, where Touch
ID support is still listed as TBA. Yes on the M1 MacBook Air (J313) with
PlumTouch, which packages the aurora-silicon Secure Enclave driver and paid4j's
J313 port: `sudo`, login and polkit by finger, and the lock screen with
[WayTouch](https://github.com/B4nJuice/WayTouch).

**Does it work on Fedora Asahi Remix?** Not packaged here: pacman / PKGBUILD
(Arch Linux ARM) only.

**Which Macs are supported?** The MacBook Air M1 2020 (J313 / T8103). Other M1
machines (J274 Mac mini, J293 MacBook Pro 13") need their own device tree and
are untested; M2 and later are out of scope. See [Hardware & scope](#hardware--scope).

**Does it break Touch ID in macOS?** Not in our testing: after enrolling and
using Touch ID in Linux, macOS Touch ID, keychain and FileVault kept working.
The guard exists so that, if the enclave ever tried to touch a macOS record, the
write would be refused rather than done.

**Can I go back?** Yes: `sudo plumtouch-pam --disable`, remove the packages,
boot `linux-asahi`. Fingerprints live in the enclave; remove them first with
`plumtouch-enroll --remove`. See [Rolling back](docs/INSTALL.md#rolling-back).

**Why not a USB fingerprint reader?** That works too (plain libfprint) and needs
none of this. PlumTouch is for the sensor already built into the keyboard.

## Related projects

- **[WayTouch](https://github.com/B4nJuice/WayTouch)** — Touch ID for the Wayland
  lock screen and a GTK4 window to manage fingerprints, built on PlumTouch.
- **[paid4j/touchid-asahi-m1](https://github.com/paid4j/touchid-asahi-m1)** —
  the J313 (M1 MacBook Air) port of the SEP driver and its Touch ID patches.
- **[aurora-silicon/linux](https://github.com/aurora-silicon/linux)** — the
  Secure Enclave (SEP) driver and xART guard.
- **[aurora-silicon/alarm-aurora](https://github.com/aurora-silicon/alarm-aurora)** —
  Arch Linux ARM packages for the aurora Touch ID userspace stack.

## Contributing

Issues and pull requests welcome — see [`CONTRIBUTING.md`](CONTRIBUTING.md) and
[`SECURITY.md`](SECURITY.md). Reports from other M1 machines are especially useful.

## Name and forks

The code is GPL-2.0: you are free to study, modify, fork and redistribute it
under the same licence. The **PlumTouch** and **WayTouch** names, however, refer
to this project: forks and modified versions must use a different name and must
not present themselves as the official project. Contributions are welcome here
through pull requests.

## Credits & license

- SEP driver, xART guard and the aurora userspace stack: **aurora-silicon**
  (`aurora-silicon/linux`, `aurora-sep-userspace`, `alarm-aurora`).
- J313 port, SPI2/Mesa device tree, T8103 guard patch: **paid4j**
  (`paid4j/touchid-asahi-m1`).
- Base kernel: **Asahi Linux**.
- This repository (packaging, installer, monitoring tools, safety model, docs):
  GPL-2.0-only, like the kernel and driver it builds on. Per-patch provenance in
  [`patches/README.md`](patches/README.md).

**No warranty.** This touches storage shared with macOS. You accept the risk.
