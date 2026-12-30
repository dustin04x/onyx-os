/* BAREMETAL: ONYX physical buddy allocator and slab/size-class kmalloc. */
#ifndef ONYX_ALLOC_H
#define ONYX_ALLOC_H

#include <stddef.h>
#include <stdint.h>

#define BUDDY_MAX_ORDER 10 /* 2^10 * 4 KB = 4 MiB */

struct bootinfo;

struct alloc_stats {
    uint64_t total_pages;
    uint64_t free_pages;
    uint64_t slab_pages;
};

/* Initialize the physical buddy allocator and slab caches from Limine memmap.
 * Computes *max_usable_end for HHDM mapping. */
void alloc_init(const struct bootinfo *info,
                uint64_t hhdm_offset,
                uint64_t kernel_phys_base,
                uint64_t kernel_phys_size,
                uint64_t *max_usable_end);

/* Allocate/free 2^order contiguous 4 KB physical pages (zeroed on alloc). */
uint64_t pages_alloc(unsigned int order);
void pages_free(uint64_t pa, unsigned int order);

/* Single 4 KB physical page wrappers. */
uint64_t page_alloc(void);
void page_free(uint64_t pa);

/* Kernel heap allocator (size-classed slabs <= 2048 B, buddy pages above). */
void *kmalloc(size_t size);
void kfree(void *p);

/* Query current allocator statistics. */
void alloc_get_stats(struct alloc_stats *out);

/* Run boot-time buddy + slab self-test. */
void alloc_selftest(void);

#endif /* ONYX_ALLOC_H */
