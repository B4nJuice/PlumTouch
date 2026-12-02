# Security policy

This project interacts with the Apple Secure Enclave and storage shared with
macOS. Please treat the following as security-sensitive.

## Reporting
Report privately via GitHub's **"Report a vulnerability"** (Security tab). Do not
open a public issue for anything that could corrupt a user's SEP/xART state or
macOS boot/keychain. Include your SoC (e.g. T8103/J313), sepOS version
(`cat /proc/device-tree/chosen/asahi,os-fw-version`), kernel version, the guard
level, and `dmesg` around the event. **Never** paste raw gigalocker images or
record UUIDs — they identify your machine.

## Scope that matters most
- Any path that could rewrite or delete a **pre-Linux** xART record without the
  guard allowing it, or without a backup.
- Any path that writes outside the 6 MiB `.gl` window of `iBootSystemContainer`.
- Anything that could desync SEP anti-replay state (e.g. restoring an old image).

## Non-goals
Breaking the Secure Enclave, extracting biometric data, or bypassing anti-replay
are explicitly out of scope and will not be accepted.
