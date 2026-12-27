#!/bin/sh
# Create a raw hybrid BIOS/UEFI USB/disk image from the ONYX ISO.
#
# make_iso.sh builds an isohybrid ISO: protective/hybrid MBR, Limine BIOS stage
# installed onto the image, and an El Torito UEFI boot entry. Writing that image
# byte-for-byte to a USB device or raw disk preserves both boot paths, so this
# script validates the hybrid MBR and copies the ISO to build/onyx-usb.img.
#
# Limitations: this produces and checks an image only. It does not touch block
# devices and does not claim physical-hardware boot testing; validate on real
# hardware with `dd if=build/onyx-usb.img of=/dev/sdX bs=4M conv=fsync` after
# checking the target device (or boot the ISO from QEMU via make run-serial /
# make run-serial-uefi).
set -eu

die() {
    echo "make_usb.sh: $*" >&2
    exit 1
}

ISO=${ISO:-build/onyx.iso}
USB_IMG=${USB_IMG:-build/onyx-usb.img}

case "$USB_IMG" in
    build/*) ;;
    *) die "refusing to write image outside build/: $USB_IMG" ;;
esac
case "/$USB_IMG/" in
    */../*) die "refusing image path containing '..': $USB_IMG" ;;
esac

[ -f "$ISO" ] || die "missing ISO: $ISO (run 'make iso' first)"
[ ! -L build ] || die "refusing symlinked build directory: build"

BUILD_ROOT="$(pwd -P)/build"
OUT_DIR=$(dirname "$USB_IMG")
mkdir -p "$OUT_DIR"
OUT_PARENT=$(CDPATH= cd -- "$OUT_DIR" && pwd -P) || die "cannot resolve image directory: $OUT_DIR"
case "$OUT_PARENT/" in
    "$BUILD_ROOT/"*) ;;
    *) die "refusing unsafe image path outside build/: $USB_IMG" ;;
esac
USB_IMG="$OUT_PARENT/$(basename "$USB_IMG")"

SIZE=$(wc -c < "$ISO" | tr -d ' ')
if [ "$SIZE" -lt 1024 ]; then
    die "ISO too small to be a hybrid boot image: $ISO ($SIZE bytes)"
fi

SIG=$(od -An -tx1 -j510 -N2 "$ISO" | tr -d ' \n')
if [ "$SIG" != "55aa" ]; then
    die "ISO lacks an MBR boot signature (0x55AA at offset 510): $ISO"
fi

ENTRIES=$(od -v -An -tx1 -j446 -N64 "$ISO" | tr -d ' \n')
case "$ENTRIES" in
    *[!0]*) ;;
    *) die "ISO has an empty protective/hybrid MBR partition table: $ISO" ;;
esac

TMP="$USB_IMG.tmp.$$"
rm -f "$TMP"
trap 'rm -f "$TMP"' EXIT INT TERM HUP
cp "$ISO" "$TMP"
mv "$TMP" "$USB_IMG"
trap - EXIT INT TERM HUP

printf 'USB image ready: %s (%s bytes)\n' "$USB_IMG" "$SIZE"
printf 'Write with: dd if=%s of=/dev/sdX bs=4M conv=fsync status=progress\n' "$USB_IMG"
