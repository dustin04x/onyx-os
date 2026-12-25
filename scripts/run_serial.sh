#!/bin/sh
# Boot an BAREMETAL: ONYX ISO under QEMU for a bounded time, capture COM1 output to a
# log, print it, and succeed only if the required marker appears.
#
# Usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]
set -eu

ISO=${1:?usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]}
LOG=${2:?usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]}
MARKER=${3:?usage: run_serial.sh <iso> <log> <required-marker> [timeout-seconds]}
TIMEOUT=${4:-4}

# Validate TIMEOUT is a positive decimal integer (blocks option injection into
# `timeout` and the shell arithmetic test below).
case "$TIMEOUT" in
    ''|*[!0-9]*) echo "run_serial.sh: invalid timeout: $TIMEOUT (must be a positive integer)" >&2; exit 1 ;;
esac
if [ "$TIMEOUT" -lt 1 ]; then
    echo "run_serial.sh: invalid timeout: $TIMEOUT (must be a positive integer)" >&2
    exit 1
fi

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
rm -f "$LOG"

# QEMU is run in the foreground under `timeout`: timeout terminates it after
# the deadline (serial keeps logging because the kernel loops forever), and
# -k 1 sends SIGKILL if it somehow does not exit, so no QEMU remains.
set +e
timeout -k 1 "$TIMEOUT" qemu-system-x86_64 \
    -M q35 -m 128M -display none -monitor none -nic none \
    -no-reboot -boot d -cdrom "$ISO" \
    -accel tcg,thread=single -serial "file:$LOG" >/dev/null 2>&1
rc=$?
set -e

# 124 = timeout expired (expected: the kernel halts/loops forever).
# 137 = SIGKILL after timeout -k (also acceptable).
if [ "$rc" -ne 124 ] && [ "$rc" -ne 137 ] && [ "$rc" -ne 0 ]; then
    echo "run_serial.sh: QEMU failed unexpectedly (exit $rc)" >&2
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
