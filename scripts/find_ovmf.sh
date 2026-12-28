#!/bin/sh
# Locate OVMF UEFI firmware for QEMU UEFI boot checks.
#
# Prints one line on success:
#   bios <combined-firmware-path>
#   pflash <code-path> <vars-path>
# Exits nonzero with an actionable message when no firmware is found.
#
# Explicit overrides (useful for tests or custom firmware installs):
#   ONYX_OVMF_FIRMWARE  combined OVMF image passed with QEMU -bios
#   ONYX_OVMF_CODE / ONYX_OVMF_VARS  split pflash code + varstore pair
set -eu

die() {
    echo "find_ovmf.sh: $*" >&2
    exit 1
}

validate_override_path() {
    name=$1
    value=$2
    case "$value" in
        *[[:space:]]*|*,*)
            die "$name path must not contain whitespace or commas: $value"
            ;;
    esac
}

if [ -n "${ONYX_OVMF_FIRMWARE:-}" ]; then
    validate_override_path ONYX_OVMF_FIRMWARE "$ONYX_OVMF_FIRMWARE"
    [ -f "$ONYX_OVMF_FIRMWARE" ] || die "ONYX_OVMF_FIRMWARE not found: $ONYX_OVMF_FIRMWARE"
    printf 'bios %s\n' "$ONYX_OVMF_FIRMWARE"
    exit 0
fi

if [ -n "${ONYX_OVMF_CODE:-}" ] || [ -n "${ONYX_OVMF_VARS:-}" ]; then
    if [ -z "${ONYX_OVMF_CODE:-}" ] || [ -z "${ONYX_OVMF_VARS:-}" ]; then
        die "set both ONYX_OVMF_CODE and ONYX_OVMF_VARS for split pflash firmware"
    fi
    validate_override_path ONYX_OVMF_CODE "$ONYX_OVMF_CODE"
    validate_override_path ONYX_OVMF_VARS "$ONYX_OVMF_VARS"
    [ -f "$ONYX_OVMF_CODE" ] || die "ONYX_OVMF_CODE not found: $ONYX_OVMF_CODE"
    [ -f "$ONYX_OVMF_VARS" ] || die "ONYX_OVMF_VARS not found: $ONYX_OVMF_VARS"
    printf 'pflash %s %s\n' "$ONYX_OVMF_CODE" "$ONYX_OVMF_VARS"
    exit 0
fi

for candidate in \
    /usr/share/ovmf/x64/OVMF.4m.fd \
    /usr/share/OVMF/OVMF.4m.fd \
    /usr/share/ovmf/OVMF.fd \
    /usr/share/OVMF/OVMF.fd \
    /usr/share/ovmf/x64/OVMF.fd \
    /usr/share/OVMF/x64/OVMF.fd \
    /usr/share/edk2/x64/OVMF.4m.fd
do
    if [ -f "$candidate" ]; then
        printf 'bios %s\n' "$candidate"
        exit 0
    fi
done

check_pair() {
    if [ -f "$1" ] && [ -f "$2" ]; then
        printf 'pflash %s %s\n' "$1" "$2"
        exit 0
    fi
}

check_pair /usr/share/OVMF/OVMF_CODE_4M.fd /usr/share/OVMF/OVMF_VARS_4M.fd
check_pair /usr/share/ovmf/x64/OVMF_CODE.4m.fd /usr/share/ovmf/x64/OVMF_VARS.4m.fd
check_pair /usr/share/OVMF/OVMF_CODE.fd /usr/share/OVMF/OVMF_VARS.fd
check_pair /usr/share/ovmf/OVMF_CODE.fd /usr/share/ovmf/OVMF_VARS.fd
check_pair /usr/share/edk2/x64/OVMF_CODE.4m.fd /usr/share/edk2/x64/OVMF_VARS.4m.fd

die "OVMF firmware not found (install the 'ovmf' package or set ONYX_OVMF_FIRMWARE=/path/to/OVMF.fd; BIOS boot via 'make run-serial' remains available)"
