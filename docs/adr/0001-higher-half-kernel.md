# ADR-0001: Higher-Half Kernel

## Status
Accepted

## Context
The kernel needs a virtual memory layout that separates kernel and user space. Options considered:
- Flat (identity-mapped) layout
- Higher-half layout (kernel in top half of address space)
- Split layout (kernel in middle)

## Decision
Use a higher-half kernel at `0xffffffff80000000` with a 2 MiB HHDM (Higher Half Direct Map) capped at 1 GiB.

## Consequences
- Kernel code and data live in the top 2 GiB of the 64-bit address space
- User space occupies the bottom half (0x0000000000000000 - 0x7fffffffffffffff)
- Simplifies pointer validation (kernel pointers are always high)
- HHDM provides direct access to all physical memory below 1 GiB
- Limine provides the initial paging setup; kernel takes over after boot
