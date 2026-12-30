#!/bin/sh
# BAREMETAL: ONYX end-to-end verification.
#
# Runs from anywhere: resolves the repository root from this script's path.
# Intended to be invoked via `make verify` (wired by the lead in the Makefile).
#
# Steps:
#   1. preflight required Makefile targets + POSIX shell syntax (sh -n)
#   2. make clean          (removes build/ only; never .venv or third_party)
#   3. make iso            (and check build/onyx.iso)
#   4. make run-serial     (bounded TCG QEMU serial boot check; check markers)
#   5. make usb            (raw hybrid BIOS/UEFI image + compare with ISO)
#   6. optional KVM smoke  (make run-serial-kvm only when scripts/check_kvm.sh
#                           reports KVM usable; otherwise prints why it skipped)
#   7. optional UEFI check (make run-serial-uefi only when OVMF is installed)
#   8. selftests           (`make selftest`, or `make run-selftest` if that is
#                           the target name the Makefile provides)
#   9. make test           (unit tests, no QEMU)
#  10. make test-integration (real-QEMU live tests)
#  11. tracked-file hygiene (no generated artifacts tracked by git)
#  12. no lingering QEMU process using onyx.iso / onyx-usb.img (report/fail, never kill)
#
# It never counts a skipped/missing test target as success: required targets
# must exist, and each `make` step must exit zero. KVM and UEFI smoke steps are
# optional only when the host lacks KVM/OVMF; when available they must pass.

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

require_markers() {
    log=$1
    shift
    [ -f "$log" ] || die "missing serial log: $log"
    for marker in "$@"; do
        grep -qF -- "$marker" "$log" || die "serial log $log is missing required marker: $marker"
    done
}

step "preflight: Makefile targets"
for target in clean iso usb run-serial run-serial-kvm run-serial-uefi \
    run-debug-kvm debug-kvm test test-integration; do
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

[ -x .venv/bin/python ] || die "missing executable .venv/bin/python; create .venv and install requirements-dev.txt first"

