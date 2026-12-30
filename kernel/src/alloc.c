/* BAREMETAL: ONYX physical buddy allocator and slab/size-class kmalloc. */
#include "alloc.h"
#include "bootinfo.h"
#include "limine.h"
#include "mem.h"
#include "paging.h"
#include "process.h"
#include "serial.h"

#define PAGE_SIZE       PAGE_SIZE_4K
#define BUDDY_MAGIC     0x4255444459465245ULL /* "BUDDYFRE" */
#define SLAB_MAGIC      0x534C414250414745ULL /* "SLABPAGE" */
#define SLAB_NUM_CLASSES 7

#define META_MANAGED    (1U << 7)
#define META_ALLOCATED  (1U << 6)
#define META_SLAB       (1U << 5)
#define META_ORDER_MASK 0x0FU

struct buddy_node {
    uint64_t magic;
    uint64_t next_pa;
    uint64_t prev_pa;
};

struct slab_page {
    uint64_t magic;
    uint32_t class_idx;
    uint32_t in_use;
    uint32_t capacity;
    uint32_t reserved;
    uint64_t bitmap[2];
    struct slab_page *next;
    struct slab_page *prev;
    uint64_t pad;
};

_Static_assert(sizeof(struct slab_page) == 64, "slab_page header must be 64 B");

static const uint32_t g_slab_sizes[SLAB_NUM_CLASSES] = {
    32, 64, 128, 256, 512, 1024, 2048
};

static uint64_t g_hhdm;
static uint8_t *g_page_meta;
static uint64_t g_total_pfns;
static uint64_t g_free_lists[BUDDY_MAX_ORDER + 1];
static uint64_t g_total_pages;
static uint64_t g_free_pages;
static uint64_t g_slab_pages;
static struct slab_page *g_slab_partial[SLAB_NUM_CLASSES];
static struct slab_page *g_slab_full[SLAB_NUM_CLASSES];

static struct buddy_node *buddy_node_at(uint64_t pa)
{
    return (struct buddy_node *)(uintptr_t)(g_hhdm + pa);
}

static void buddy_list_push(unsigned int order, uint64_t pa)
{
    struct buddy_node *node = buddy_node_at(pa);
    uint64_t head = g_free_lists[order];

    node->magic = BUDDY_MAGIC;
    node->prev_pa = 0;
    node->next_pa = head;
    if (head != 0)
        buddy_node_at(head)->prev_pa = pa;
    g_free_lists[order] = pa;
}

static void buddy_list_remove(unsigned int order, uint64_t pa)
{
    struct buddy_node *node = buddy_node_at(pa);
    if (node->magic != BUDDY_MAGIC) {
        serial_write("ERROR: corrupt buddy free node\n");
        serial_halt_forever();
    }
    if (node->prev_pa != 0)
        buddy_node_at(node->prev_pa)->next_pa = node->next_pa;
    else
        g_free_lists[order] = node->next_pa;

    if (node->next_pa != 0)
        buddy_node_at(node->next_pa)->prev_pa = node->prev_pa;

    node->magic = 0;
    node->next_pa = 0;
    node->prev_pa = 0;
}

static void buddy_add_range(uint64_t base, uint64_t end)
{
    uint64_t pa = (base + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1);
    end &= ~(PAGE_SIZE - 1);

    while (pa < end) {
        uint64_t pfn = pa >> 12;
        if (pfn >= g_total_pfns)
            break;

        unsigned int order = BUDDY_MAX_ORDER;
        while (order > 0) {
            uint64_t block_bytes = PAGE_SIZE << order;
            if ((pa & (block_bytes - 1)) == 0 &&
                pa + block_bytes <= end &&
                ((pfn + (1ULL << order)) <= g_total_pfns))
                break;
            order--;
        }

        uint64_t pages = 1ULL << order;
        for (uint64_t i = 0; i < pages; i++)
            g_page_meta[pfn + i] = META_MANAGED;
        g_page_meta[pfn] = (uint8_t)(META_MANAGED | order);

        buddy_list_push(order, pa);
        g_total_pages += pages;
        g_free_pages += pages;
        pa += pages * PAGE_SIZE;
    }
}

