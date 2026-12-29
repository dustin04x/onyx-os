#!/bin/sh
# Boot an BAREMETAL: ONYX ISO under QEMU for a bounded time, capture COM1 output to a
# log, print it, and succeed only if the required marker appears.
#
# Usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]
#
# Environment:
#   QEMU_ACCEL      QEMU -accel value (default: tcg,thread=single; kvm is
#                   validated up front and fails if KVM is unavailable)
#   ONYX_BOOT_MODE  bios (default) or uefi (uses OVMF firmware found by
#                   scripts/find_ovmf.sh; explicit override via ONYX_OVMF_*)
set -eu

ISO=${1:?usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]}
LOG=${2:?usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]}
MARKER=${3:?usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]}
TIMEOUT=${4:-8}
QEMU_ACCEL=${QEMU_ACCEL:-tcg,thread=single}
BOOT_MODE=${ONYX_BOOT_MODE:-bios}

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

# Validate TIMEOUT is a positive decimal integer (blocks option injection into
# `timeout` and the shell arithmetic test below).
case "$TIMEOUT" in
    ''|*[!0-9]*) echo "run_serial.sh: invalid timeout: $TIMEOUT (must be a positive integer)" >&2; exit 1 ;;
esac
if [ "$TIMEOUT" -lt 1 ]; then
    echo "run_serial.sh: invalid timeout: $TIMEOUT (must be a positive integer)" >&2
    exit 1
fi

case "$BOOT_MODE" in
    bios|uefi) ;;
    *) echo "run_serial.sh: invalid ONYX_BOOT_MODE: $BOOT_MODE (allowed: bios, uefi)" >&2; exit 1 ;;
esac
sh "$SCRIPT_DIR/qemu_accel.sh" "$QEMU_ACCEL" || exit 1

# Keep the serial log inside build/ so rm -f cannot remove an arbitrary file.
case "$LOG" in
    build/*) ;;
    *) echo "run_serial.sh: refusing to write log outside build/: $LOG" >&2; exit 1 ;;
esac
case "/$LOG/" in
    */../*) echo "run_serial.sh: refusing log path containing '..': $LOG" >&2; exit 1 ;;
esac

if [ -z "$MARKER" ]; then
    echo "run_serial.sh: missing required marker" >&2
    exit 1
fi

if [ ! -f "$ISO" ]; then
    echo "run_serial.sh: missing ISO: $ISO" >&2
    exit 1
fi
if ! command -v qemu-system-x86_64 >/dev/null 2>&1; then
    echo "run_serial.sh: qemu-system-x86_64 not found" >&2
    exit 1
fi

BUILD_ROOT="$(pwd -P)/build"
[ ! -L build ] || { echo "run_serial.sh: refusing symlinked build directory: build" >&2; exit 1; }
mkdir -p "$(dirname "$LOG")"
LOG_PARENT=$(CDPATH= cd -- "$(dirname "$LOG")" && pwd -P) || { echo "run_serial.sh: cannot resolve log directory: $(dirname "$LOG")" >&2; exit 1; }
case "$LOG_PARENT/" in
    "$BUILD_ROOT/"*) ;;
    *) echo "run_serial.sh: refusing unsafe log path outside build/: $LOG" >&2; exit 1 ;;
esac
LOG="$LOG_PARENT/$(basename "$LOG")"
QEMU_STDERR="$LOG.qemu-stderr.log"
QEMU_INT_LOG="$LOG.qemu-int.log"
rm -f "$LOG" "$QEMU_STDERR" "$QEMU_INT_LOG"

FW_MODE=
FW_PATH=
FW_CODE=
FW_VARS=
FW_VARS_COPY=
if [ "$BOOT_MODE" = uefi ]; then
    FW_SPEC=$(sh "$SCRIPT_DIR/find_ovmf.sh") || {
        echo "run_serial.sh: UEFI boot requested but OVMF firmware is unavailable (install 'ovmf', set ONYX_OVMF_FIRMWARE, or use BIOS boot via make run-serial)" >&2
        exit 1
    }
    FW_MODE=${FW_SPEC%% *}
    FW_REST=${FW_SPEC#* }
    case "$FW_MODE" in
        bios)
            FW_PATH=$FW_REST
            ;;
        pflash)
            FW_CODE=${FW_REST%% *}
            FW_VARS=${FW_REST#* }
            FW_VARS_COPY="$LOG_PARENT/ovmf-vars.fd"
            cp "$FW_VARS" "$FW_VARS_COPY" || {
                echo "run_serial.sh: cannot copy OVMF vars template: $FW_VARS" >&2
                exit 1
            }
            ;;
        *)
            echo "run_serial.sh: unexpected firmware specification from find_ovmf.sh: $FW_SPEC" >&2
            exit 1
            ;;
    esac
fi

# QEMU is run in the foreground under `timeout`: timeout terminates it after
# the deadline (serial keeps logging because the kernel loops forever), and
# -k 1 sends SIGKILL if it somehow does not exit, so no QEMU remains.
set +e
if [ "$BOOT_MODE" = uefi ]; then
    if [ "$FW_MODE" = bios ]; then
        timeout -k 1 "$TIMEOUT" qemu-system-x86_64 \
            -M q35 -m 128M -display none -monitor none -nic none \
            -no-reboot -boot d -cdrom "$ISO" -bios "$FW_PATH" \
            -accel "$QEMU_ACCEL" -serial "file:$LOG" \
            -d int -D "$QEMU_INT_LOG" >/dev/null 2>"$QEMU_STDERR"
    else
        timeout -k 1 "$TIMEOUT" qemu-system-x86_64 \
            -M q35 -m 128M -display none -monitor none -nic none \
            -no-reboot -boot d -cdrom "$ISO" \
            -drive "if=pflash,format=raw,readonly=on,file=$FW_CODE" \
            -drive "if=pflash,format=raw,file=$FW_VARS_COPY" \
            -accel "$QEMU_ACCEL" -serial "file:$LOG" \
            -d int -D "$QEMU_INT_LOG" >/dev/null 2>"$QEMU_STDERR"
    fi
    rc=$?
else
    timeout -k 1 "$TIMEOUT" qemu-system-x86_64 \
        -M q35 -m 128M -display none -monitor none -nic none \
        -no-reboot -boot d -cdrom "$ISO" \
        -accel "$QEMU_ACCEL" -serial "file:$LOG" \
        -d int -D "$QEMU_INT_LOG" >/dev/null 2>"$QEMU_STDERR"
    rc=$?
fi
set -e

# 124 = timeout expired (expected: the kernel halts/loops forever).
# 137 = SIGKILL after timeout -k (also acceptable).
if [ "$rc" -ne 124 ] && [ "$rc" -ne 137 ] && [ "$rc" -ne 0 ]; then
    echo "run_serial.sh: QEMU failed unexpectedly (exit $rc)" >&2
    [ -s "$QEMU_STDERR" ] && { echo "--- QEMU stderr ---" >&2; cat "$QEMU_STDERR" >&2; }
    [ -f "$LOG" ] && cat "$LOG"
    exit 1
fi

if [ ! -f "$LOG" ]; then
    echo "run_serial.sh: no serial log produced" >&2
    exit 1
fi
cat "$LOG"

if ! grep -qF -- "$MARKER" "$LOG"; then
    echo "run_serial.sh: missing required marker: $MARKER" >&2
    exit 1
fi