step "POSIX shell syntax check (sh -n scripts/*.sh)"
for script in scripts/*.sh; do
    sh -n "$script" || die "POSIX shell syntax error in $script"
done
echo "shell syntax OK"

step "clean build outputs (make clean)"
make clean
# The Limine host tool is ignored and must be rebuilt from the verified sources.
rm -f -- third_party/limine/limine third_party/limine/limine.exe third_party/limine/*.o

step "build ISO (make iso)"
make iso
[ -f build/onyx.iso ] || die "make iso succeeded but build/onyx.iso is missing"

step "serial boot check (make run-serial)"
make run-serial
[ -f build/logs/serial.log ] || die "serial log build/logs/serial.log is missing"
require_markers build/logs/serial.log \
    "BAREMETAL: ONYX serial boot OK" \
    "Paging enabled" \
    "timer IRQ ok" \
    "VFS files:" \
    "ring3: init complete, status=42" \
    "workload started" \
    "syscall: stat OK" \
    "syscall: mkdir OK" \
    "syscall: unlink OK" \
    "syscall: rmdir OK" \
    "syscall: getdents OK" \
    "klog: ring ready"

step "raw USB/disk image (make usb)"
make usb
[ -s build/onyx-usb.img ] || die "make usb succeeded but build/onyx-usb.img is missing or empty"
cmp -s build/onyx.iso build/onyx-usb.img || die "build/onyx-usb.img does not match build/onyx.iso"
echo "USB image OK (build/onyx-usb.img)"

if sh scripts/check_kvm.sh >/dev/null 2>&1; then
    step "KVM serial boot check (make run-serial-kvm)"
    make run-serial-kvm
    require_markers build/logs/serial-kvm.log \
        "BAREMETAL: ONYX serial boot OK" \
        "Paging enabled" \
        "timer IRQ ok" \
        "VFS files:" \
        "ring3: init complete, status=42" \
        "workload started" \
        "syscall: stat OK" \
        "syscall: mkdir OK" \
        "syscall: unlink OK" \
        "syscall: rmdir OK" \
        "syscall: getdents OK" \
        "klog: ring ready"
    KVM_RESULT="OK (make run-serial-kvm)"
else
    kvm_reason=$(sh scripts/check_kvm.sh 2>&1 || true)
    step "KVM serial boot check (skipped: KVM unavailable)"
    printf '%s\n' "$kvm_reason"
    KVM_RESULT="SKIPPED (KVM unavailable)"
fi

if [ -n "${ONYX_OVMF_FIRMWARE:-}" ] || [ -n "${ONYX_OVMF_CODE:-}" ] || [ -n "${ONYX_OVMF_VARS:-}" ]; then
    firmware=$(sh scripts/find_ovmf.sh) || die "explicit OVMF override is invalid (see find_ovmf.sh error above)"
    step "UEFI serial boot check (make run-serial-uefi)"
    printf 'OVMF firmware: %s\n' "$firmware"
    make run-serial-uefi
    require_markers build/logs/serial-uefi.log \
        "BAREMETAL: ONYX serial boot OK" \
        "Paging enabled" \
        "timer IRQ ok" \
        "VFS files:" \
        "ring3: init complete, status=42" \
        "workload started" \
        "syscall: stat OK" \
        "syscall: mkdir OK" \
        "syscall: unlink OK" \
        "syscall: rmdir OK" \
        "syscall: getdents OK" \
        "klog: ring ready"
    UEFI_RESULT="OK (make run-serial-uefi)"
elif firmware=$(sh scripts/find_ovmf.sh 2>/dev/null); then
    step "UEFI serial boot check (make run-serial-uefi)"
    printf 'OVMF firmware: %s\n' "$firmware"
    make run-serial-uefi
    require_markers build/logs/serial-uefi.log \
        "BAREMETAL: ONYX serial boot OK" \
        "Paging enabled" \
        "timer IRQ ok" \
        "VFS files:" \
        "ring3: init complete, status=42" \
        "workload started" \
        "syscall: stat OK" \
        "syscall: mkdir OK" \
        "syscall: unlink OK" \
        "syscall: rmdir OK" \
        "syscall: getdents OK" \
        "klog: ring ready"
    UEFI_RESULT="OK (make run-serial-uefi)"
else
    step "UEFI serial boot check (skipped: OVMF firmware not found)"
    UEFI_RESULT="SKIPPED (OVMF firmware not found)"
fi

step "exception selftests (make $SELFTEST_TARGET)"
make "$SELFTEST_TARGET"

step "unit tests (make test)"
make test

step "E2E tests (make test-e2e)"
make test-e2e

step "static checks (make static)"
make static

step "real-QEMU integration tests (make test-integration)"
make test-integration

step "tracked-file hygiene"
command -v git >/dev/null 2>&1 || die "git not found; cannot check repository hygiene"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "not a git work tree; cannot check repository hygiene"

tracked=$(git ls-files) || die "git ls-files failed; cannot check repository hygiene"
if printf '%s\n' "$tracked" | grep -E '^(build|\.venv)(/|$)' >/dev/null; then
    printf '%s\n' "$tracked" | grep -E '^(build|\.venv)(/|$)' >&2
    die "generated paths under build/ or .venv/ are tracked by git"
fi

tracked_bad=$(printf '%s\n' "$tracked" | grep -E \
    '(^|/)(__pycache__|\.pytest_cache|\.hypothesis|htmlcov|dist|\.ruff_cache|\.mypy_cache|node_modules|out|\.remotion|video-assets|video_assets)(/|$)|\.egg-info(/|$)|\.egg-link$|(^|/)\.coverage$|(^|/)coverage\.xml$|\.py[cod]$|\.log$|(^|/)third_party/limine/(limine(\.exe)?|.*\.o)$' \
    || true)
if [ -n "$tracked_bad" ]; then
    printf '%s\n' "$tracked_bad" >&2
    die "generated/cache files are tracked by git"
fi
echo "no generated artifacts or caches tracked"

step "check for lingering QEMU processes using onyx.iso or onyx-usb.img"
# Match only QEMU processes referencing BAREMETAL: ONYX boot images; never kill anything.
command -v ps >/dev/null 2>&1 || die "ps not found; cannot check for lingering QEMU processes"
ps_out=$(ps -eo pid=,args=) || die "ps failed; cannot check for lingering QEMU processes"
leftovers=$(printf '%s\n' "$ps_out" | grep -E '[q]emu-system-x86_64.*(onyx\.iso|onyx-usb\.img)' || true)
if [ -n "$leftovers" ]; then
    printf '%s\n' "$leftovers" >&2
    die "QEMU process(es) still using a BAREMETAL: ONYX boot image; verify harness cleanup (not killing automatically)"
fi

STEP=done
printf '\n========================================\n'
printf 'BAREMETAL: ONYX verification: PASS\n'
printf '  clean build + ISO:          OK\n'
printf '  serial boot check:          OK\n'
printf '  raw USB/disk image:         OK (build/onyx-usb.img)\n'
printf '  KVM smoke check:            %s\n' "$KVM_RESULT"
printf '  UEFI smoke check:           %s\n' "$UEFI_RESULT"
printf '  exception selftests:        OK (%s)\n' "$SELFTEST_TARGET"
printf '  unit tests:                 OK\n'
printf '  real-QEMU integration:      OK\n'
printf '  tracked-file hygiene:       OK\n'
printf '  no lingering BAREMETAL: ONYX QEMU: OK\n'
printf '========================================\n'
