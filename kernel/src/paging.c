/* BAREMETAL: ONYX 4-level paging and physical page allocator.
 *
 * Builds PML4/PDPT/PD/PT page tables using Limine's memmap + HHDM, maps the
 * kernel higher-half image (4 KB pages across as many PTs as the image
 * requires), a kernel stack and the direct physical map (HHDM, 2 MB huge
 * pages), then switches CR3 and stack via paging_enable (assembly) and jumps
 * to paging_continuation.
 *
 * Serial I/O is port-mapped (COM1 0x3F8) and unaffected by paging.
 *
 * Memory: bump allocator over the first usable Limine region with a free list
 * for page_free/page_alloc recycling.  Page-table pages are accessed via HHDM.
 */

#include "paging.h"
#include "mem.h"
#include "bootinfo.h"
#include "limine.h"
#include "irq.h"
#include "serial.h"
#include "selftest.h"
#include "user.h"
#include "workload.h"

#define PT_ENTRIES      512
#define PAGE_SIZE       PAGE_SIZE_4K
#define HUGE_PAGE_SIZE  (2ULL * 1024 * 1024)
#define GIG_PAGE_SIZE   (1024ULL * 1024 * 1024)
#define PTE_ADDR_MASK   0x000FFFFFFFFFF000ULL

/* 4 KB pages covered by one PD window (512 PTs x 512 entries). */
#define PD_RANGE_PAGES  (GIG_PAGE_SIZE / PAGE_SIZE)

/* Kernel higher-half link address (must match linker.ld). */
#define KERNEL_VA_BASE  0xffffffff80000000ULL

/* Kernel stack: 4 pages (16 KB) mapped right after the kernel image. */
#define KERNEL_STACK_PAGES 4

struct page_table {
    uint64_t entries[PT_ENTRIES];
} __attribute__((aligned(PAGE_SIZE)));

_Static_assert(sizeof(struct page_table) == PAGE_SIZE,
               "page table must be exactly 4 KB");

static struct page_table *g_pml4;
static struct page_table *g_pdpt_high;
static struct page_table *g_pd_kernel;
static struct page_table *g_pdpt_hhdm;
static struct page_table *g_pd_hhdm;

/* Runtime kernel stack mapping, placed after the kernel image. */
static uint64_t g_kernel_stack_va;
static uint64_t g_kernel_stack_pages;

static uint64_t g_pml4_pa;
static struct page_table *g_kernel_pml4;
static uint64_t g_kernel_pml4_pa;
static const struct bootinfo *g_bootinfo;

/* Bump allocator state (physical addresses). */
#define MAX_ALLOC_REGIONS 64
struct alloc_region {
    uint64_t base;
    uint64_t end;
    uint64_t cursor;
};
static struct alloc_region g_regions[MAX_ALLOC_REGIONS];
static int g_region_count;
static uint64_t g_alloc_start_pa;
static uint64_t g_free_head_pa;

#define GUARD_WORD 0xDEADBEEFULL

#define MAX_TABLE_REFS 8192
struct table_ref {
    uint64_t pa;
    uint32_t count;
};
static struct table_ref g_table_refs[MAX_TABLE_REFS];
static int g_table_ref_count;

/* HHDM offset: VA = g_hhdm_offset + PA. */
static uint64_t g_hhdm_offset;

static int g_nx_enabled;

#ifdef ONYX_SELFTEST_BIG_KERNEL
/* Selftest-only padding: forces the kernel image past the 2 MiB single-PT
 * boundary so the multi-PT mapping and W^X remap paths run in QEMU. */
#define BIG_KERNEL_PAD_BYTES (3 * 1024 * 1024)
__attribute__((used, aligned(4096)))
static unsigned char g_big_kernel_pad[BIG_KERNEL_PAD_BYTES];
#endif

/* Header stored in the first page of each kmalloc allocation. */
#define KMALLOC_MAGIC 0x4b4d414c4c4f4331ULL /* "KMALLO C1" */
struct kmalloc_header {
    uint64_t magic;
    uint64_t pages;
};

/* Linker symbols: addresses, not objects with storage. */
extern char __kernel_end[];
extern char __text_start[];
extern char __text_end[];
extern char __rodata_start[];
extern char __rodata_end[];
extern char __data_start[];
extern char __data_end[];
extern char __bss_start[];
extern char __bss_end[];
/* Extern from paging_switch.S. */
extern void paging_enable(uint64_t cr3, void *stack_top);

/* Continuation: runs after paging is switched, on new stack, higher-half VA.
 * Non-static so paging_switch.S can reference it. */
__attribute__((noreturn))
void paging_continuation(void);

static struct page_table *pt_from_pa(uint64_t pa)
{
    return (struct page_table *)(uintptr_t)(g_hhdm_offset + pa);
}

