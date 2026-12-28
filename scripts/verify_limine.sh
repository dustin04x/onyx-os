#!/bin/sh
# Verify the vendored Limine release files before executing or packaging them.
set -eu

LIMINE_DIR=${1:-third_party/limine}
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)

die() {
    echo "verify_limine.sh: $*" >&2
    exit 1
}

command -v sha256sum >/dev/null 2>&1 || die "sha256sum not found"

verify_hash() {
    file=$1
    expected=$2
    [ -f "$file" ] || die "missing required file: $file"
    output=$(sha256sum "$file") || die "could not hash $file"
    actual=${output%% *}
    if [ "$actual" != "$expected" ]; then
        die "hash mismatch for $file (expected $expected, got $actual)"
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
verify_hash "$REPO_ROOT/kernel/include/limine.h" bd2fa78d45353725952d7f9bd1fec17e3e19e4721af95f961d4d6b9285a1ffeb
