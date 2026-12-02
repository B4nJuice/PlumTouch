## What & why


## Risk to macOS / SEP
- [ ] No new code path can rewrite a pre-Linux xART record without the guard + a backup
- [ ] No code restores a gigalocker image to the partition
- [ ] Guard-logic changes come with tests in `tests/`

## Testing
- [ ] `tests/test_guard.py` passes
- [ ] patches still apply on `asahi-7.2.15-2`
- [ ] (if applicable) built via `build-packages` CI
