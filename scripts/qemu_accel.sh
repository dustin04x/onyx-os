#!/bin/sh
# Validate an ONYX QEMU acceleration selection.
#
# Usage: qemu_accel.sh <accel>
#
# Defaults to "tcg,thread=single" in the calling scripts. Only a small allowlist
# is accepted so a bad QEMU_ACCEL value cannot inject extra QEMU options. An
# explicit "kvm" request is checked up front via check_kvm.sh and fails loudly
# when KVM is unavailable; it never silently falls back to TCG.
set -eu

if [ "$#" -ne 1 ]; then
    echo "usage: qemu_accel.sh <accel>" >&2
    exit 2
fi

ACCEL=$1
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

case "$ACCEL" in
    tcg|tcg,thread=single|tcg,thread=multi)
        ;;
    kvm)
        sh "$SCRIPT_DIR/check_kvm.sh" || exit 1
        ;;
    *)
        echo "qemu_accel.sh: unsupported QEMU_ACCEL '$ACCEL' (allowed: tcg, tcg,thread=single, tcg,thread=multi, kvm)" >&2
        exit 1
        ;;
esac
