#!/bin/sh
# Build the hybrid BIOS/UEFI IRONCORE ISO from the staged kernel and Limine files.
set -eu

BUILD_DIR=${BUILD_DIR:-build}
ISO=${ISO:-$BUILD_DIR/ironcore.iso}
KERNEL_ELF=${KERNEL_ELF:-$BUILD_DIR/kernel.elf}
LIMINE_DIR=${LIMINE_DIR:-third_party/limine}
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