void alloc_init(const struct bootinfo *info,
                uint64_t hhdm_offset,
                uint64_t kernel_phys_base,
                uint64_t kernel_phys_size,
                uint64_t *max_usable_end)
{
    if (!info->memmap_available || info->memmap_entries == 0) {
        serial_write("ERROR: no memmap for page allocator\n");
        serial_halt_forever();
    }
    if (kernel_phys_base > ~0ULL - kernel_phys_size) {
        serial_write("ERROR: kernel physical extent overflow\n");
        serial_halt_forever();
    }

    g_hhdm = hhdm_offset;
    memset(g_free_lists, 0, sizeof(g_free_lists));
    memset(g_slab_partial, 0, sizeof(g_slab_partial));
    memset(g_slab_full, 0, sizeof(g_slab_full));
    g_total_pages = 0;
    g_free_pages = 0;
    g_slab_pages = 0;

    uint64_t highest = kernel_phys_base + kernel_phys_size;
    uint64_t highest_usable = 0;

    for (uint64_t i = 0; i < info->memmap_region_count; i++) {
        struct limine_memmap_entry *entry = info->memmap_entries[i];
        if (!entry)
            continue;
        if (entry->base > ~0ULL - entry->length) {
            serial_write("ERROR: memmap entry overflow\n");
            serial_halt_forever();
        }
        uint64_t region_end = entry->base + entry->length;

        switch (entry->type) {
        case LIMINE_MEMMAP_USABLE:
        case LIMINE_MEMMAP_ACPI_RECLAIMABLE:
        case LIMINE_MEMMAP_ACPI_NVS:
        case LIMINE_MEMMAP_BOOTLOADER_RECLAIMABLE:
        case LIMINE_MEMMAP_EXECUTABLE_AND_MODULES:
        case LIMINE_MEMMAP_RESERVED_MAPPED:
            if (region_end > highest)
                highest = region_end;
            break;
        default:
            break;
        }
        if (entry->type == LIMINE_MEMMAP_USABLE && region_end > highest_usable)
            highest_usable = region_end;
    }

    if (info->modules_available && info->modules != 0) {
        for (uint64_t i = 0; i < info->module_count; i++) {
            const struct limine_file *mod = info->modules[i];
            if (!mod || mod->size == 0)
                continue;
            uint64_t addr = (uint64_t)(uintptr_t)mod->address;
            if (addr < info->hhdm_offset) {
                serial_write("ERROR: Limine module outside HHDM\n");
                serial_halt_forever();
            }
            uint64_t phys = addr - info->hhdm_offset;
            if (phys > ~0ULL - mod->size) {
                serial_write("ERROR: Limine module extent overflow\n");
                serial_halt_forever();
            }
            if (phys + mod->size > highest)
                highest = phys + mod->size;
        }
    }

    g_total_pfns = (highest_usable + PAGE_SIZE - 1) >> 12;
    if (g_total_pfns == 0) {
        serial_write("ERROR: no usable memory for page allocator\n");
        serial_halt_forever();
    }

    /* Place the 1-byte-per-page metadata array in the first usable region
     * large enough to hold it (excluding <1MB and the kernel image). */
    uint64_t meta_bytes = (g_total_pfns + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1);
    uint64_t meta_pa = 0;
    uint64_t kernel_end = kernel_phys_base + kernel_phys_size;

    for (uint64_t i = 0; i < info->memmap_region_count; i++) {
        struct limine_memmap_entry *entry = info->memmap_entries[i];
        if (!entry || entry->type != LIMINE_MEMMAP_USABLE)
            continue;
        uint64_t base = entry->base < 0x100000 ? 0x100000 : entry->base;
        uint64_t end = entry->base + entry->length;
        if (base < kernel_end && end > kernel_phys_base) {
            if (end <= kernel_end)
                continue;
            base = kernel_end;
        }
        base = (base + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1);
        if (end > base && (end - base) >= meta_bytes) {
            meta_pa = base;
            break;
        }
    }

    if (meta_pa == 0) {
        serial_write("ERROR: cannot place buddy metadata\n");
        serial_halt_forever();
    }

    g_page_meta = (uint8_t *)(uintptr_t)(g_hhdm + meta_pa);
    memset(g_page_meta, 0, meta_bytes);
    uint64_t meta_end = meta_pa + meta_bytes;

    for (uint64_t i = 0; i < info->memmap_region_count; i++) {
        struct limine_memmap_entry *entry = info->memmap_entries[i];
        if (!entry || entry->type != LIMINE_MEMMAP_USABLE)
            continue;
        uint64_t base = entry->base < 0x100000 ? 0x100000 : entry->base;
        uint64_t end = entry->base + entry->length;
        if (base >= end)
            continue;

        /* Exclude kernel image and metadata table from the buddy pool. */
        uint64_t segs[3][2] = { { base, end }, { 0, 0 }, { 0, 0 } };
        int seg_count = 1;

        uint64_t excl[2][2] = {
            { kernel_phys_base, kernel_end },
            { meta_pa, meta_end },
        };
        for (int e = 0; e < 2; e++) {
            uint64_t ex_lo = excl[e][0];
            uint64_t ex_hi = excl[e][1];
            int next_count = 0;
            uint64_t next_segs[3][2];
            for (int s = 0; s < seg_count; s++) {
                uint64_t lo = segs[s][0];
                uint64_t hi = segs[s][1];
                if (ex_hi <= lo || ex_lo >= hi) {
                    next_segs[next_count][0] = lo;
                    next_segs[next_count][1] = hi;
                    next_count++;
                } else {
                    if (lo < ex_lo) {
                        next_segs[next_count][0] = lo;
                        next_segs[next_count][1] = ex_lo;
                        next_count++;
                    }
                    if (ex_hi < hi) {
                        next_segs[next_count][0] = ex_hi;
                        next_segs[next_count][1] = hi;
                        next_count++;
                    }
                }
            }
            seg_count = next_count;
            for (int s = 0; s < seg_count; s++) {
                segs[s][0] = next_segs[s][0];
                segs[s][1] = next_segs[s][1];
            }
        }

        for (int s = 0; s < seg_count; s++)
            buddy_add_range(segs[s][0], segs[s][1]);
    }

    if (g_total_pages == 0) {
        serial_write("ERROR: buddy allocator has 0 free pages\n");
        serial_halt_forever();
    }

    *max_usable_end = highest;
}

