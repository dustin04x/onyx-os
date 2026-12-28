#!/bin/sh
# Run the QEMU target for the two-terminal debugger workflow.
set -eu

ISO=${ISO:-build/onyx.iso}
HOST=${GDB_HOST:-127.0.0.1}
PORT=${GDB_PORT:-1234}
QEMU_ACCEL=${QEMU_ACCEL:-tcg,thread=single}
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

fail() {
    echo "run_qemu_debug.sh: $*" >&2
    exit 1
}

sh "$SCRIPT_DIR/qemu_accel.sh" "$QEMU_ACCEL" || exit 1

case "$PORT" in
    ''|*[!0-9]*) fail "invalid GDB port '$PORT' (must be 1-65535)" ;;
esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || fail "invalid GDB port '$PORT' (must be 1-65535)"

case "$HOST" in
    127.0.0.1|localhost|::1) ;;
    *)
        [ "${ONYX_ALLOW_REMOTE_GDB:-0}" = 1 ] ||
            fail "refusing non-loopback GDB bind '$HOST' (set ONYX_ALLOW_REMOTE_GDB=1 to allow)"
        ;;
esac

[ -f "$ISO" ] || fail "missing ISO: $ISO (run 'make iso' first)"
command -v qemu-system-x86_64 >/dev/null 2>&1 || fail "qemu-system-x86_64 not found"

case "$HOST" in
    *:*) QEMU_GDB_HOST="[$HOST]" ;;
    *) QEMU_GDB_HOST="$HOST" ;;
esac

exec qemu-system-x86_64 -M q35 -m 128M -display none -monitor none -nic none \
    -no-reboot -boot d -cdrom "$ISO" -accel "$QEMU_ACCEL" \
    -serial stdio -gdb "tcp:$QEMU_GDB_HOST:$PORT"
