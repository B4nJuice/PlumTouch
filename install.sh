#!/usr/bin/env bash
# PlumTouch installer — Touch ID on Linux for the Apple M1 MacBook Air (J313),
# Arch Linux ARM / Asahi.
#
#   bash install.sh              full install: PlumTouch + WayTouch (lock screen
#                                and the "Touch ID" fingerprint manager window)
#   bash install.sh --minimal    PlumTouch only: kernel, driver stack, monitored
#                                enrolment, Touch ID for sudo/login. No WayTouch.
#
# Other options:
#   --from DIR      use the .pkg.tar.* files in DIR instead of downloading
#   --version TAG   install a given release (default: the latest)
#   --no-enroll     install everything but do not enrol a finger yet
#   --yes           do not ask before each step (the Secure Enclave consent
#                   is still asked: it is never implied)
#   --dry-run       print the plan, change nothing
#   --force         skip the "is this a MacBook Air M1 (J313)?" check
#
# It runs in two phases with ONE reboot in between, and simply resumes when you
# run it again:
#   Phase A (your normal kernel)  install the linux-asahi-sep kernel next to
#                                 your current one + a boot menu entry.
#   Phase B (the -sep kernel)     install the driver stack and plumtouch, enrol
#                                 a finger (monitored), wire PAM, then WayTouch.
#
# Safe by design: your current kernel stays the default boot entry; nothing
# touches the Secure Enclave before you consent in phase B; the enrolment images
# the storage shared with macOS read-only before and after and shows what
# changed; every PAM file edited is backed up; your password keeps working.
set -euo pipefail

REPO=B4nJuice/PlumTouch
WAYTOUCH_REPO=B4nJuice/WayTouch
FROM="" ; TAG=latest ; MINIMAL=0 ; ENROLL=1 ; YES=0 ; DRY=0 ; FORCE=0

BOLD=$'\e[1m'; GRN=$'\e[32m'; YEL=$'\e[33m'; RED=$'\e[31m'; OFF=$'\e[0m'
info() { printf '%s==>%s %s\n' "$GRN" "$OFF" "$*"; }
warn() { printf '%s!  %s%s\n' "$YEL" "$*" "$OFF"; }
die()  { printf '%s✗  %s%s\n' "$RED" "$*" "$OFF" >&2; exit 1; }
run()  { if [ "$DRY" = 1 ]; then printf '   [dry-run] %s\n' "$*"; else "$@"; fi; }
ask()  {
  { [ "$YES" = 1 ] || [ "$DRY" = 1 ]; } && return 0
  printf '%s%s%s [Y/n] ' "$BOLD" "$1" "$OFF"; read -r r
  case "$r" in n|N|no|non) return 1 ;; *) return 0 ;; esac
}
usage() { sed -n '2,/^set -euo/p' "$0" | sed 's/^# \{0,1\}//;/^set -euo/d'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --minimal) MINIMAL=1 ;;
    --from) FROM="${2:?--from needs a directory}"; shift ;;
    --version) TAG="${2:?--version needs a tag, e.g. v0.2.0}"; shift ;;
    --no-enroll) ENROLL=0 ;;
    --yes|-y) YES=1 ;;
    --dry-run) DRY=1 ;;
    --force) FORCE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
  shift
done

SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=""
if [ "$MINIMAL" = 1 ]; then MODE="minimal (PlumTouch only)"; RERUN="bash install.sh --minimal"
else MODE="full (PlumTouch + WayTouch)"; RERUN="bash install.sh"; fi

# ---------------------------------------------------------------- machine check
MODEL=$(tr -d '\0' < /proc/device-tree/compatible 2>/dev/null || true)
case "$MODEL" in
  *apple,j313*) ;;
  *) if [ "$FORCE" = 1 ]; then warn "not a MacBook Air M1 (J313) — continuing because of --force"
     else die "this is not a MacBook Air M1 (J313); PlumTouch only supports that machine.
   (device-tree: ${MODEL:-none}). --force skips this check (for testing only)."; fi ;;
esac
if [ "$DRY" = 0 ]; then
  command -v pacman >/dev/null || die "pacman not found: PlumTouch targets Arch Linux ARM"
fi

KREL=$(uname -r)
case "$KREL" in *-sep*) PHASE=B ;; *) PHASE=A ;; esac
# For CI dry-runs only: pretend to be in a given phase.
[ "$DRY" = 1 ] && [ -n "${PLUMTOUCH_TEST_PHASE:-}" ] && PHASE=$PLUMTOUCH_TEST_PHASE
info "PlumTouch installer — mode: ${BOLD}$MODE${OFF}, kernel $KREL -> phase $PHASE"
[ "$DRY" = 1 ] && warn "dry-run: nothing will be changed"
echo

