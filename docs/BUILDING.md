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
