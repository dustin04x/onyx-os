#!/bin/sh
# Probe whether QEMU KVM acceleration is usable on this host.
#
# Exit 0 only when /dev/kvm exists, is a readable/writable character device,
# and the CPU exposes Intel VT-x (vmx) or AMD-V (svm). Explicit KVM requests
# must fail rather than silently fall back to TCG.
#
# Test hook: KVM_DEVICE and KVM_CPUINFO may be overridden to point at fake
# paths in unit tests. Normal invocations use /dev/kvm and /proc/cpuinfo.
set -eu

KVM_DEVICE=${KVM_DEVICE:-/dev/kvm}
KVM_CPUINFO=${KVM_CPUINFO:-/proc/cpuinfo}

die() {
    echo "check_kvm.sh: $*" >&2
    exit 1
}

[ -e "$KVM_DEVICE" ] || die "KVM unavailable: $KVM_DEVICE not found (enable Intel VT-x/AMD-V in BIOS/UEFI, load kvm_intel/kvm_amd, or use default TCG via 'make run-serial' / QEMU_ACCEL=tcg,thread=single)"
[ -c "$KVM_DEVICE" ] || die "KVM unavailable: $KVM_DEVICE is not a character device (use default TCG via 'make run-serial' / QEMU_ACCEL=tcg,thread=single)"
if [ ! -r "$KVM_DEVICE" ] || [ ! -w "$KVM_DEVICE" ]; then
    die "KVM unavailable: $KVM_DEVICE is not readable/writable by the current user (add the user to the kvm group or fix permissions; use default TCG via 'make run-serial')"
fi
[ -r "$KVM_CPUINFO" ] || die "KVM unavailable: cannot read $KVM_CPUINFO to verify CPU virtualization support (use default TCG via 'make run-serial')"
if ! grep -Eq '^flags[[:space:]]*:.*[[:space:]](vmx|svm)([[:space:]]|$)' "$KVM_CPUINFO"; then
    die "KVM unavailable: CPU virtualization (vmx/svm) is not exposed in $KVM_CPUINFO (enable VT-x/AMD-V in BIOS/UEFI or nested virtualization; use default TCG via 'make run-serial')"
fi

exit 0
