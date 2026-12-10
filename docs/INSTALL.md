# Installing PlumTouch on the M1 MacBook Air (J313)

Exact steps for an **Arch Linux ARM** Asahi install that boots with **GRUB**
(the default; this machine has `/boot/grub` + the ESP at `/boot/efi`). Nothing
here touches the Secure Enclave until you run `plumtouch-setup` in step 6.

Your current `linux-asahi` kernel stays installed and stays the default boot
entry. The new kernel is added alongside it; you pick it at the GRUB menu.

## Automatic install (recommended)

Download the installer:

```sh
curl -fLO https://github.com/B4nJuice/PlumTouch/releases/latest/download/plumtouch-install.sh
```

Then **either** the full install, PlumTouch + WayTouch (recommended):

```sh
bash plumtouch-install.sh
```

**or** the minimal install, PlumTouch only:

```sh
bash plumtouch-install.sh --minimal
```

Run it once on your usual kernel (phase A: kernel + GRUB entry), reboot into
`linux-asahi-sep`, run it again (phase B: driver stack, monitored enrolment,
PAM, then WayTouch unless `--minimal`). It verifies `SHA256SUMS`, refuses to run
on anything but a J313, asks before every step, and `--dry-run` prints the plan
without changing anything. `--from DIR` installs from packages you already have.

Every release asset carries a signed build provenance (Sigstore), proving it was
built by this repository's CI. To check one before running it:

```sh
gh attestation verify plumtouch-install.sh --repo B4nJuice/PlumTouch
```

The rest of this page is the same thing **by hand**, step by step.

## Manual install

## 0. Get the packages

From a [GitHub Release](https://github.com/B4nJuice/PlumTouch/releases), the
`build-packages` CI artifact, or `makepkg` (see [BUILDING.md](BUILDING.md)):

```
linux-asahi-sep-7.2.15.asahi2-1-aarch64.pkg.tar.xz
plumtouch-0.2.0-1-any.pkg.tar.xz
# the driver stack (also in each release, built from aurora-silicon/alarm-aurora):
libfprint-aurora-*.pkg.tar.xz  fprintd-aurora-*.pkg.tar.xz  aurora-sep-*.pkg.tar.xz
aurora-xart-*.pkg.tar.xz  aurora-touchid-rearm-*.pkg.tar.xz  aurora-sep-host-state-*.pkg.tar.xz
```

Install the six driver-stack packages together, before `plumtouch`:
`sudo pacman -U libfprint-aurora-* fprintd-aurora-* aurora-*` (answer `y` to
replace Arch's `libfprint`/`fprintd`).

## 1. Verify what you downloaded (no install yet)

```sh
cd ~/sep-research/artifacts          # wherever you put them
sha256sum kernel/linux-asahi-sep-*.pkg.tar.* userspace/plumtouch-*.pkg.tar.* 2>/dev/null \
  || sha256sum linux-asahi-sep-*.pkg.tar.* plumtouch-*.pkg.tar.*
# sanity-check the kernel package actually has your board + the SEP module:
tar -tf linux-asahi-sep-*.pkg.tar.* | grep -E 'vmlinuz$|t8103-j313\.dtb|apple-sep\.ko'
```

You should see `vmlinuz`, `t8103-j313.dtb` and `apple-sep.ko`.

## 2. Back up your boot config (so you can always return)

```sh
sudo cp /boot/grub/grub.cfg /boot/grub/grub.cfg.bak
```

## 3. Install the kernel (adds a boot entry; does not replace linux-asahi)

```sh
sudo pacman -U linux-asahi-sep-*.pkg.tar.*
```

mkinitcpio (you have the `90-mkinitcpio-install.hook`) builds
`/boot/initramfs-linux-asahi-sep.img` and copies `/boot/vmlinuz-linux-asahi-sep`
automatically.

## 4. Add it to the GRUB menu

```sh
sudo grub-mkconfig -o /boot/grub/grub.cfg
grep -i 'linux-asahi-sep' /boot/grub/grub.cfg    # confirm an entry exists
```

`linux-asahi` remains the default; `linux-asahi-sep` is an extra entry.

## 5. Reboot into linux-asahi-sep — still no SEP activity

Reboot, and at the GRUB menu pick the **linux-asahi-sep** entry (or its
"Advanced options" submenu). Then:

```sh
uname -r                 # expect 7.2.15-sep-1-ARCH
lsmod | grep apple_sep   # expect NOTHING — the driver is not auto-loaded
```

If anything is wrong, just reboot and pick `linux-asahi` again. Nothing has
touched the Secure Enclave at this point.

## 6. Install the safety userspace, then enrol (first SEP write — deliberate)

```sh
sudo pacman -U plumtouch-0.2.0-1-any.pkg.tar.*
sudo plumtouch-setup        # loads apple_sep (xart_guard=1), enrols 1 finger, MONITORED
```

`plumtouch-setup` images the macOS-shared gigalocker read-only before and after
and shows exactly what the Secure Enclave changed. Read its output; it stops
loudly if anything beyond the expected one setup rewrite changed. Run on AC power.

Add more fingers later:

```sh
sudo plumtouch-enroll left-index-finger     # monitored, same safety
fprintd-list "$USER"
```

## 7. Wire Touch ID for sudo / login (password kept as fallback)

```sh
sudo plumtouch-pam --enable     # sudo, system-local-login (and hyprlock)
plumtouch-pam --status
```

For the **Wayland lock screen** specifically, use
**[WayTouch](https://github.com/B4nJuice/WayTouch)** (`sudo waytouch lock enable`).

## 8. Verify macOS is still fine

Boot macOS once and confirm Touch ID, the keychain and FileVault still work
before you rely on Linux Touch ID day to day.

## Rolling back

```sh
# optional: remove fingerprints from the enclave first (monitored), one per finger
sudo plumtouch-enroll --remove right-index-finger
sudo waytouch lock disable             # if WayTouch is installed
sudo pacman -R waytouch                # idem
sudo plumtouch-pam --disable           # unwire PAM
sudo pacman -R plumtouch aurora-sep aurora-xart aurora-touchid-rearm aurora-sep-host-state
sudo pacman -S libfprint fprintd       # back to Arch's own (replaces the aurora ones)
sudo pacman -R linux-asahi-sep         # remove the kernel
sudo grub-mkconfig -o /boot/grub/grub.cfg
```

The PAM files edited by the installer's quick fallback have a `*.bak-<date>`
copy next to them if you want them exactly as before.

`linux-asahi` was never removed, so you keep booting as before. Never restore an
old gigalocker image over the partition — see
[DECISION-AND-RUNBOOK.md](DECISION-AND-RUNBOOK.md).

## Install with pacman (local repo)

To install and upgrade with plain `pacman`, use a **local pacman repo**. One repo
can hold the kernel, `plumtouch` and `waytouch`; pacman then resolves
dependencies and handles upgrades.

```sh
mkdir -p ~/pacman/touchid && cd ~/pacman/touchid
cp /path/to/release/*.pkg.tar.* .      # kernel, plumtouch, aurora stack, waytouch
repo-add touchid.db.tar.zst *.pkg.tar.*
```

Add once to `/etc/pacman.conf`:

```ini
[touchid]
SigLevel = Optional TrustAll
Server = file:///home/YOUR_USER/pacman/touchid
```

Then `sudo pacman -Sy && sudo pacman -S linux-asahi-sep plumtouch waytouch`. A turnkey
helper (`~/touchid-pacman-repo.sh`) sets this up from your downloaded packages.