uint64_t pages_alloc(unsigned int order)
{
    if (order > BUDDY_MAX_ORDER)
        return 0;

    unsigned int k = order;
    while (k <= BUDDY_MAX_ORDER && g_free_lists[k] == 0)
        k++;
    if (k > BUDDY_MAX_ORDER) {
        if (process_oom_kill() == 0) {
            k = order;
            while (k <= BUDDY_MAX_ORDER && g_free_lists[k] == 0)
                k++;
        }
        if (k > BUDDY_MAX_ORDER)
            return 0;
    }

    uint64_t pa = g_free_lists[k];
    buddy_list_remove(k, pa);

    while (k > order) {
        k--;
        uint64_t buddy_pa = pa + (PAGE_SIZE << k);
        uint64_t buddy_pfn = buddy_pa >> 12;
        g_page_meta[buddy_pfn] = (uint8_t)(META_MANAGED | k);
        buddy_list_push(k, buddy_pa);
    }

    uint64_t pfn = pa >> 12;
    uint64_t pages = 1ULL << order;
    for (uint64_t i = 0; i < pages; i++)
        g_page_meta[pfn + i] = (uint8_t)(META_MANAGED | META_ALLOCATED | order);

    g_free_pages -= pages;
    memset((void *)(uintptr_t)(g_hhdm + pa), 0, pages * PAGE_SIZE);
    return pa;
}