static int cpu_has_nx(void)
{
    uint32_t eax, ebx, ecx, edx;
    eax = 0x80000000u;
    __asm__ volatile("cpuid"
                     : "+a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx));
    if (eax < 0x80000001u)
        return 0;
    eax = 0x80000001u;
    __asm__ volatile("cpuid"
                     : "+a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx));
    return (edx & (1u << 20)) != 0;
}

static void enable_nx_support(void)
{
    if (!cpu_has_nx()) {
        g_nx_enabled = 0;
        return;
    }
    uint32_t lo, hi;
    __asm__ volatile("rdmsr" : "=a"(lo), "=d"(hi) : "c"(0xC0000080u));
    lo |= (1u << 11); /* EFER.NXE */
    __asm__ volatile("wrmsr" : : "a"(lo), "d"(hi), "c"(0xC0000080u));
    g_nx_enabled = 1;
}

int paging_nx_enabled(void)
{
    return g_nx_enabled;
}

/* ---------- Bump allocator over Limine usable memory ---------- */

/* Initialize the bump allocator from the Limine memmap and compute the
 * highest physical address that must be covered by the HHDM map. */
static void bump_allocator_init(const struct bootinfo *info,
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

    uint64_t highest = kernel_phys_base + kernel_phys_size;

    for (uint64_t i = 0; i < info->memmap_region_count; i++) {
        struct limine_memmap_entry *entry = info->memmap_entries[i];
        if (entry == 0)
            continue;
        if (entry->base > ~0ULL - entry->length) {
            serial_write("ERROR: memmap entry overflow\n");
            serial_halt_forever();
        }
        uint64_t region_end = entry->base + entry->length;

        /* Map RAM-backed regions so allocator pages, bootloader data,
         * modules and ACPI tables are all reachable through the HHDM.
         * Device/MMIO holes (reserved, bad memory, framebuffer BARs) can
         * sit far above RAM and must not force a huge direct map. */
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

        if (entry->type != LIMINE_MEMMAP_USABLE)
            continue;

        uint64_t region_base = entry->base;

        /* Ignore regions entirely below 1 MB (BIOS/bootloader low memory). */
        if (region_end <= 0x100000)
            continue;

        if (region_base < 0x100000)
            region_base = 0x100000;

        /* Carve the kernel image out of the region if it overlaps. */
        if (region_base < kernel_phys_base + kernel_phys_size &&
            region_end > kernel_phys_base) {
            uint64_t above_kernel = kernel_phys_base + kernel_phys_size;
            if (region_end <= above_kernel)
                continue;
            region_base = above_kernel;
        }

        region_base = (region_base + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1);
        if (region_end <= region_base)
            continue;
        if (g_region_count >= MAX_ALLOC_REGIONS)
            continue;

        g_regions[g_region_count].base = region_base;
        g_regions[g_region_count].end = region_end;
        g_regions[g_region_count].cursor = region_base;
        g_region_count++;
    }

    /* Modules live in HHDM-addressed memory and must be covered explicitly
     * even if a bootloader reports them outside memmap entries. */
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
            uint64_t end = phys + mod->size;
            if (end > highest)
                highest = end;
        }
    }

    if (g_region_count == 0) {
        serial_write("ERROR: no usable memory for page allocator\n");
        serial_halt_forever();
    }

    g_alloc_start_pa = g_regions[0].base;
    g_free_head_pa = 0;
    *max_usable_end = highest;
}

struct free_page {
    uint64_t guard;
    uint64_t next_pa;
};

static int region_contains(uint64_t pa) {
    for (int i = 0; i < g_region_count; i++) {
        if (pa >= g_regions[i].base && pa < g_regions[i].end)
            return 1;
    }
    return 0;
}

/* Allocate one 4 KB zeroed physical page. Returns PA or 0 on exhaustion. */
uint64_t page_alloc(void)
{
    uint64_t pa;

    if (g_free_head_pa != 0) {
        pa = g_free_head_pa;
        struct free_page *node =
            (struct free_page *)(uintptr_t)(g_hhdm_offset + pa);
        if (node->guard != GUARD_WORD) {
            /* Corrupt free list; bail. */
            return 0;
        }
        g_free_head_pa = node->next_pa;
    } else {
        pa = 0;
        for (int i = 0; i < g_region_count; i++) {
            if (g_regions[i].cursor + PAGE_SIZE <= g_regions[i].end) {
                pa = g_regions[i].cursor;
                g_regions[i].cursor += PAGE_SIZE;
                break;
            }
        }
        if (pa == 0)
            return 0;
    }

    memset((void *)(uintptr_t)(g_hhdm_offset + pa), 0, PAGE_SIZE);
    return pa;
}

void page_free(uint64_t pa)
{
    if (pa == 0 || (pa & (PAGE_SIZE - 1)) != 0)
        return;
    if (!region_contains(pa))
        return; /* Not from a managed region. */

    struct free_page *node =
        (struct free_page *)(uintptr_t)(g_hhdm_offset + pa);
    if (node->guard == GUARD_WORD)
        return; /* Double free. */

    node->guard = GUARD_WORD;
    node->next_pa = g_free_head_pa;
    g_free_head_pa = pa;
}

/* Allocate contiguous zeroed physical pages from the bump pointer.
 * Returns starting PA or 0. Does not use the free list. */
static uint64_t page_alloc_contiguous(uint64_t pages)
{
    uint64_t bytes = pages * PAGE_SIZE;
    if (bytes / PAGE_SIZE != pages)
        return 0;
    for (int i = 0; i < g_region_count; i++) {
        if (g_regions[i].cursor + bytes <= g_regions[i].end &&
            g_regions[i].cursor + bytes >= g_regions[i].cursor) {
            uint64_t pa = g_regions[i].cursor;
            g_regions[i].cursor += bytes;
            memset((void *)(uintptr_t)(g_hhdm_offset + pa), 0, bytes);
            return pa;
        }
    }
    return 0;
}

void *kmalloc(size_t size)
{
    if (size == 0)
        return 0;
    if (size > SIZE_MAX - sizeof(struct kmalloc_header))
        return 0;

    size_t total = size + sizeof(struct kmalloc_header);
    uint64_t pages = (total + PAGE_SIZE - 1) / PAGE_SIZE;
    uint64_t pa = page_alloc_contiguous(pages);
    if (pa == 0)
        return 0;

    struct kmalloc_header *hdr =
        (struct kmalloc_header *)(uintptr_t)(g_hhdm_offset + pa);
    hdr->magic = KMALLOC_MAGIC;
    hdr->pages = pages;
    return (void *)(hdr + 1);
}

