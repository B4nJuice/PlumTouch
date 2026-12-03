#!/usr/bin/env bash
# build-aurora.sh — build the aurora-silicon Touch ID userspace stack that
# PlumTouch runs on, from a PINNED alarm-aurora commit.
#
# We build aurora's own PKGBUILDs untouched (no fork, provenance and licences
# stay theirs). The six packages, in build order:
#   libfprint-aurora      libfprint + the SEP ("aurora") fingerprint driver
#   fprintd-aurora        fprintd with durable delete + password fallback
#   aurora-touchid-rearm  re-arm Touch ID with the password after a lockout
#   aurora-xart           inspect the Linux side of the SEP / xART state
#   aurora-sep-host-state repair a host-state store cut short by a power loss
#   aurora-sep            driver loading, calibration, services
#
# libfprint-aurora and fprintd-aurora depend on each other at runtime
# (fprintd-aurora provides fprintd-aurora-no-enroll-gc), so the build skips
# runtime dependency checks (-d) and, with INSTALL_INTERMEDIATE=1 (CI), installs
# the freshly built libfprint-aurora with -dd so fprintd-aurora can link to it.
#
# Usage: ci/build-aurora.sh OUTDIR        (needs base-devel + the deps in
#        ci/aurora-makedepends.txt; run as a normal user with sudo for pacman)
set -euo pipefail

ALARM_AURORA_REPO=https://github.com/aurora-silicon/alarm-aurora
ALARM_AURORA_COMMIT=${ALARM_AURORA_COMMIT:-e500160d7a6fcb551ee4ea3814c9931249dcad4b}
PKGS=(libfprint-aurora fprintd-aurora aurora-touchid-rearm aurora-xart
      aurora-sep-host-state aurora-sep)

OUT=$(realpath -m "${1:?usage: build-aurora.sh OUTDIR}")
WORK=${WORK:-$(mktemp -d)}
mkdir -p "$OUT"

echo "== alarm-aurora @ $ALARM_AURORA_COMMIT"
git init -q "$WORK/alarm-aurora"
cd "$WORK/alarm-aurora"
git remote add origin "$ALARM_AURORA_REPO"
git fetch -q --depth 1 origin "$ALARM_AURORA_COMMIT"
git -c advice.detachedHead=false checkout -q FETCH_HEAD

for p in "${PKGS[@]}"; do
  echo "== building $p"
  ( cd "packages/$p" && makepkg -d --nocheck --noconfirm --cleanbuild )
  cp "packages/$p"/*.pkg.tar.* "$OUT/"
  if [ "$p" = libfprint-aurora ] && [ "${INSTALL_INTERMEDIATE:-0}" = 1 ]; then
    sudo pacman -Udd --noconfirm "packages/$p"/libfprint-aurora-*.pkg.tar.*
  fi
done

echo "== built:"; ls -1 "$OUT"