void pages_free(uint64_t pa, unsigned int order)
{
    if (pa == 0 || (pa & (PAGE_SIZE - 1)) != 0 || order > BUDDY_MAX_ORDER)
        return;

    uint64_t pfn = pa >> 12;
    if (pfn >= g_total_pfns)
        return;

    uint8_t meta = g_page_meta[pfn];
    if ((meta & (META_MANAGED | META_ALLOCATED | META_SLAB)) !=
        (META_MANAGED | META_ALLOCATED))
        return;
    if ((meta & META_ORDER_MASK) != order)
        return;

    uint64_t pages = 1ULL << order;
    for (uint64_t i = 0; i < pages; i++)
        g_page_meta[pfn + i] = META_MANAGED;
    g_free_pages += pages;

    while (order < BUDDY_MAX_ORDER) {
        uint64_t buddy_pfn = pfn ^ (1ULL << order);
        if (buddy_pfn + (1ULL << order) > g_total_pfns)
            break;
        uint8_t bmeta = g_page_meta[buddy_pfn];
        if ((bmeta & (META_MANAGED | META_ALLOCATED | META_SLAB)) != META_MANAGED)
            break;
        if ((bmeta & META_ORDER_MASK) != order)
            break;

        buddy_list_remove(order, buddy_pfn << 12);
        g_page_meta[buddy_pfn] = META_MANAGED;
        if (buddy_pfn < pfn)
            pfn = buddy_pfn;
        order++;
    }

    g_page_meta[pfn] = (uint8_t)(META_MANAGED | order);
    buddy_list_push(order, pfn << 12);
}

uint64_t page_alloc(void)
{
    return pages_alloc(0);
}

void page_free(uint64_t pa)
{
    pages_free(pa, 0);
}

static void slab_list_insert(struct slab_page **head, struct slab_page *slab)
{
    slab->prev = 0;
    slab->next = *head;
    if (*head)
        (*head)->prev = slab;
    *head = slab;
}

static void slab_list_remove(struct slab_page **head, struct slab_page *slab)
{
    if (slab->prev)
        slab->prev->next = slab->next;
    else
        *head = slab->next;
    if (slab->next)
        slab->next->prev = slab->prev;
    slab->next = 0;
    slab->prev = 0;
}

void *kmalloc(size_t size)
{
    if (size == 0)
        return 0;

    if (size > g_slab_sizes[SLAB_NUM_CLASSES - 1]) {
        uint64_t pages = (size + PAGE_SIZE - 1) / PAGE_SIZE;
        unsigned int order = 0;
        while (order <= BUDDY_MAX_ORDER && (1ULL << order) < pages)
            order++;
        if (order > BUDDY_MAX_ORDER)
            return 0;
        uint64_t pa = pages_alloc(order);
        if (pa == 0)
            return 0;
        return (void *)(uintptr_t)(g_hhdm + pa);
    }

    uint32_t class_idx = 0;
    while (g_slab_sizes[class_idx] < size)
        class_idx++;

    struct slab_page *slab = g_slab_partial[class_idx];
    if (!slab) {
        uint64_t pa = page_alloc();
        if (pa == 0)
            return 0;
        uint64_t pfn = pa >> 12;
        g_page_meta[pfn] |= META_SLAB;
        g_slab_pages++;

        slab = (struct slab_page *)(uintptr_t)(g_hhdm + pa);
        slab->magic = SLAB_MAGIC;
        slab->class_idx = class_idx;
        slab->in_use = 0;
        slab->capacity = (uint32_t)((PAGE_SIZE - sizeof(struct slab_page)) /
                                    g_slab_sizes[class_idx]);
        slab->bitmap[0] = 0;
        slab->bitmap[1] = 0;
        slab_list_insert(&g_slab_partial[class_idx], slab);
    }

    uint32_t idx = 0;
    for (; idx < slab->capacity; idx++) {
        uint64_t word = idx >> 6;
        uint64_t bit = 1ULL << (idx & 63U);
        if ((slab->bitmap[word] & bit) == 0) {
            slab->bitmap[word] |= bit;
            break;
        }
    }
    if (idx >= slab->capacity)
        return 0;

    slab->in_use++;
    if (slab->in_use == slab->capacity) {
        slab_list_remove(&g_slab_partial[class_idx], slab);
        slab_list_insert(&g_slab_full[class_idx], slab);
    }

    uint8_t *obj = (uint8_t *)slab + sizeof(struct slab_page) +
                   (size_t)idx * g_slab_sizes[class_idx];
    memset(obj, 0, g_slab_sizes[class_idx]);
    return obj;
}