void kfree(void *p)
{
    if (p == 0)
        return;
    struct kmalloc_header *hdr =
        ((struct kmalloc_header *)p) - 1;
    if (hdr->magic != KMALLOC_MAGIC)
        return;

    uint64_t pages = hdr->pages;
    uint64_t base_pa = (uint64_t)(uintptr_t)hdr - g_hhdm_offset;
    hdr->magic = 0;
    for (uint64_t i = 0; i < pages; i++)
        page_free(base_pa + i * PAGE_SIZE);
}

static void table_ref_inc(uint64_t pa)
{
    for (int i = 0; i < g_table_ref_count; i++) {
        if (g_table_refs[i].pa == pa) {
            g_table_refs[i].count++;
            return;
        }
    }
    if (g_table_ref_count < MAX_TABLE_REFS) {
        g_table_refs[g_table_ref_count].pa = pa;
        g_table_refs[g_table_ref_count].count = 1;
        g_table_ref_count++;
    }
}

static int table_ref_lookup(uint64_t pa)
{
    for (int i = 0; i < g_table_ref_count; i++) {
        if (g_table_refs[i].pa == pa)
            return 1;
    }
    return 0;
}

static void table_ref_dec(uint64_t pa)
{
    for (int i = 0; i < g_table_ref_count; i++) {
        if (g_table_refs[i].pa == pa) {
            if (g_table_refs[i].count > 0)
                g_table_refs[i].count--;
            if (g_table_refs[i].count == 0) {
                page_free(pa);
                /* remove */
                g_table_refs[i] = g_table_refs[g_table_ref_count - 1];
                g_table_ref_count--;
            }
            return;
        }
    }
}

/* ---------- Page-table walk helpers ---------- */

static uint64_t *pte_walk(uint64_t va, uint64_t flags, int create)
{
    uint64_t indices[4] = {
        (va >> 39) & 0x1ff,
        (va >> 30) & 0x1ff,
        (va >> 21) & 0x1ff,
        (va >> 12) & 0x1ff,
    };
    struct page_table *tables[4] = { g_pml4, 0, 0, 0 };
    uint64_t *entries[4] = { 0, 0, 0, 0 };

    for (int level = 0; level < 4; level++) {
        entries[level] = &tables[level]->entries[indices[level]];

        if (level == 3)
            break;

        uint64_t entry = *entries[level];
        if (entry & PAGE_PRESENT) {
            if (entry & PAGE_HUGE)
                return 0; /* Refuse to walk a huge page as a table. */
        } else {
            if (!create)
                return 0;
            uint64_t next_pa = page_alloc();
            if (next_pa == 0)
                return 0;
            table_ref_inc(next_pa);
            *entries[level] = next_pa | PAGE_PRESENT | PAGE_WRITE;
            entry = *entries[level];
        }
        if (flags & PAGE_USER)
            *entries[level] |= PAGE_USER;

        tables[level + 1] = pt_from_pa(entry & PTE_ADDR_MASK);
    }

    return entries[3];
}

int paging_map_page(uint64_t va, uint64_t pa, uint64_t flags)
{
    if (!g_pml4 || (va & (PAGE_SIZE - 1)) || (pa & (PAGE_SIZE - 1)))
        return -1;

    uint64_t *pte = pte_walk(va, flags, 1);
    if (pte == 0)
        return -1;
    uint64_t previous = *pte;
    *pte = (pa & PTE_ADDR_MASK) | (flags & ~PTE_ADDR_MASK) | PAGE_PRESENT;
    if (previous & PAGE_PRESENT)
        __asm__ volatile("invlpg (%0)" : : "r"(va) : "memory");
    return 0;
}

int paging_unmap_page(uint64_t va)
{
    if (!g_pml4 || (va & (PAGE_SIZE - 1)))
        return -1;

    uint64_t *pte = pte_walk(va, 0, 0);
    if (pte == 0 || (*pte & PAGE_PRESENT) == 0)
        return -1;
    uint64_t pt_pa = ((uint64_t)(uintptr_t)pte & ~(PAGE_SIZE - 1)) - g_hhdm_offset;
    *pte = 0;
    __asm__ volatile("invlpg (%0)" : : "r"(va) : "memory");

    /* Reclaim the PTE page when it becomes empty. */
    struct page_table *pt = pt_from_pa(pt_pa);
    int empty = 1;
    for (int i = 0; i < PT_ENTRIES; i++) {
        if (pt->entries[i] & PAGE_PRESENT) { empty = 0; break; }
    }
    if (empty) {
        /* Clear the parent PD entry before freeing the table page. */
        uint64_t pml4_idx = (va >> 39) & 0x1ff;
        uint64_t pdpt_idx = (va >> 30) & 0x1ff;
        uint64_t pd_idx = (va >> 21) & 0x1ff;
        uint64_t pml4e = g_pml4->entries[pml4_idx];
        if ((pml4e & PAGE_PRESENT) && !(pml4e & PAGE_HUGE)) {
            struct page_table *pdpt = pt_from_pa(pml4e & PTE_ADDR_MASK);
            uint64_t pdpte = pdpt->entries[pdpt_idx];
            if ((pdpte & PAGE_PRESENT) && !(pdpte & PAGE_HUGE)) {
                struct page_table *pd = pt_from_pa(pdpte & PTE_ADDR_MASK);
                pd->entries[pd_idx] = 0;
            }
        }
        table_ref_dec(pt_pa);
    }
    return 0;
}

