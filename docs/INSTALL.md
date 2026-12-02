# Installing PlumTouch on the M1 MacBook Air (J313)

Exact steps for an **Arch Linux ARM** Asahi install that boots with **GRUB**
(the default; this machine has `/boot/grub` + the ESP at `/boot/efi`). Nothing
here touches the Secure Enclave until you run `plumtouch-setup` in step 6.

Your current `linux-asahi` kernel stays installed and stays the default boot
entry. The new kernel is added alongside it; you pick it at the GRUB menu.

## 0. Get the packages

From a [GitHub Release](https://github.com/B4nJuice/PlumTouch/releases), the
`build-packages` CI artifact, or `makepkg` (see [BUILDING.md](BUILDING.md)):

```
linux-asahi-sep-7.2.15.asahi2-1-aarch64.pkg.tar.xz
plumtouch-0.1.0-1-any.pkg.tar.xz
```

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
sudo pacman -U plumtouch-0.1.0-1-any.pkg.tar.*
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
sudo plumtouch-pam --disable           # unwire PAM
sudo pacman -R plumtouch               # remove userspace
sudo pacman -R linux-asahi-sep         # remove the kernel
sudo grub-mkconfig -o /boot/grub/grub.cfg
```

`linux-asahi` was never removed, so you keep booting as before. Never restore an
old gigalocker image over the partition — see
[DECISION-AND-RUNBOOK.md](DECISION-AND-RUNBOOK.md).

## Install with pacman (local repo)

For a private project, use a **local pacman repo** (not the public AUR). One repo
can hold the kernel, `plumtouch` and `waytouch`; pacman then resolves
dependencies and handles upgrades.

```sh
mkdir -p ~/pacman/touchid && cd ~/pacman/touchid
cp /path/to/linux-asahi-sep-*.pkg.tar.* /path/to/plumtouch-*.pkg.tar.* .
repo-add touchid.db.tar.zst *.pkg.tar.*
```

Add once to `/etc/pacman.conf`:

```ini
[touchid]
SigLevel = Optional TrustAll
Server = file:///home/YOUR_USER/pacman/touchid
```

Then `sudo pacman -Sy && sudo pacman -S linux-asahi-sep plumtouch`. A turnkey
helper (`~/touchid-pacman-repo.sh`) sets this up from your downloaded packages.
