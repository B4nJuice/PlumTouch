# Building

Nothing here needs to run on your Mac to be built — use the CI, or any aarch64
Arch Linux ARM box. The build never touches the SEP.

## Via GitHub CI
Trigger the **build-packages** workflow (manual). It needs an arm64 runner
(`ubuntu-24.04-arm`); a private repo may need a paid plan or a self-hosted
arm64 runner. Artifacts: `linux-asahi-sep` and `plumtouch` packages.

## Locally (aarch64 ALARM)
```sh
cd kernel && makepkg -s            # builds linux-asahi-sep (long, needs rustup)
cd ../userspace && makepkg -s      # builds plumtouch
```
You also need the aurora userspace (libfprint `aurora` driver, fprintd,
`aurora-sep`, `aurora-xart`) from aurora-silicon/alarm-aurora.

## Install (coexists with your current kernel)
```sh
sudo pacman -U linux-asahi-sep-*.pkg.tar.*    # adds a boot entry; keeps linux-asahi
sudo pacman -U plumtouch-*.pkg.tar.*
```
Reboot into `linux-asahi-sep`. Nothing has touched the SEP yet. Then run
`sudo plumtouch-setup`. See DECISION-AND-RUNBOOK.md.

> The author has not built these; the first green CI run is the real check.

## The aurora driver stack

PlumTouch runs on aurora-silicon's userspace (libfprint with the SEP driver,
fprintd with durable delete, aurora-sep services). CI builds it from aurora's
own PKGBUILDs at a pinned `alarm-aurora` commit, unmodified:

```sh
sudo pacman -S --needed $(grep -v '^#' ci/aurora-makedepends.txt)
INSTALL_INTERMEDIATE=1 ci/build-aurora.sh ~/aurora-out   # ~5 min on the M1
```

`INSTALL_INTERMEDIATE=1` installs the freshly built `libfprint-aurora` so that
`fprintd-aurora` can link against it (they depend on each other at runtime, so
the build uses `makepkg -d`). Leave it unset on a machine that already has
`libfprint-aurora` installed. To move to a newer aurora, change
`ALARM_AURORA_COMMIT` in the script and let CI rebuild.