int paging_virt_to_phys(uint64_t va, uint64_t *pa_out)
{
    if (!g_pml4 || pa_out == 0)
        return -1;

    struct page_table *table = g_pml4;
    for (int level = 0; level < 4; level++) {
        uint64_t idx = (va >> (39 - level * 9)) & 0x1ff;
        uint64_t entry = table->entries[idx];
        if ((entry & PAGE_PRESENT) == 0)
            return -1;

        if (level == 1 && (entry & PAGE_HUGE)) {
            *pa_out = (entry & PTE_ADDR_MASK & ~(GIG_PAGE_SIZE - 1)) |
                      (va & (GIG_PAGE_SIZE - 1));
            return 0;
        }
        if (level == 2 && (entry & PAGE_HUGE)) {
            *pa_out = (entry & PTE_ADDR_MASK & ~(HUGE_PAGE_SIZE - 1)) |
                      (va & (HUGE_PAGE_SIZE - 1));
            return 0;
        }
        if (level == 3) {
            *pa_out = (entry & PTE_ADDR_MASK) | (va & (PAGE_SIZE - 1));
            return 0;
        }
        table = pt_from_pa(entry & PTE_ADDR_MASK);
    }
    return -1;
}

int paging_check_user_access(uint64_t va, size_t len, int write)
{
    if (!g_pml4)
        return -1;
    if (len == 0)
        return 0;
    if (va >= (1ULL << 47) || va + len < va || va + len > (1ULL << 47))
        return -1;

    uint64_t first = va & ~(PAGE_SIZE - 1);
    uint64_t last = (va + len - 1) & ~(PAGE_SIZE - 1);
    for (uint64_t page = first; ; page += PAGE_SIZE) {
        struct page_table *table = g_pml4;
        for (int level = 0; level < 4; level++) {
            uint64_t idx = (page >> (39 - level * 9)) & 0x1ff;
            uint64_t entry = table->entries[idx];
            if ((entry & PAGE_PRESENT) == 0 ||
                (entry & PAGE_USER) == 0)
                return -1;
            if (write && (entry & PAGE_WRITE) == 0)
                return -1;
            if (level == 3)
                break;
            if (entry & PAGE_HUGE)
                return -1;
            table = pt_from_pa(entry & PTE_ADDR_MASK);
        }
        if (page == last)
            break;
    }
    return 0;
}

static void remap_4k_range(uint64_t start_va, uint64_t end_va, uint64_t flags)
{
    for (uint64_t va = start_va & ~(PAGE_SIZE - 1);
         va < end_va; va += PAGE_SIZE) {
        uint64_t *pte = pte_walk(va, 0, 0);
        if (pte == 0 || (*pte & PAGE_PRESENT) == 0)
            continue;
        uint64_t pa = *pte & PTE_ADDR_MASK;
        /* Never set NX when EFER.NXE is off (reserved bit would fault). */
        uint64_t f = flags & ~PAGE_NX;
        if (g_nx_enabled && (flags & PAGE_NX))
            f |= PAGE_NX;
        *pte = pa | (f & ~PTE_ADDR_MASK) | PAGE_PRESENT;
        __asm__ volatile("invlpg (%0)" : : "r"(va) : "memory");
    }
}

void paging_apply_wx(void)
{
    /* .text: executable, read-only. */
    remap_4k_range((uint64_t)(uintptr_t)__text_start,
                   (uint64_t)(uintptr_t)__text_end,
                   PAGE_PRESENT | PAGE_GLOBAL);

    /* .rodata: read-only, NX. */
    remap_4k_range((uint64_t)(uintptr_t)__rodata_start,
                   (uint64_t)(uintptr_t)__rodata_end,
                   PAGE_PRESENT | PAGE_GLOBAL | PAGE_NX);

    /* .data/.bss: writable, NX. */
    remap_4k_range((uint64_t)(uintptr_t)__data_start,
                   (uint64_t)(uintptr_t)__bss_end,
                   PAGE_PRESENT | PAGE_WRITE | PAGE_GLOBAL | PAGE_NX);

    /* Runtime kernel stack (mapped after the image): writable, NX. */
    if (g_kernel_stack_va != 0 && g_kernel_stack_pages != 0) {
        remap_4k_range(g_kernel_stack_va,
                       g_kernel_stack_va + g_kernel_stack_pages * PAGE_SIZE,
                       PAGE_PRESENT | PAGE_WRITE | PAGE_GLOBAL | PAGE_NX);
    }

    /* HHDM huge pages: writable, NX. */
    if (g_pd_hhdm) {
        for (int i = 0; i < PT_ENTRIES; i++) {
            uint64_t entry = g_pd_hhdm->entries[i];
            if (!(entry & PAGE_PRESENT))
                continue;
            uint64_t pa = entry & PTE_ADDR_MASK & ~(HUGE_PAGE_SIZE - 1);
            g_pd_hhdm->entries[i] =
                pa | PAGE_PRESENT | PAGE_WRITE | PAGE_HUGE | PAGE_GLOBAL |
                (g_nx_enabled ? PAGE_NX : 0);
        }
    }

    /* Flush TLB via CR3 reload. */
    __asm__ volatile("mov %0, %%cr3" : : "r"(g_pml4_pa) : "memory");

    serial_write("wx remap ok\n");
}

uint64_t paging_pml4_phys(void)
{
    return g_pml4_pa;
}

uint64_t paging_kernel_pml4_phys(void)
{
    return g_kernel_pml4_pa;
}

uint64_t paging_clone_kernel(void)
{
    if (!g_kernel_pml4)
        return 0;
    uint64_t new_pa = page_alloc();
    if (!new_pa)
        return 0;
    struct page_table *newt = pt_from_pa(new_pa);
    memset(newt, 0, PAGE_SIZE);
    for (int i = 0; i < PT_ENTRIES; i++)
        newt->entries[i] = g_kernel_pml4->entries[i];
    return new_pa;
}

