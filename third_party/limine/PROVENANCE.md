# Limine v12.12.0 vendored files

Source: Limine v12.12.0 binary release
(`https://github.com/limine-bootloader/limine/releases/download/v12.12.0/limine-binary.tar.gz`),
with the matching `limine.h` from the v12.12.0 source tree
(`limine-protocol/include/limine.h`, copied to `kernel/include/limine.h`).

Only the x86-64 BIOS/UEFI boot files and the host `bios-install` tool sources are
kept. Other architecture EFI binaries, PXE image and Windows tool directory from the
release were removed. `3RDPARTY.md` was removed; the upstream license is in `LICENSE`.

The host tool `third_party/limine/limine` is built from `limine.c` by `make iso` and
is ignored by git.

SHA-256 of vendored files:

| File | SHA-256 | Purpose |
|---|---|---|
| `BOOTX64.EFI` | `b44200c2eea9016fbe4df96b532a2f76dcd46401ea41c381cb9e9b965052b75c` | UEFI bootloader |
| `limine-bios.sys` | `b1bba82bcb9088ea9d0b6089598aaa0c5fff0f26b0820b9babeb50146b408e55` | BIOS bootloader/stage |
| `limine-bios-cd.bin` | `cea2d2852def3906591acdb0da22617ce9efc1cd3dca0a8f72dd14ab96366578` | BIOS El Torito boot image |
| `limine-uefi-cd.bin` | `ecd9199693cd27a5eb173100c87f45b93434d4ac6ee42d62f77b03b735c061b3` | UEFI El Torito boot image |
| `limine.c` | `516594e6076a9bd9f79b36e9dfb627b2b895eda83808d3e4a20314fa0efb2d67` | Host tools source |
| `limine-bios-hdd.h` | `2421c0c80f75f19a6f79bb35c271dbe0733a82558fc2229c4025ecccf25a8eb9` | Header included by `limine.c` |
| `Makefile` | `bf65c6e9e26c9ec7a0e07054ad3cf7206e394cc12871f438c8b8b0e088a57ae2` | Upstream build recipe |
| `LICENSE` | `f174b8ff78f6f8982a1fc992668f8486eb8cf598f6938923c22e9bb50f8338a8` | BSD-2-Clause license |
| `kernel/include/limine.h` | `bd2fa78d45353725952d7f9bd1fec17e3e19e4721af95f961d4d6b9285a1ffeb` | Limine protocol header (outside this directory) |
