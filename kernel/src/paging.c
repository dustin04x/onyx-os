/* BAREMETAL: ONYX 4-level paging and physical page allocator.
 *
 * Builds PML4/PDPT/PD/PT page tables using Limine's memmap + HHDM, maps the
 * kernel higher-half image (4 KB pages), a kernel stack and the direct
 * physical map (HHDM, 2 MB huge pages), then switches CR3 and stack via
 * paging_enable (assembly) and jumps to paging_continuation.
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
#include "user.h"
#include "workload.h"

#define PT_ENTRIES      512
#define PAGE_SIZE       PAGE_SIZE_4K
#define HUGE_PAGE_SIZE  (2ULL * 1024 * 1024)
#define GIG_PAGE_SIZE   (1024ULL * 1024 * 1024)
#define PTE_ADDR_MASK   0x000FFFFFFFFFF000ULL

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

static uint64_t g_pml4_pa;
static const struct bootinfo *g_bootinfo;

/* Bump allocator state (physical addresses). */
static uint64_t g_next_free_pa;
static uint64_t g_alloc_end_pa;
static uint64_t g_alloc_start_pa;
static uint64_t g_free_head_pa;

/* HHDM offset: VA = g_hhdm_offset + PA. */
static uint64_t g_hhdm_offset;

static int g_nx_enabled;

/* Header stored in the first page of each kmalloc allocation. */
#define KMALLOC_MAGIC 0x4b4d414c4c4f4331ULL /* "KMALLO C1" */
struct kmalloc_header {
    uint64_t magic;
    uint64_t pages;
};

/* Linker symbols: addresses, not objects with storage. */
extern char __kernel_end[];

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

    uint64_t selected_base = 0;
    uint64_t selected_end = 0;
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

        if (selected_end != 0)
            continue; /* Already picked the first usable region. */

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

        selected_base = region_base;
        selected_end = region_end;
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

    if (selected_end == 0) {
        serial_write("ERROR: no usable memory for page allocator\n");
        serial_halt_forever();
    }

    g_alloc_start_pa = selected_base;
    g_next_free_pa = selected_base;
    g_alloc_end_pa = selected_end;
    g_free_head_pa = 0;
    *max_usable_end = highest;
}

struct free_page {
    uint64_t next_pa;
};

/* Allocate one 4 KB zeroed physical page. Returns PA or 0 on exhaustion. */
uint64_t page_alloc(void)
{
    uint64_t pa;

    if (g_free_head_pa != 0) {
        pa = g_free_head_pa;
        struct free_page *node =
            (struct free_page *)(uintptr_t)(g_hhdm_offset + pa);
        g_free_head_pa = node->next_pa;
    } else {
        if (g_next_free_pa + PAGE_SIZE > g_alloc_end_pa)
            return 0;
        pa = g_next_free_pa;
        g_next_free_pa += PAGE_SIZE;
    }

    memset((void *)(uintptr_t)(g_hhdm_offset + pa), 0, PAGE_SIZE);
    return pa;
}