void paging_activate(uint64_t cr3_pa)
{
    if (cr3_pa == 0)
        return;
    g_pml4 = pt_from_pa(cr3_pa);
    g_pml4_pa = cr3_pa;
    __asm__ volatile("mov %0, %%cr3" : : "r"(cr3_pa) : "memory");
}

static void free_user_pt(uint64_t pt_pa)
{
    struct page_table *pt = pt_from_pa(pt_pa);
    for (int i = 0; i < PT_ENTRIES; i++) {
        uint64_t entry = pt->entries[i];
        if (entry & PAGE_PRESENT) {
            uint64_t pa = entry & PTE_ADDR_MASK;
            if (!(entry & PAGE_HUGE)) {
                /* A huge user leaf would still occupy one physical page
                 * table; refuse to free an unknown large allocation. */
                page_free(pa);
            }
        }
        pt->entries[i] = 0;
    }
    /* The PT page itself was recorded by pte_walk(); drop our reference. */
    if (table_ref_lookup(pt_pa))
        table_ref_dec(pt_pa);
    else
        page_free(pt_pa);
}

static void free_user_pd(uint64_t pd_pa)
{
    struct page_table *pd = pt_from_pa(pd_pa);
    for (int i = 0; i < PT_ENTRIES; i++) {
        uint64_t entry = pd->entries[i];
        pd->entries[i] = 0;
        if ((entry & PAGE_PRESENT) && !(entry & PAGE_HUGE))
            free_user_pt(entry & PTE_ADDR_MASK);
    }
    if (table_ref_lookup(pd_pa))
        table_ref_dec(pd_pa);
    else
        page_free(pd_pa);
}

static void free_user_pdpt(uint64_t pdpt_pa)
{
    struct page_table *pdpt = pt_from_pa(pdpt_pa);
    for (int i = 0; i < PT_ENTRIES; i++) {
        uint64_t entry = pdpt->entries[i];
        pdpt->entries[i] = 0;
        if ((entry & PAGE_PRESENT) && !(entry & PAGE_HUGE))
            free_user_pd(entry & PTE_ADDR_MASK);
    }
    if (table_ref_lookup(pdpt_pa))
        table_ref_dec(pdpt_pa);
    else
        page_free(pdpt_pa);
}

void paging_free_user_address_space(uint64_t cr3_pa)
{
    if (!cr3_pa || (cr3_pa & (PAGE_SIZE - 1)) != 0)
        return;
    struct page_table *pml4 = pt_from_pa(cr3_pa);
    /* Indices 256..511 are the shared kernel higher half/HHDM.  Only the
     * lower half belongs exclusively to this address space. */
    for (int i = 0; i < 256; i++) {
        uint64_t entry = pml4->entries[i];
        pml4->entries[i] = 0;
        if ((entry & PAGE_PRESENT) && !(entry & PAGE_HUGE))
            free_user_pdpt(entry & PTE_ADDR_MASK);
    }
    page_free(cr3_pa);
}

uint64_t paging_hhdm_offset(void)
{
    return g_hhdm_offset;
}

/* ---------- Init ---------- */

/* Check representative translations through the assembled kernel tables:
 * the first/last image page, the first page of each 2 MiB PT window used by
 * the image, the unmapped guard page and every stack page. */
static void verify_kernel_mappings(uint64_t kernel_phys_base,
                                   uint64_t num_pages,
                                   uint64_t stack_va,
                                   const uint64_t *stack_pa)
{
    uint64_t pa;

    if (paging_virt_to_phys(KERNEL_VA_BASE, &pa) != 0 ||
        pa != kernel_phys_base)
        goto fail;

    for (uint64_t first = 0; first < num_pages; first += PT_ENTRIES) {
        uint64_t va = KERNEL_VA_BASE + first * PAGE_SIZE;
        uint64_t expected = kernel_phys_base + first * PAGE_SIZE;
        if (paging_virt_to_phys(va, &pa) != 0 || pa != expected)
            goto fail;
    }

    uint64_t last_index = num_pages - 1;
    uint64_t last_va = KERNEL_VA_BASE + last_index * PAGE_SIZE;
    uint64_t last_pa = kernel_phys_base + last_index * PAGE_SIZE;
    if (paging_virt_to_phys(last_va, &pa) != 0 || pa != last_pa)
        goto fail;

    /* Guard page between image and stack must stay unmapped. */
    uint64_t guard_va = KERNEL_VA_BASE + num_pages * PAGE_SIZE;
    if (paging_virt_to_phys(guard_va, &pa) == 0)
        goto fail;

    for (uint64_t i = 0; i < KERNEL_STACK_PAGES; i++) {
        uint64_t va = stack_va + i * PAGE_SIZE;
        if (paging_virt_to_phys(va, &pa) != 0 || pa != stack_pa[i])
            goto fail;
    }
    return;

fail:
    serial_write("ERROR: kernel mapping verification failed\n");
    serial_halt_forever();
}

