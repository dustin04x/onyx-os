/* BAREMETAL: ONYX 4-level paging and physical page allocator.
 *
 * paging_init() builds PML4/PDPT/PD/PT page tables using Limine's memmap +
 * HHDM, maps the kernel higher-half image (one 4 KB PT per 2 MiB window, so
 * images larger than 2 MiB use multiple page tables) and the direct physical
 * map (HHDM), then switches CR3 and stack via paging_enable (assembly) and
 * never returns.
 *
 * page_alloc()/page_free() manage 4 KB physical pages via a bump allocator
 * plus a free list over Limine usable memory.  Kernel page tables live in the
 * higher half and are modified through the HHDM window.
 */
#ifndef ONYX_PAGING_H
#define ONYX_PAGING_H

#include <stdint.h>
#include <stddef.h>

#include "alloc.h"

#define PAGE_SIZE_4K 4096ULL

/* Page table entry flag bits (shared with callers of paging_map_page). */
#define PAGE_PRESENT  (1ULL << 0)
#define PAGE_WRITE    (1ULL << 1)
#define PAGE_USER     (1ULL << 2)
#define PAGE_PWT      (1ULL << 3)
#define PAGE_PCD      (1ULL << 4)
#define PAGE_ACCESSED (1ULL << 5)
#define PAGE_DIRTY    (1ULL << 6)
#define PAGE_HUGE     (1ULL << 7)
#define PAGE_GLOBAL   (1ULL << 8)
#define PAGE_NX       (1ULL << 63)

struct bootinfo;

/* Initialize 4-level paging, switch to our own page tables and stack.
 * Never returns. */
void paging_init(const struct bootinfo *info) __attribute__((noreturn));

/* Map/unmap a single 4 KB page in the kernel page tables. Returns 0 on
 * success, -1 on failure (allocation failure or non-present on unmap). */
int paging_map_page(uint64_t va, uint64_t pa, uint64_t flags);
int paging_unmap_page(uint64_t va);

/* Translate a virtual address using the active kernel page tables. Returns 0
 * and writes *pa_out on success; -1 if unmapped. */
int paging_virt_to_phys(uint64_t va, uint64_t *pa_out);

/* Verify that [va, va+len) lies in user-accessible mapped pages; if write is
 * nonzero also require write permission at every level. Returns 0 if valid,
 * -1 otherwise. */
int paging_check_user_access(uint64_t va, size_t len, int write);

/* Physical address of the kernel PML4 (for CR3 switches). */
uint64_t paging_pml4_phys(void);

/* Physical address of the original kernel PML4 (never changes). */
uint64_t paging_kernel_pml4_phys(void);

/* Clone the kernel higher-half/HHDM mappings into a fresh PML4 and return
 * its physical address (a per-process address space). Returns 0 on failure. */
uint64_t paging_clone_kernel(void);

/* Deep-copy lower-half user pages from src_cr3 into a fresh address space
 * (for fork). Returns new CR3 physical address or 0 on failure. */
uint64_t paging_clone_user_space(uint64_t src_cr3);

/* Count mapped 4 KB user pages in cr3_pa (for OOM killer). */
uint64_t paging_count_user_pages(uint64_t cr3_pa);

/* Free a per-process address space created by paging_clone_kernel(): all
 * lower-half user leaf pages, their page-table pages, and the PML4 itself.
 * Higher-half kernel/HHDM entries are shared and are never touched. */
void paging_free_user_address_space(uint64_t cr3_pa);

void paging_activate(uint64_t cr3_pa);

/* Activate the given PML4 as the current address space (updates g_pml4 and
 * writes CR3). */

/* Nonzero when EFER.NXE was enabled during paging_init(). */
int paging_nx_enabled(void);

/* Post-boot W^X remap: tighten permissions per section. */
void paging_apply_wx(void);

/* Kernel virtual <-> physical helpers for low kernel mappings. */
uint64_t paging_hhdm_offset(void);

#endif /* ONYX_PAGING_H */
