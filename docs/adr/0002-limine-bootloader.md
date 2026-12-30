# ADR-0002: Limine Bootloader

## Status
Accepted

## Context
The kernel needs a bootloader that supports both BIOS and UEFI, provides a standard boot protocol, and is actively maintained.

## Decision
Use Limine v12.12.0 as the bootloader. Boot via hybrid BIOS/UEFI ISO.

## Consequences
- Single bootloader supports both BIOS and UEFI boot paths
- Limine provides framebuffer, memory map, module loading, and paging setup
- Kernel receives a Limine base revision 6 boot protocol
- No NASM or mkisofs required; uses xorriso for ISO creation
- Limine rejects ELF if WA request sections are in a read-only segment
