# How Touch ID works here, and where the risk is

## The pieces
- **Mesa sensor** on SPI2, paired to the Secure Enclave (SEP) with a factory
  key. Traffic is encrypted; Linux never sees a fingerprint image.
- **SEP** runs its own OS (sepOS 13.5 on the M1 Asahi stub). Linux talks to it
  over a mailbox; the biometric endpoint (SBIO) answers yes/no.
- **xART gigalocker**: the SEP has no storage, so it keeps anti-replay records
  in a 6 MiB `.gl` file in the `iBootSystemContainer` APFS partition. This is
  **shared by every OS on the Mac**. Record contents are SEP-encrypted.
- **Secure Storage Component (M1 gen-2 SSC)**: holds the freshness anchors.
  This is why restoring an old `.gl` image is rejected — never do it.

## Why writing happens (and the risk)
On M1 the host **cold-boots** the SEP each boot. Creating Linux's keybag, and
every fingerprint match, make the enclave **rewrite xART records** — including
records that predate Linux and that macOS also reads. The driver does not choose
these writes; the SEP asks for them. Our read-only "oracle" experiment confirmed
macOS itself rewrites the same shared roots and session records in normal use
(see ORACLE-FINDINGS.md), so Linux's writes are the same *class* of operation —
but which exact record Linux hits at keybag creation is not proven to be one
macOS also rewrites.

## The guard
`xart_guard` keeps a list of the records Linux created and refuses to rewrite or
delete any pre-Linux session record not on that list. Level 1 allows the two
shared roots (needed for normal operation) and exactly one backed-up rewrite
during keybag creation; level 2 also refuses the roots. A refused write **fails
closed**: the enclave's request fails, no macOS record changes, and Touch ID may
stop until reboot. The decision logic is `decide()` in the driver's
`xart_guard.rs`, modelled and tested in `../tests/`.

## What the driver never does
- It never writes outside the 6 MiB `.gl` window.
- It loads the SEP firmware iBoot placed in reserved memory; it loads nothing
  from disk and sends no LocalPolicy-changing request.