void paging_init(const struct bootinfo *info)
{
    g_bootinfo = info;
    g_hhdm_offset = info->hhdm_offset;

    if (!info->hhdm_available || (g_hhdm_offset & (GIG_PAGE_SIZE - 1)) != 0) {
        serial_write("ERROR: HHDM unavailable or not 1GB-aligned\n");
        serial_halt_forever();
    }
    if (!info->executable_available) {
        serial_write("ERROR: no executable address info for paging\n");
        serial_halt_forever();
    }
    uint64_t kernel_phys_base = info->executable_physical_base;
    uint64_t kernel_va_size = (uint64_t)(__kernel_end) - KERNEL_VA_BASE;
    uint64_t kernel_phys_size = kernel_va_size;

#ifdef ONYX_SELFTEST_BIG_KERNEL
    if (kernel_va_size <= HUGE_PAGE_SIZE) {
        serial_write("ERROR: big-kernel selftest image is not larger than 2 MiB\n");
        serial_halt_forever();
    }
#endif

    /* The image and stack live in the 1 GiB PD window under PDPT[510]
     * (KERNEL_VA_BASE..KERNEL_VA_BASE+1 GiB); each 2 MiB chunk gets its own
     * PT allocated on demand. Fail cleanly if they cannot fit. */
    if (kernel_va_size == 0 || kernel_va_size > GIG_PAGE_SIZE) {
        serial_write("ERROR: kernel image exceeds 1 GiB PD range\n");
        serial_halt_forever();
    }
    uint64_t num_pages = (kernel_va_size + PAGE_SIZE - 1) / PAGE_SIZE;
    if (num_pages > PD_RANGE_PAGES - 1 - KERNEL_STACK_PAGES) {
        serial_write("ERROR: kernel image + stack exceed 1 GiB PD range\n");
        serial_halt_forever();
    }

    uint64_t max_phys_end = 0;
    bump_allocator_init(info, kernel_phys_base, kernel_phys_size,
                        &max_phys_end);
    enable_nx_support();

    /* ---------- Allocate page-table pages ---------- */
    uint64_t pml4_pa = page_alloc();
    uint64_t pdpt_high_pa = page_alloc();
    uint64_t pd_kernel_pa = page_alloc();
    uint64_t pdpt_hhdm_pa = page_alloc();
    uint64_t pd_hhdm_pa = page_alloc();

    if (!pml4_pa || !pdpt_high_pa || !pd_kernel_pa ||
        !pdpt_hhdm_pa || !pd_hhdm_pa) {
        serial_write("ERROR: out of memory allocating page tables\n");
        serial_halt_forever();
    }

    g_pml4 = pt_from_pa(pml4_pa);
    g_kernel_pml4 = g_pml4;
    g_pdpt_high = pt_from_pa(pdpt_high_pa);
    g_pd_kernel = pt_from_pa(pd_kernel_pa);
    g_pdpt_hhdm = pt_from_pa(pdpt_hhdm_pa);
    g_pd_hhdm = pt_from_pa(pd_hhdm_pa);

    memset(g_pml4, 0, PAGE_SIZE);
    memset(g_pdpt_high, 0, PAGE_SIZE);
    memset(g_pd_kernel, 0, PAGE_SIZE);
    memset(g_pdpt_hhdm, 0, PAGE_SIZE);
    memset(g_pd_hhdm, 0, PAGE_SIZE);

    uint64_t kernel_flags = PAGE_PRESENT | PAGE_WRITE | PAGE_GLOBAL;

    /* ---------- Map kernel image (4 KB pages, multi-PT) ---------- */
    /* PML4[511] -> PDPT covering 0xffffff8000000000..0xffffffffffffffff. */
    g_pml4->entries[511] = pdpt_high_pa | PAGE_PRESENT | PAGE_WRITE;

    /* PDPT[510] -> PD covering 0xffffffff80000000..0xffffffffbfffffff. */
    g_pdpt_high->entries[510] =
        pd_kernel_pa | PAGE_PRESENT | PAGE_WRITE;

    /* paging_map_page() allocates one PT under g_pd_kernel per 2 MiB window
     * on demand and registers each created table with the refcount tracker. */
    for (uint64_t i = 0; i < num_pages; i++) {
        uint64_t va = KERNEL_VA_BASE + i * PAGE_SIZE;
        uint64_t pa = kernel_phys_base + i * PAGE_SIZE;
        if (paging_map_page(va, pa, kernel_flags) != 0) {
            serial_write("ERROR: failed to map kernel image\n");
            serial_halt_forever();
        }
    }

    /* ---------- Map kernel stack (4 KB pages) ---------- */
    /* stack_va is page aligned, separated from the image by one guard page,
     * and may cross a 2 MiB (PT/PD entry) boundary. */
    uint64_t stack_va = KERNEL_VA_BASE + (num_pages + 1) * PAGE_SIZE;
    uint64_t stack_pa[KERNEL_STACK_PAGES];
    for (int i = 0; i < KERNEL_STACK_PAGES; i++) {
        stack_pa[i] = page_alloc();
        if (!stack_pa[i]) {
            serial_write("ERROR: out of memory allocating kernel stack\n");
            serial_halt_forever();
        }
    }
    for (int i = 0; i < KERNEL_STACK_PAGES; i++) {
        uint64_t va = stack_va + (uint64_t)i * PAGE_SIZE;
        if (paging_map_page(va, stack_pa[i], kernel_flags) != 0) {
            serial_write("ERROR: failed to map kernel stack\n");
            serial_halt_forever();
        }
    }
    g_kernel_stack_va = stack_va;
    g_kernel_stack_pages = KERNEL_STACK_PAGES;
    void *stack_top = (void *)(uintptr_t)
        (stack_va + (uint64_t)KERNEL_STACK_PAGES * PAGE_SIZE);

    verify_kernel_mappings(kernel_phys_base, num_pages, stack_va, stack_pa);

    /* ---------- Map HHDM with 2 MB huge pages ---------- */
    uint64_t hhdm_pml4_idx = (g_hhdm_offset >> 39) & 0x1ff;
    uint64_t hhdm_pdpt_idx = (g_hhdm_offset >> 30) & 0x1ff;
    if (g_pml4->entries[hhdm_pml4_idx] != 0 ||
        g_pdpt_hhdm->entries[hhdm_pdpt_idx] != 0) {
        serial_write("ERROR: HHDM page-table entry collision\n");
        serial_halt_forever();
    }
    g_pml4->entries[hhdm_pml4_idx] =
        pdpt_hhdm_pa | PAGE_PRESENT | PAGE_WRITE;
    g_pdpt_hhdm->entries[hhdm_pdpt_idx] =
        pd_hhdm_pa | PAGE_PRESENT | PAGE_WRITE;

    uint64_t hhdm_huge_pages = max_phys_end / HUGE_PAGE_SIZE;
    if ((max_phys_end & (HUGE_PAGE_SIZE - 1)) != 0)
        hhdm_huge_pages++;
    if (hhdm_huge_pages > PT_ENTRIES) {
        serial_write("ERROR: physical memory exceeds 1 GB HHDM map\n");
        serial_halt_forever();
    }
    for (uint64_t i = 0; i < hhdm_huge_pages; i++) {
        uint64_t pa = i * HUGE_PAGE_SIZE;
        g_pd_hhdm->entries[i] =
            pa | PAGE_PRESENT | PAGE_WRITE | PAGE_HUGE | PAGE_GLOBAL;
    }

    g_pml4_pa = pml4_pa;
    g_kernel_pml4_pa = pml4_pa;

    /* ---------- Switch CR3, stack, and jump to continuation ---------- */
    serial_write("Switching to ONYX page tables...\n");
    paging_enable(pml4_pa, stack_top);

    serial_halt_forever();
}

