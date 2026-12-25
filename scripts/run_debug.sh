#!/bin/sh
# Start the IRONCORE target under QEMU with a GDB stub, wait for the kernel
# workload marker, launch the debugger TUI, and always clean up QEMU on exit.
set -eu

ISO=${1:-build/ironcore.iso}
KERNEL_ELF=${2:-build/kernel.elf}
HOST=${3:-127.0.0.1}
PORT=${4:-1234}
SERIAL_LOG=${SERIAL_LOG:-build/logs/debug-serial.log}
PYTHON=${PYTHON:-.venv/bin/python}

die() {
    echo "run_debug.sh: $*" >&2
    exit 1
}

[ -f "$ISO" ] || die "missing ISO: $ISO (run 'make iso' first)"
[ -f "$KERNEL_ELF" ] || die "missing kernel ELF: $KERNEL_ELF"
command -v qemu-system-x86_64 >/dev/null 2>&1 || die "qemu-system-x86_64 not found"
[ -x "$PYTHON" ] || die "Python interpreter not found: $PYTHON (create .venv first)"

mkdir -p "$(dirname "$SERIAL_LOG")"
rm -f "$SERIAL_LOG"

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
    -accel tcg,thread=single \
    -serial "file:$SERIAL_LOG" \
    -gdb "tcp:$HOST:$PORT" >/dev/null 2>&1 &
qemu_pid=$!

attempts=0
while [ "$attempts" -lt 100 ]; do
    if [ -f "$SERIAL_LOG" ] && grep -qF "workload started" "$SERIAL_LOG"; then
        break
    fi
    if ! kill -0 "$qemu_pid" 2>/dev/null; then
        echo "run_debug.sh: QEMU exited before the workload started" >&2
        [ -f "$SERIAL_LOG" ] && cat "$SERIAL_LOG" >&2
        exit 1
    fi
    sleep 0.1
    attempts=$((attempts + 1))
done
if [ "$attempts" -ge 100 ]; then
    echo "run_debug.sh: timed out waiting for 'workload started' in $SERIAL_LOG" >&2
    exit 1
fi

PYTHONPATH=debugger "$PYTHON" -m ironcore_debugger --kernel "$KERNEL_ELF" --host "$HOST" --port "$PORT"