# -------------------------------------------------------------- package fetch
PKGDIR=""
get_packages() {  # fills $PKGDIR with the release's .pkg.tar.* (or uses --from)
  if [ -n "$FROM" ]; then PKGDIR=$(realpath "$FROM"); return; fi
  PKGDIR=$(mktemp -d); trap 'rm -rf "$PKGDIR"' EXIT
  if [ "$DRY" = 1 ]; then info "[dry-run] would download release $TAG of $REPO"; return; fi
  info "Downloading release $TAG of github.com/$REPO …"
  if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
    local t=$TAG; [ "$t" = latest ] && t=$(gh release view -R "$REPO" --json tagName -q .tagName)
    gh release download "$t" -R "$REPO" -p '*.pkg.tar.*' -p SHA256SUMS -D "$PKGDIR"
  else
    local api="https://api.github.com/repos/$REPO/releases/latest"
    [ "$TAG" = latest ] || api="https://api.github.com/repos/$REPO/releases/tags/$TAG"
    curl -fsSL "$api" | python3 -c 'import json,sys
for a in json.load(sys.stdin)["assets"]:
    n=a["name"]
    if ".pkg.tar." in n or n=="SHA256SUMS": print(a["browser_download_url"])' > "$PKGDIR/urls" \
      || die "cannot reach the GitHub release (private repo? run 'gh auth login', or use --from DIR)"
    (cd "$PKGDIR" && xargs -n1 curl -fLO --retry 3 < urls)
  fi
  if [ -f "$PKGDIR/SHA256SUMS" ]; then
    (cd "$PKGDIR" && sha256sum --ignore-missing -c SHA256SUMS) >/dev/null \
      || die "checksum mismatch in the downloaded packages — not installing"
    info "Checksums verified."
  fi
}
pkg() {  # pkg NAME -> newest file for package NAME in $PKGDIR
  if [ "$DRY" = 1 ] && [ -z "$FROM" ]; then echo "$1-<release>.pkg.tar.xz"; return; fi
  find "$PKGDIR" -maxdepth 2 -name "$1-[0-9]*.pkg.tar.*" ! -name '*.sig' | sort -V | tail -1
}

# --------------------------------------------------------------------- PHASE A
if [ "$PHASE" = A ]; then
  get_packages
  KPKG=$(pkg linux-asahi-sep); [ -n "$KPKG" ] || die "linux-asahi-sep package not found in $PKGDIR"
  if [ "$DRY" = 0 ]; then
    tar -tf "$KPKG" | grep -qE 'apple-sep\.ko' || die "$KPKG does not contain the apple_sep driver"
  fi
  cat <<EOF
${BOLD}Phase A${OFF} installs the Touch ID kernel ${BOLD}next to${OFF} your current one:
  - linux-asahi-sep (AsahiLinux 7.2.15 + the apple_sep Secure Enclave driver,
    guard xart_guard=1). The driver is a module that is NOT auto-loaded.
  - a boot menu entry for it. Your current kernel stays the default.
Nothing touches the Secure Enclave in this phase.
EOF
  ask "Install the kernel now?" || die "cancelled, nothing changed"
  run $SUDO pacman -U --needed "$KPKG"

  if [ -d /boot/grub ] && command -v grub-mkconfig >/dev/null; then
    info "Updating the GRUB menu (backup of grub.cfg first)…"
    run $SUDO cp -n /boot/grub/grub.cfg "/boot/grub/grub.cfg.bak-$(date +%Y%m%d-%H%M%S)"
    run $SUDO grub-mkconfig -o /boot/grub/grub.cfg
  else
    warn "GRUB not found: add a boot entry for /boot/vmlinuz-linux-asahi-sep +"
    warn "initramfs-linux-asahi-sep.img in your bootloader yourself (see docs/INSTALL.md)."
  fi
  cat <<EOF

${GRN}${BOLD}Phase A done.${OFF}
  1. Reboot:  ${BOLD}sudo reboot${OFF}
  2. In the GRUB menu pick ${BOLD}linux-asahi-sep${OFF} ("Advanced options" if needed).
     If you do nothing you boot your usual kernel: nothing is lost.
  3. Run this installer again — it continues with phase B:
       ${BOLD}$RERUN${OFF}
EOF
  exit 0
fi

# --------------------------------------------------------------------- PHASE B
info "Running the Touch ID kernel ($KREL)."
get_packages

STACK=(libfprint-aurora fprintd-aurora aurora-touchid-rearm aurora-xart
       aurora-sep-host-state aurora-sep plumtouch)
FILES=()
for p in "${STACK[@]}"; do
  f=$(pkg "$p"); [ -n "$f" ] || die "package $p not found in $PKGDIR"
  FILES+=("$f")
