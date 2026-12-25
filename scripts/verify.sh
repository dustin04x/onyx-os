#!/bin/sh
# BAREMETAL: ONYX end-to-end verification.
#
# Runs from anywhere: resolves the repository root from this script's path.
# Intended to be invoked via `make verify` (wired by the lead in the Makefile).
#
# Steps:
#   1. preflight required Makefile targets
#   2. make clean          (removes build/ only; never .venv or third_party)
#   3. make iso            (and check build/onyx.iso)
#   4. make run-serial     (bounded QEMU serial boot check; check log)
#   5. selftests           (`make selftest`, or `make run-selftest` if that is
#                           the target name the Makefile provides)
#   6. make test           (unit tests, no QEMU)
#   7. make test-integration (real-QEMU live tests)
#   8. tracked-file hygiene (no generated artifacts tracked by git)
#   9. no lingering QEMU process using onyx.iso (report/fail, never kill)
#
# It never counts a skipped/missing test target as success: required targets
# must exist, and each `make` step must exit zero.

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR/.."

STEP=startup
finish() {
    rc=$?
    if [ "$rc" -ne 0 ]; then
        printf '\nverify.sh: FAILED during step: %s (exit %s)\n' "$STEP" "$rc" >&2
    fi
}
trap finish EXIT

step() {
    STEP=$1
    printf '\n==> %s\n' "$STEP"
}

die() {
    printf 'verify.sh: %s\n' "$*" >&2
    exit 1
}

have_make_target() {
    # Match a top-level Makefile target definition (e.g. "test:" or "iso: ...").
    grep -Eq "^[[:space:]]*$1[[:space:]]*:" Makefile
}

[ -f Makefile ] || die "Makefile not found in repository root: $(pwd)"

step "preflight: Makefile targets"
for target in clean iso run-serial test test-integration; do
    have_make_target "$target" || die "Makefile has no '$target' target; lead must wire it before verification"
done

SELFTEST_TARGET=
for candidate in selftest run-selftest; do
    if have_make_target "$candidate"; then
        SELFTEST_TARGET=$candidate
        break
    fi
done
if [ -z "$SELFTEST_TARGET" ]; then
    die "Makefile has no selftest target ('selftest' preferred, 'run-selftest' accepted); lead must align"
fi
printf 'selftest target: make %s\n' "$SELFTEST_TARGET"

step "clean build outputs (make clean)"
make clean

step "build ISO (make iso)"
make iso
[ -f build/onyx.iso ] || die "make iso succeeded but build/onyx.iso is missing"

step "serial boot check (make run-serial)"
make run-serial
[ -f build/logs/serial.log ] || die "serial log build/logs/serial.log is missing"

step "exception selftests (make $SELFTEST_TARGET)"
make "$SELFTEST_TARGET"

step "unit tests (make test)"
make test

step "real-QEMU integration tests (make test-integration)"
make test-integration

step "tracked-file hygiene"
command -v git >/dev/null 2>&1 || die "git not found; cannot check repository hygiene"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "not a git work tree; cannot check repository hygiene"

if git ls-files -- build .venv | grep -q .; then
    git ls-files -- build .venv >&2
    die "generated paths under build/ or .venv/ are tracked by git"
fi

tracked_bad=$(git ls-files | grep -E \
    '(^|/)(__pycache__|\.pytest_cache|htmlcov)(/|$)|(^|/)\.coverage$|\.py[cod]$|\.log$|(^|/)third_party/limine/limine(\.exe)?$' \
    || true)
if [ -n "$tracked_bad" ]; then
    printf '%s\n' "$tracked_bad" >&2
    die "generated/cache files are tracked by git"
fi
echo "no generated artifacts or caches tracked"

step "check for lingering QEMU processes using onyx.iso"
# Match only QEMU processes referencing the BAREMETAL: ONYX ISO; never kill anything.
leftovers=$(ps -eo pid=,args= 2>/dev/null | grep -E '[q]emu-system-x86_64.*onyx\.iso' || true)
if [ -n "$leftovers" ]; then
    printf '%s\n' "$leftovers" >&2
    die "QEMU process(es) still using an BAREMETAL: ONYX ISO; verify harness cleanup (not killing automatically)"
fi

STEP=done
printf '\n========================================\n'
printf 'BAREMETAL: ONYX verification: PASS\n'
printf '  clean build + ISO:          OK\n'
printf '  serial boot check:          OK\n'
printf '  exception selftests:        OK (%s)\n' "$SELFTEST_TARGET"
printf '  unit tests:                 OK\n'
printf '  real-QEMU integration:      OK\n'
printf '  tracked-file hygiene:       OK\n'
printf '  no lingering BAREMETAL: ONYX QEMU: OK\n'
printf '========================================\n'