void page_free(uint64_t pa)
{
    if (pa == 0 || (pa & (PAGE_SIZE - 1)) != 0)
        return;
    if (pa < g_alloc_start_pa || pa >= g_alloc_end_pa)
        return; /* Not from the managed region. */

    struct free_page *node =
        (struct free_page *)(uintptr_t)(g_hhdm_offset + pa);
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
    if (g_next_free_pa + bytes > g_alloc_end_pa ||
        g_next_free_pa + bytes < g_next_free_pa)
        return 0;

    uint64_t pa = g_next_free_pa;
    g_next_free_pa += bytes;
    memset((void *)(uintptr_t)(g_hhdm_offset + pa), 0, bytes);
    return pa;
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
    *pte = 0;
    __asm__ volatile("invlpg (%0)" : : "r"(va) : "memory");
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

uint64_t paging_pml4_phys(void)
{
    return g_pml4_pa;
}

uint64_t paging_hhdm_offset(void)
{
    return g_hhdm_offset;
}

/* ---------- Init ---------- */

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

    uint64_t max_phys_end = 0;
    bump_allocator_init(info, kernel_phys_base, kernel_phys_size,
                        &max_phys_end);
    enable_nx_support();

    /* ---------- Allocate page-table pages and kernel stack ---------- */
    uint64_t pml4_pa = page_alloc();
    uint64_t pdpt_high_pa = page_alloc();
    uint64_t pd_kernel_pa = page_alloc();
    uint64_t pt_kernel_pa = page_alloc();
    uint64_t pdpt_hhdm_pa = page_alloc();
    uint64_t pd_hhdm_pa = page_alloc();

    uint64_t stack_pa[KERNEL_STACK_PAGES];
    for (int i = 0; i < KERNEL_STACK_PAGES; i++)
        stack_pa[i] = page_alloc();

    if (!pml4_pa || !pdpt_high_pa || !pd_kernel_pa || !pt_kernel_pa ||
        !pdpt_hhdm_pa || !pd_hhdm_pa) {
        serial_write("ERROR: out of memory allocating page tables\n");
        serial_halt_forever();
    }
    for (int i = 0; i < KERNEL_STACK_PAGES; i++) {
        if (!stack_pa[i]) {
            serial_write("ERROR: out of memory allocating kernel stack\n");
            serial_halt_forever();
        }
    }

    g_pml4 = pt_from_pa(pml4_pa);
    g_pdpt_high = pt_from_pa(pdpt_high_pa);
    g_pd_kernel = pt_from_pa(pd_kernel_pa);
    g_pdpt_hhdm = pt_from_pa(pdpt_hhdm_pa);
    g_pd_hhdm = pt_from_pa(pd_hhdm_pa);
    struct page_table *pt_kernel = pt_from_pa(pt_kernel_pa);

    memset(g_pml4, 0, PAGE_SIZE);
    memset(g_pdpt_high, 0, PAGE_SIZE);
    memset(g_pd_kernel, 0, PAGE_SIZE);
    memset(pt_kernel, 0, PAGE_SIZE);
    memset(g_pdpt_hhdm, 0, PAGE_SIZE);
    memset(g_pd_hhdm, 0, PAGE_SIZE);

    uint64_t kernel_flags = PAGE_PRESENT | PAGE_WRITE | PAGE_GLOBAL;

    /* ---------- Map kernel image (4 KB pages) ---------- */
    /* PML4[511] -> PDPT covering 0xffffff8000000000..0xffffffffffffffff. */
    g_pml4->entries[511] = pdpt_high_pa | PAGE_PRESENT | PAGE_WRITE;

    /* PDPT[510] -> PD covering 0xffffffff80000000..0xffffffffbfffffff. */
    g_pdpt_high->entries[510] =
        pd_kernel_pa | PAGE_PRESENT | PAGE_WRITE;

    /* PD[0] -> PT covering the first 2 MB of the kernel region. */
    g_pd_kernel->entries[0] =
        pt_kernel_pa | PAGE_PRESENT | PAGE_WRITE;

    uint64_t num_pages = (kernel_va_size + PAGE_SIZE - 1) / PAGE_SIZE;
    if (num_pages + 1 + KERNEL_STACK_PAGES > PT_ENTRIES) {
        serial_write("ERROR: kernel image too large for single PT\n");
        serial_halt_forever();
    }

    for (uint64_t i = 0; i < num_pages; i++) {
        uint64_t pa = kernel_phys_base + i * PAGE_SIZE;
        pt_kernel->entries[i] = pa | kernel_flags;
    }

    /* ---------- Map kernel stack (4 KB pages) ---------- */
    uint64_t stack_va = KERNEL_VA_BASE + (num_pages + 1) * PAGE_SIZE;
    for (int i = 0; i < KERNEL_STACK_PAGES; i++) {
        pt_kernel->entries[num_pages + 1 + (uint64_t)i] =
            stack_pa[i] | kernel_flags;
    }
    void *stack_top = (void *)(uintptr_t)
        (stack_va + (uint64_t)KERNEL_STACK_PAGES * PAGE_SIZE);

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

    /* ---------- Switch CR3, stack, and jump to continuation ---------- */
    serial_write("Switching to ONYX page tables...\n");
    paging_enable(pml4_pa, stack_top);

    serial_halt_forever();
}

void paging_continuation(void)
{
    serial_write("Paging enabled: running on ONYX page tables\n");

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