done
cat <<EOF
${BOLD}Step 1/4 — driver stack + PlumTouch${OFF}
  libfprint-aurora, fprintd-aurora   fingerprint library + service with the SEP driver
                                     (replace Arch's libfprint/fprintd: answer 'y')
  aurora-sep, aurora-xart, …         driver loading, calibration, lockout re-arm, repair
  plumtouch                          monitored setup/enrol + reversible PAM
EOF
ask "Install them?" || die "cancelled"
run $SUDO pacman -U --needed "${FILES[@]}"

# -- enrolment ---------------------------------------------------------------
echo
info "${BOLD}Step 2/4 — enrol a finger (monitored)${OFF}"
HAVE=$(fprintd-list "${SUDO_USER:-$(id -un)}" 2>/dev/null | grep -c ' - #' || true)
if [ "${HAVE:-0}" -gt 0 ]; then
  echo "   You already have $HAVE fingerprint(s) enrolled — skipping."
elif [ "$ENROLL" = 0 ]; then
  echo "   Skipped (--no-enroll). Later: sudo plumtouch-setup"
else
  cat <<EOF
   This is the ${BOLD}first write to the Secure Enclave${OFF}. plumtouch-setup:
     - images the storage shared with macOS read-only (before),
     - loads the driver and asks you to touch the sensor several times,
     - images it again (after) and tells you OK / REVIEW / STOP.
   On this M1 one backed-up rewrite of a setup record is expected. Do it on AC power.
   You will be asked to type ${BOLD}I CONSENT${OFF}.
EOF
  if [ "$DRY" = 1 ]; then echo "   [dry-run] sudo plumtouch-setup"
  else $SUDO plumtouch-setup || warn "setup did not finish; rerun: sudo plumtouch-setup"; fi
fi

# -- PAM -----------------------------------------------------------------------
echo
info "${BOLD}Step 3/4 — use Touch ID for sudo and login${OFF} (password kept as fallback)"
if ask "Enable it?"; then
  run $SUDO plumtouch-pam --enable
  for f in /etc/pam.d/sudo /etc/pam.d/sudo-i; do
    [ -f "$f" ] && grep -q 'pam_fprintd\.so' "$f" && ! grep -q 'pam_fprintd\.so.*max-tries' "$f" || continue
    run $SUDO cp -a "$f" "$f.bak-$(date +%Y%m%d-%H%M%S)"
    run $SUDO sed -i -E 's#(pam_fprintd\.so)#\1 max-tries=1 timeout=10#' "$f"
    echo "   $f: quick fallback (Ctrl-C or 10 s -> password)"
  done
fi

# -- WayTouch ------------------------------------------------------------------
echo
if [ "$MINIMAL" = 1 ]; then
  info "${BOLD}Step 4/4 — WayTouch skipped${OFF} (--minimal). Add it later with WayTouch's installer:"
  echo "   https://github.com/$WAYTOUCH_REPO#install"
else
  info "${BOLD}Step 4/4 — WayTouch${OFF}: lock-screen unlock + the 'Touch ID' manager window"
  WT_ARGS=(); [ "$YES" = 1 ] && WT_ARGS+=(--yes); [ "$DRY" = 1 ] && WT_ARGS+=(--dry-run)
  WT_PKG=$( [ -n "$FROM" ] && find "$FROM" -maxdepth 2 -name 'waytouch-[0-9]*.pkg.tar.*' | sort -V | tail -1 || true)
  [ -n "$WT_PKG" ] && WT_ARGS+=(--from "$(dirname "$WT_PKG")")
  WT=$(mktemp)
  if [ -n "$FROM" ] && [ -f "$FROM/waytouch-install.sh" ]; then cp "$FROM/waytouch-install.sh" "$WT"
  elif command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
    gh release download -R "$WAYTOUCH_REPO" -p waytouch-install.sh -O "$WT" --clobber 2>/dev/null || WT=""
  else
    curl -fsSL -o "$WT" "https://github.com/$WAYTOUCH_REPO/releases/latest/download/waytouch-install.sh" \
      2>/dev/null || WT=""
  fi
  [ -n "$WT" ] || warn "could not fetch WayTouch's installer; get it from https://github.com/$WAYTOUCH_REPO"
  if [ -n "$WT" ] && [ -s "$WT" ]; then
    bash "$WT" "${WT_ARGS[@]}"
    rm -f "$WT"
  elif [ "$DRY" = 1 ]; then
    echo "   [dry-run] would run WayTouch's installer (install WayTouch, polkit agent, lock screen)"
  fi
fi

cat <<EOF

${GRN}${BOLD}PlumTouch is installed.${OFF}
  - Test:   ${BOLD}sudo -k; sudo true${OFF}  then touch the sensor (Ctrl-C = password).
  - Fingers: ${BOLD}sudo plumtouch-enroll left-index-finger${OFF}, ${BOLD}--remove <finger>${OFF}$(
    [ "$MINIMAL" = 1 ] || printf '\n            or the %sTouch ID%s window (waytouch manage).' "$BOLD" "$OFF")
  - Boot macOS once to confirm its Touch ID and keychain still work.
  - Undo: docs/INSTALL.md, section "Rolling back".
EOF
