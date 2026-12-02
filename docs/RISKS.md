# Risks, ranked, with mitigations

Estimates are reasoned from the driver code and the aurora docs, not guarantees.

| # | Risk | Rough likelihood | Mitigation in this repo |
|---|------|------------------|--------------------------|
| 1 | sepOS 13.5 rewrites a shared record a newer macOS also reads → macOS Touch ID/keychain hiccup | some effect 20–40%; data loss <5% | guard=1 + backup of the one setup rewrite; before/after diff; verify macOS after setup |
| 2 | A refused/failed write desyncs SEP vs disk | 10–30% over the install's life; usually Linux-only | fail-closed guard; recover with `aurora-xart reset-touchid` |
| 3 | Crash between new-slot write and old-slot delete leaves duplicates | ~1–2%/yr | driver fails closed on duplicates; modelled + tested |
| 4 | OS identity collides with macOS's | low | this machine boots under a distinct stub identity (checked) |
| 5 | APFS locator picks a wrong extent | <0.1% | independent `apfs_gl_locate.py` cross-check before any write |
| 6 | LocalPolicy / boot damage | <0.1% | driver sends no policy-changing request; loads firmware from reserved memory |

## Things that make it worse — don't
- Restoring an old gigalocker image (anti-replay desync). Never.
- Running setup on low battery or forcing power-off mid-operation.
- Setting `xart_guard=0` before you've accepted losing macOS protection.

## If Touch ID blocks
`aurora-xart status`, then `aurora-xart reset-touchid` (new keybag), or drop to
`xart_guard=0` knowingly. A block never harms macOS.