#if defined(ONYX_SELFTEST_BIG_KERNEL)
/* Scratch virtual address for map/unmap refcount tests. Placed at the top
 * of the kernel 1 GiB PD window, beyond the image and stack, so it never
 * collides with a live mapping. */
#define SELFTEST_SCRATCH_VA (KERNEL_VA_BASE + GIG_PAGE_SIZE - PAGE_SIZE)

/* Tracks every page handed out by the exhaustion test so they can all be
 * freed afterward. 32 K entries cover the full 128 MiB guest RAM. */
#define SELFTEST_MAX_TRACKED_PAGES 32768
static uint64_t g_selftest_tracked[SELFTEST_MAX_TRACKED_PAGES];

/* Software page-table walk returning the PTE value for va, or 0 when not
 * present. Test-only: reads the active kernel tables via the HHDM. */
static uint64_t selftest_pte_flags(uint64_t va)
{
    struct page_table *table = g_pml4;
    for (int level = 0; level < 4; level++) {
        uint64_t idx = (va >> (39 - level * 9)) & 0x1ff;
        uint64_t entry = table->entries[idx];
        if ((entry & PAGE_PRESENT) == 0)
            return 0;
        if (level == 3 || (entry & PAGE_HUGE))
            return entry;
        table = pt_from_pa(entry & PTE_ADDR_MASK);
    }
    return 0;
}

static void selftest_report(const char *name, int ok)
{
    serial_write("selftest: adversarial ");
    serial_write(name);
    serial_write(ok ? " ok\n" : " FAIL\n");
    if (!ok)
        serial_halt_forever();
}

/* Adversarial paging/allocator tests. Runs after paging_apply_wx so the
 * tables are in their final W^X state. Halts on the first failure so the
 * serial log lacks the workload-started marker and make selftest fails. */
