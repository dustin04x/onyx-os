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
LIMINE_DIR=${LIMINE_DIR:-third_party/limine}
# The staging directory is deleted with rm -rf; keep it a safe relative path.
case "$BUILD_DIR" in
    ''|/*|.|*..*) echo "make_iso.sh: unsafe BUILD_DIR: $BUILD_DIR" >&2; exit 1 ;;
esac
STAGE="$BUILD_DIR/isodir"

for f in "$KERNEL_ELF" kernel/limine.conf \
    "$LIMINE_DIR/limine-bios.sys" "$LIMINE_DIR/limine-bios-cd.bin" \
    "$LIMINE_DIR/limine-uefi-cd.bin" "$LIMINE_DIR/BOOTX64.EFI" \
    "$LIMINE_DIR/limine"; do
    if [ ! -f "$f" ]; then
        echo "make_iso.sh: missing required file: $f" >&2
        exit 1
    fi
done

# Verify vendored Limine supply-chain integrity against pinned SHA-256 hashes
# recorded in third_party/limine/PROVENANCE.md.
command -v sha256sum >/dev/null 2>&1 || die "make_iso.sh: sha256sum not found"
verify_hash() {
    file=$1
    expected=$2
    actual=$(sha256sum "$file" | cut -d' ' -f1)
    if [ "$actual" != "$expected" ]; then
        echo "make_iso.sh: hash mismatch for $file" >&2
        echo "  expected: $expected" >&2
        echo "  actual:   $actual" >&2
        exit 1
    fi
}
verify_hash "$LIMINE_DIR/BOOTX64.EFI" b44200c2eea9016fbe4df96b532a2f76dcd46401ea41c381cb9e9b965052b75c
verify_hash "$LIMINE_DIR/limine-bios.sys" b1bba82bcb9088ea9d0b6089598aaa0c5fff0f26b0820b9babeb50146b408e55
verify_hash "$LIMINE_DIR/limine-bios-cd.bin" cea2d2852def3906591acdb0da22617ce9efc1cd3dca0a8f72dd14ab96366578
verify_hash "$LIMINE_DIR/limine-uefi-cd.bin" ecd9199693cd27a5eb173100c87f45b93434d4ac6ee42d62f77b03b735c061b3
verify_hash "$LIMINE_DIR/limine.c" 516594e6076a9bd9f79b36e9dfb627b2b895eda83808d3e4a20314fa0efb2d67
verify_hash "$LIMINE_DIR/limine-bios-hdd.h" 2421c0c80f75f19a6f79bb35c271dbe0733a82558fc2229c4025ecccf25a8eb9
verify_hash "$LIMINE_DIR/Makefile" bf65c6e9e26c9ec7a0e07054ad3cf7206e394cc12871f438c8b8b0e088a57ae2
verify_hash "$LIMINE_DIR/LICENSE" f174b8ff78f6f8982a1fc992668f8486eb8cf598f6938923c22e9bb50f8338a8

rm -rf "$STAGE"
mkdir -p "$STAGE/EFI/BOOT" "$(dirname "$ISO")"

cp "$KERNEL_ELF" "$STAGE/kernel.elf"
cp kernel/limine.conf "$STAGE/limine.conf"
cp "$LIMINE_DIR/limine-bios.sys" "$STAGE/limine-bios.sys"
cp "$LIMINE_DIR/limine-bios-cd.bin" "$STAGE/limine-bios-cd.bin"
cp "$LIMINE_DIR/limine-uefi-cd.bin" "$STAGE/limine-uefi-cd.bin"
cp "$LIMINE_DIR/BOOTX64.EFI" "$STAGE/EFI/BOOT/BOOTX64.EFI"

xorriso -as mkisofs -R -r -J \
    -b limine-bios-cd.bin -no-emul-boot -boot-load-size 4 -boot-info-table \
    -hfsplus -apm-block-size 2048 \
    --efi-boot limine-uefi-cd.bin -efi-boot-part --efi-boot-image \
    --protective-msdos-label \
    "$STAGE" -o "$ISO"

"$LIMINE_DIR/limine" bios-install "$ISO"
