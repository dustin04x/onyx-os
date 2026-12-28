#!/bin/sh
# Start the BAREMETAL: ONYX target under QEMU with a GDB stub, wait for the kernel
# workload marker, launch the debugger TUI, and always clean up QEMU on exit.
set -eu

ISO=${1:-build/onyx.iso}
KERNEL_ELF=${2:-build/kernel.elf}
HOST=${3:-127.0.0.1}
PORT=${4:-1234}
SERIAL_LOG=${SERIAL_LOG:-build/logs/debug-serial.log}
PYTHON=${PYTHON:-.venv/bin/python}
QEMU_ACCEL=${QEMU_ACCEL:-tcg,thread=single}
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

die() {
    echo "run_debug.sh: $*" >&2
    exit 1
}

sh "$SCRIPT_DIR/qemu_accel.sh" "$QEMU_ACCEL" || exit 1

[ -f "$ISO" ] || die "missing ISO: $ISO (run 'make iso' first)"
[ -f "$KERNEL_ELF" ] || die "missing kernel ELF: $KERNEL_ELF"
command -v qemu-system-x86_64 >/dev/null 2>&1 || die "qemu-system-x86_64 not found"
[ -x "$PYTHON" ] || die "Python interpreter not found: $PYTHON (create .venv first)"

# Validate the GDB stub port is a decimal integer in 1..65535.
case "$PORT" in
    ''|*[!0-9]*) die "invalid GDB port: $PORT (must be an integer 1-65535)" ;;
esac
if [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
    die "invalid GDB port: $PORT (must be an integer 1-65535)"
fi

# The QEMU GDB stub is unauthenticated. Only bind to loopback unless the user
# explicitly opts in with ONYX_ALLOW_REMOTE_GDB=1.
case "$HOST" in
    127.0.0.1|localhost|::1) ;;
    *)
        if [ "${ONYX_ALLOW_REMOTE_GDB:-0}" != "1" ]; then
            die "refusing to bind GDB stub to non-loopback host '$HOST' (set ONYX_ALLOW_REMOTE_GDB=1 to allow)"
        fi
        ;;
esac

# Validate the serial log path stays inside the repository build directory so
# rm -f below cannot remove an arbitrary file.
case "$SERIAL_LOG" in
    build/*) ;;
    *) die "refusing to write serial log outside build/: $SERIAL_LOG" ;;
esac
case "/$SERIAL_LOG/" in
    */../*) die "refusing serial log path containing '..': $SERIAL_LOG" ;;
esac

BUILD_ROOT="$(pwd -P)/build"
[ ! -L build ] || die "refusing symlinked build directory: build"
mkdir -p "$(dirname "$SERIAL_LOG")"
LOG_PARENT=$(CDPATH= cd -- "$(dirname "$SERIAL_LOG")" && pwd -P) || die "cannot resolve serial log directory: $(dirname "$SERIAL_LOG")"
case "$LOG_PARENT/" in
    "$BUILD_ROOT/"*) ;;
    *) die "refusing unsafe serial log path outside build/: $SERIAL_LOG" ;;
esac
SERIAL_LOG="$LOG_PARENT/$(basename "$SERIAL_LOG")"
QEMU_STDERR="$SERIAL_LOG.qemu-stderr.log"
rm -f "$SERIAL_LOG" "$QEMU_STDERR"

case "$HOST" in
    *:*) QEMU_GDB_HOST="[$HOST]" ;;
    *) QEMU_GDB_HOST="$HOST" ;;
esac

qemu_pid=
cleanup() {
    if [ -n "$qemu_pid" ] && kill -0 "$qemu_pid" 2>/dev/null; then
        kill "$qemu_pid" 2>/dev/null || true
        attempts=0
        while kill -0 "$qemu_pid" 2>/dev/null && [ "$attempts" -lt 20 ]; do
            sleep 0.1
            attempts=$((attempts + 1))
        done
        if kill -0 "$qemu_pid" 2>/dev/null; then
            kill -9 "$qemu_pid" 2>/dev/null || true
        fi
        wait "$qemu_pid" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM HUP

qemu-system-x86_64 \
    -M q35 -m 128M -display none -monitor none -nic none \
    -no-reboot -boot d -cdrom "$ISO" \
    -accel "$QEMU_ACCEL" \
    -serial "file:$SERIAL_LOG" \
    -gdb "tcp:$QEMU_GDB_HOST:$PORT" >/dev/null 2>"$QEMU_STDERR" &
qemu_pid=$!

attempts=0
while [ "$attempts" -lt 100 ]; do
    if [ -f "$SERIAL_LOG" ] && grep -qF -- "workload started" "$SERIAL_LOG"; then
        break
    fi
    if ! kill -0 "$qemu_pid" 2>/dev/null; then
        echo "run_debug.sh: QEMU exited before the workload started" >&2
        if [ -s "$QEMU_STDERR" ]; then
            echo "--- QEMU stderr ---" >&2
            cat "$QEMU_STDERR" >&2
        fi
        [ -f "$SERIAL_LOG" ] && cat "$SERIAL_LOG" >&2
        exit 1
    fi
    sleep 0.1
    attempts=$((attempts + 1))
done
if [ "$attempts" -ge 100 ]; then
    echo "run_debug.sh: timed out waiting for 'workload started' in $SERIAL_LOG" >&2
    if [ -s "$QEMU_STDERR" ]; then
        echo "--- QEMU stderr ---" >&2
        cat "$QEMU_STDERR" >&2
    fi
    exit 1
fi

PYTHONPATH=debugger "$PYTHON" -m baremetal_onyx --kernel "$KERNEL_ELF" --host "$HOST" --port "$PORT"
