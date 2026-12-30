#!/bin/sh
# Build the hybrid BIOS/UEFI BAREMETAL: ONYX ISO from the staged kernel and Limine files.
set -eu

die() {
    echo "make_iso.sh: $*" >&2
    exit 1
}

BUILD_DIR=${BUILD_DIR:-build}
ISO=${ISO:-$BUILD_DIR/onyx.iso}
KERNEL_ELF=${KERNEL_ELF:-$BUILD_DIR/kernel.elf}
USER_ELF=${USER_ELF:-$BUILD_DIR/user.elf}
SHELL_ELF=${SHELL_ELF:-$BUILD_DIR/shell.elf}
HELLO_TXT=${HELLO_TXT:-user/hello.txt}
LIMINE_DIR=${LIMINE_DIR:-third_party/limine}
# The staging directory is deleted with rm -rf; keep it a safe relative path.
case "$BUILD_DIR" in
    ''|/*|.|*..*) echo "make_iso.sh: unsafe BUILD_DIR: $BUILD_DIR" >&2; exit 1 ;;
esac

# Do not let a symlinked path component redirect the staging-directory removal
# outside this repository. Check existing components before mkdir, then verify
# the physical path after creation before deriving STAGE.
REPO_ROOT=$(pwd -P)
BUILD_COMPONENT=
BUILD_REMAINDER=$BUILD_DIR
while [ -n "$BUILD_REMAINDER" ]; do
    case "$BUILD_REMAINDER" in
        */*) COMPONENT=${BUILD_REMAINDER%%/*}; BUILD_REMAINDER=${BUILD_REMAINDER#*/} ;;
        *) COMPONENT=$BUILD_REMAINDER; BUILD_REMAINDER= ;;
    esac
    if [ -z "$COMPONENT" ]; then
        echo "make_iso.sh: unsafe BUILD_DIR: $BUILD_DIR" >&2
        exit 1
    fi
    if [ -n "$BUILD_COMPONENT" ]; then
        BUILD_COMPONENT="$BUILD_COMPONENT/$COMPONENT"
    else
        BUILD_COMPONENT=$COMPONENT
    fi
    if [ -L "$BUILD_COMPONENT" ]; then
        echo "make_iso.sh: refusing symlinked BUILD_DIR component: $BUILD_COMPONENT" >&2
        exit 1
    fi
done

mkdir -p "$BUILD_DIR"
BUILD_DIR=$(CDPATH= cd -P -- "$BUILD_DIR" && pwd -P)
case "$BUILD_DIR/" in
    "$REPO_ROOT/"*) ;;
    *) echo "make_iso.sh: refusing BUILD_DIR outside repository: $BUILD_DIR" >&2; exit 1 ;;
esac
STAGE="$BUILD_DIR/isodir"

for f in "$KERNEL_ELF" "$USER_ELF" "$SHELL_ELF" "$HELLO_TXT" kernel/limine.conf \
    "$LIMINE_DIR/limine-bios.sys" "$LIMINE_DIR/limine-bios-cd.bin" \
    "$LIMINE_DIR/limine-uefi-cd.bin" "$LIMINE_DIR/BOOTX64.EFI" \
    "$LIMINE_DIR/limine"; do
    if [ ! -f "$f" ]; then
        echo "make_iso.sh: missing required file: $f" >&2
        exit 1
    fi
done

# Verify vendored Limine before staging or packaging it. The Makefile target
# also runs this before invoking Limine's own build recipe.
sh scripts/verify_limine.sh "$LIMINE_DIR"

rm -rf "$STAGE"
mkdir -p -- "$STAGE/EFI/BOOT" "$(dirname -- "$ISO")"

cp -- "$KERNEL_ELF" "$STAGE/kernel.elf"
cp -- "$USER_ELF" "$STAGE/init.elf"
cp -- "$SHELL_ELF" "$STAGE/shell.elf"
cp -- "$HELLO_TXT" "$STAGE/hello.txt"
cp -- kernel/limine.conf "$STAGE/limine.conf"
cp -- "$LIMINE_DIR/limine-bios.sys" "$STAGE/limine-bios.sys"
cp -- "$LIMINE_DIR/limine-bios-cd.bin" "$STAGE/limine-bios-cd.bin"
cp -- "$LIMINE_DIR/limine-uefi-cd.bin" "$STAGE/limine-uefi-cd.bin"
cp -- "$LIMINE_DIR/BOOTX64.EFI" "$STAGE/EFI/BOOT/BOOTX64.EFI"

# Build and patch the BIOS boot record in a same-directory temporary file,
# then move it into place atomically so an interrupted/failed build cannot
# leave a fresh-looking partial ISO for make to treat as up to date.
ISO_TMP="$ISO.tmp.$$"
rm -f -- "$ISO_TMP"
trap 'rm -f -- "$ISO_TMP"' EXIT INT TERM HUP

xorriso -as mkisofs -R -r -J \
    -b limine-bios-cd.bin -no-emul-boot -boot-load-size 4 -boot-info-table \
    -hfsplus -apm-block-size 2048 \
    --efi-boot limine-uefi-cd.bin -efi-boot-part --efi-boot-image \
    --protective-msdos-label \
    "$STAGE" -o "$ISO_TMP"

"$LIMINE_DIR/limine" bios-install "$ISO_TMP"
mv -- "$ISO_TMP" "$ISO"
trap - EXIT INT TERM HUP
