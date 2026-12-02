# Kernel patches

The five patches applied by `kernel/PKGBUILD` live in `kernel/` (makepkg needs
them beside the PKGBUILD). They are **not modified** by this repo.

Provenance: `github.com/paid4j/touchid-asahi-m1` (GPL-2.0), applied on top of
`AsahiLinux/linux` tag `asahi-7.2.15-2` (commit `6ba0637`). Verified to apply
cleanly with `git am` on that exact base (see `.github/workflows/`).

- 0001 KEYS: trusted: runtime registration of trusted-key sources
- 0002 spi: apple: Mesa hardware CS timing + IRQ FIFO path
- 0003 arm64: dts: apple: t8103-j313 SPI2 + Mesa fingerprint sensor
- 0004 soc: apple: the full apple_sep Touch ID driver (ported from aurora-silicon)
- 0005 soc: apple: xart_guard=1 default on T8103 + ADT apfs-preboot-uuid

We deliberately do not alter the tested kernel code. The extra "hardened
level 1" safety (explicit consent + before/after gigalocker verification) is
implemented in userspace, in `aurora-touchid-setup`, so nothing unverifiable
is added to the kernel.
