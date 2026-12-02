# Contributing

Thanks for helping. This project touches storage shared with macOS, so safety
review matters more than features.

## Workflow
- Work on a branch; open a pull request against `main`. No direct pushes to `main`.
- One logical change per PR. Reference an issue when there is one.
- CI must pass: the guard safety tests (`tests/test_guard.py`) and the
  patch-apply check must stay green.
- Keep the vendored kernel patches (`kernel/0*.patch`) unmodified. New kernel
  behaviour should come from upstream (aurora-silicon / Asahi) or a clearly
  separate, reviewed patch — never silent edits to the tested driver.

## Ground rules for anything that can write to the SEP
- Default to the safest behaviour. A refused write must fail closed.
- Never add a code path that restores a gigalocker image to the partition.
- Any change to the guard logic must come with tests in `tests/`.

## Style
- POSIX `sh` for scripts; `python3` standard library only for tools, run with `-I`.
- Explain *why* in comments, not just *what*.

By contributing you agree your work is licensed GPL-2.0-only.