void kfree(void *p)
{
    if (p == 0)
        return;

    uint64_t addr = (uint64_t)(uintptr_t)p;
    if (addr < g_hhdm)
        return;

    uint64_t pa = addr - g_hhdm;
    if ((addr & (PAGE_SIZE - 1)) == 0) {
        uint64_t pfn = pa >> 12;
        if (pfn >= g_total_pfns)
            return;
        uint8_t meta = g_page_meta[pfn];
        if ((meta & (META_MANAGED | META_ALLOCATED | META_SLAB)) !=
            (META_MANAGED | META_ALLOCATED))
            return;
        pages_free(pa, meta & META_ORDER_MASK);
        return;
    }

    struct slab_page *slab =
        (struct slab_page *)(uintptr_t)(addr & ~(PAGE_SIZE - 1));
    if (slab->magic != SLAB_MAGIC || slab->class_idx >= SLAB_NUM_CLASSES)
        return;

    uint32_t class_idx = slab->class_idx;
    uint32_t obj_size = g_slab_sizes[class_idx];
    uint64_t base = (uint64_t)(uintptr_t)slab + sizeof(struct slab_page);
    if (addr < base)
        return;

    uint64_t offset = addr - base;
    if ((offset % obj_size) != 0)
        return;
    uint32_t idx = (uint32_t)(offset / obj_size);
    if (idx >= slab->capacity)
        return;

    uint64_t word = idx >> 6;
    uint64_t bit = 1ULL << (idx & 63U);
    if ((slab->bitmap[word] & bit) == 0)
        return; /* Double free. */

    slab->bitmap[word] &= ~bit;
    uint32_t was_full = (slab->in_use == slab->capacity);
    slab->in_use--;

    if (was_full) {
        slab_list_remove(&g_slab_full[class_idx], slab);
        slab_list_insert(&g_slab_partial[class_idx], slab);
    }

    if (slab->in_use == 0) {
        slab_list_remove(&g_slab_partial[class_idx], slab);
        uint64_t slab_pa = (uint64_t)(uintptr_t)slab - g_hhdm;
        uint64_t pfn = slab_pa >> 12;
        slab->magic = 0;
        g_page_meta[pfn] &= (uint8_t)~META_SLAB;
        g_slab_pages--;
        page_free(slab_pa);
    }
}

void alloc_get_stats(struct alloc_stats *out)
{
    if (!out)
        return;
    out->total_pages = g_total_pages;
    out->free_pages = g_free_pages;
    out->slab_pages = g_slab_pages;
}

void alloc_selftest(void)
{
    struct alloc_stats before, after;
    alloc_get_stats(&before);

    /* 1. Buddy split + coalesce test (order 2 = 4 pages). */
    uint64_t p1 = pages_alloc(2);
    if (!p1) {
        serial_write("ERROR: buddy order-2 alloc failed\n");
        serial_halt_forever();
    }
    pages_free(p1, 2);
    pages_free(p1, 2); /* Double-free must be a no-op. */

    /* 2. Slab size-class test + double-free guard + full reclaim. */
    static const size_t sizes[SLAB_NUM_CLASSES] = {
        24, 48, 96, 200, 400, 900, 1800
    };
    void *ptrs[SLAB_NUM_CLASSES];
    for (int i = 0; i < SLAB_NUM_CLASSES; i++) {
        ptrs[i] = kmalloc(sizes[i]);
        if (!ptrs[i]) {
            serial_write("ERROR: slab kmalloc failed\n");
            serial_halt_forever();
        }
        memset(ptrs[i], 0xA5, sizes[i]);
    }
    for (int i = 0; i < SLAB_NUM_CLASSES; i++) {
        kfree(ptrs[i]);
        kfree(ptrs[i]); /* Double-free must be a no-op. */
    }

    /* 3. Large kmalloc (> 2048 B -> buddy order). */
    void *large = kmalloc(8192);
    if (!large || ((uint64_t)(uintptr_t)large & (PAGE_SIZE - 1)) != 0) {
        serial_write("ERROR: large kmalloc failed\n");
        serial_halt_forever();
    }
    kfree(large);

    alloc_get_stats(&after);
    if (after.free_pages != before.free_pages ||
        after.slab_pages != before.slab_pages) {
        serial_write("ERROR: allocator selftest leaked pages\n");
        serial_halt_forever();
    }
}