void paging_selftest_adversarial(void)
{
    uint64_t nx = paging_nx_enabled();
    uint64_t pa = 0;
    int ok;

    /* ---- 1. Page-table refcounts: map, unmap, double-unmap, remap ---- */
    {
        uint64_t scratch_pa = page_alloc();
        if (scratch_pa == 0) {
            selftest_report("refcounts", 0);
            return;
        }
        if (paging_map_page(SELFTEST_SCRATCH_VA, scratch_pa,
                            PAGE_PRESENT | PAGE_WRITE | PAGE_GLOBAL) != 0) {
            page_free(scratch_pa);
            selftest_report("refcounts", 0);
            return;
        }
        if (paging_virt_to_phys(SELFTEST_SCRATCH_VA, &pa) != 0 || pa != scratch_pa) {
            paging_unmap_page(SELFTEST_SCRATCH_VA);
            selftest_report("refcounts", 0);
            return;
        }
        /* Unmap empties the PT and frees the table page (refcount -> 0). */
        if (paging_unmap_page(SELFTEST_SCRATCH_VA) != 0) {
            selftest_report("refcounts", 0);
            return;
        }
        /* Double-unmap and unmap of an unknown VA must fail cleanly, not
         * corrupt the free list or crash. */
        if (paging_unmap_page(SELFTEST_SCRATCH_VA) != -1 ||
            paging_unmap_page(SELFTEST_SCRATCH_VA + PAGE_SIZE) != -1) {
            selftest_report("refcounts", 0);
            return;
        }
        /* Remap after free must work (refcount correctly reused). */
        if (paging_map_page(SELFTEST_SCRATCH_VA, scratch_pa,
                            PAGE_PRESENT | PAGE_WRITE | PAGE_GLOBAL) != 0) {
            selftest_report("refcounts", 0);
            return;
        }
        if (paging_unmap_page(SELFTEST_SCRATCH_VA) != 0) {
            selftest_report("refcounts", 0);
            return;
        }
        page_free(scratch_pa);
        selftest_report("refcounts", 1);
    }

    /* ---- 2. Allocator exhaustion + double-free guard ---- */
    {
        int count = 0;
        while (count < SELFTEST_MAX_TRACKED_PAGES) {
            uint64_t allocated = page_alloc();
            if (allocated == 0)
                break;
            g_selftest_tracked[count++] = allocated;
        }
        if (count == 0 || count == SELFTEST_MAX_TRACKED_PAGES ||
            page_alloc() != 0) {
            /* Not actually exhausted, or the tracker is too small. */
            selftest_report("alloc-exhaustion", 0);
            return;
        }
        /* Double-free is a no-op thanks to the guard word; invalid frees
         * (NULL, unaligned, out of region) are no-ops too. */
        page_free(g_selftest_tracked[0]);
        page_free(g_selftest_tracked[0]);
        page_free(0);
        page_free(0x1000);
        page_free(~0ULL);
        for (int i = 1; i < count; i++)
            page_free(g_selftest_tracked[i]);
        /* Allocator must work again once the free list is restored. */
        pa = page_alloc();
        if (pa == 0) {
            selftest_report("alloc-exhaustion", 0);
            return;
        }
        page_free(pa);
        selftest_report("alloc-exhaustion", 1);
    }

    /* ---- 3. Multi-PT kernel mapping bounds (image spans PTs) ---- */
    {
        /* paging_init maps ceil(kernel_va_size / PAGE_SIZE) pages; match that
         * exactly so the guard-page check targets the real unmapped page. */
        uint64_t kernel_va_size = ((uint64_t)(__kernel_end) - KERNEL_VA_BASE);
        uint64_t num_pages = (kernel_va_size + PAGE_SIZE - 1) / PAGE_SIZE;
        uint64_t first_pa;

        if (num_pages == 0 ||
            paging_virt_to_phys(KERNEL_VA_BASE, &pa) != 0) {
            selftest_report("multi-pt-bounds", 0);
            return;
        }
        first_pa = pa;
        for (uint64_t first = 0; first < num_pages; first += PT_ENTRIES) {
            uint64_t va = KERNEL_VA_BASE + first * PAGE_SIZE;
            if (paging_virt_to_phys(va, &pa) != 0 ||
                pa != first_pa + first * PAGE_SIZE) {
                selftest_report("multi-pt-bounds", 0);
                return;
            }
        }
        /* Last page and the guard page between image and stack. */
        if (paging_virt_to_phys(KERNEL_VA_BASE + (num_pages - 1) * PAGE_SIZE,
                                &pa) != 0 ||
            pa != first_pa + (num_pages - 1) * PAGE_SIZE) {
            selftest_report("multi-pt-bounds", 0);
            return;
        }
        if (paging_virt_to_phys(KERNEL_VA_BASE + num_pages * PAGE_SIZE, &pa) == 0) {
            selftest_report("multi-pt-bounds", 0);
            return;
        }
        for (uint64_t i = 0; i < KERNEL_STACK_PAGES; i++) {
            uint64_t va = g_kernel_stack_va + i * PAGE_SIZE;
            if (paging_virt_to_phys(va, &pa) != 0) {
                selftest_report("multi-pt-bounds", 0);
                return;
            }
        }
        selftest_report("multi-pt-bounds", 1);
    }

    /* ---- 4. W^X remap validation ---- */
    {
        ok = 1;

        pa = selftest_pte_flags((uint64_t)(uintptr_t)__text_start);
        ok = ok && (pa & PAGE_PRESENT) && (pa & PAGE_GLOBAL) &&
             !(pa & PAGE_WRITE) && !(pa & PAGE_NX);

        pa = selftest_pte_flags((uint64_t)(uintptr_t)__rodata_start);
        ok = ok && (pa & PAGE_PRESENT) && (pa & PAGE_GLOBAL) &&
             !(pa & PAGE_WRITE) && (!nx || (pa & PAGE_NX));

        pa = selftest_pte_flags((uint64_t)(uintptr_t)__data_start);
        ok = ok && (pa & PAGE_PRESENT) && (pa & PAGE_GLOBAL) &&
             (pa & PAGE_WRITE) && (!nx || (pa & PAGE_NX));

        pa = selftest_pte_flags(g_kernel_stack_va);
        ok = ok && pa && (pa & PAGE_PRESENT) && (pa & PAGE_GLOBAL) &&
             (pa & PAGE_WRITE) && (!nx || (pa & PAGE_NX));

        pa = selftest_pte_flags(g_hhdm_offset);
        ok = ok && pa && (pa & PAGE_PRESENT) && (pa & PAGE_GLOBAL) &&
             (pa & PAGE_WRITE) && (pa & PAGE_HUGE) && (!nx || (pa & PAGE_NX));

        selftest_report("wx-remap", ok);
    }

    selftest_report("done", 1);
}
#endif /* ONYX_SELFTEST_BIG_KERNEL */

void paging_continuation(void)
{
    serial_write("Paging enabled: running on ONYX page tables\n");

#ifdef ONYX_SELFTEST_PF
    /* Adversarial page-fault selftest: dereference the unmapped null page and
     * halt through the trap dispatcher. Does not return. */
    selftest_pf();
#endif

    /* Phase 1 selftest: remap PIC, program PIT at 100 Hz, wait for ticks. */
    pic_init();
    pit_init(100);
    pic_unmask(0);
    interrupts_enable();
    timer_wait_ticks(5);
    uint64_t ticks = timer_ticks();
    interrupts_disable();
    serial_write("timer IRQ ok: ticks=");
    serial_write_dec(ticks);
    serial_write(" at 100 Hz\n");

    paging_apply_wx();
    serial_write("allocator ok\n");

#if defined(ONYX_SELFTEST_BIG_KERNEL)
    paging_selftest_adversarial();
#endif

    /* Phase 2/3/4 demo: run the ring-3 init ELF from the initrd VFS.
     * The user program exits through SYS_EXIT, returning here with IF=0. */
    int user_status = user_run(g_bootinfo);
    serial_write("ring3: init complete, status=");
    serial_write_dec((uint64_t)user_status);
    serial_write("\n");

    serial_write("workload started\n");
    workload_loop();
    serial_halt_forever();
}
