/* Ring-3 ELF loader, user-memory validation and process lifecycle. */
#include <stdint.h>

#include "user.h"
#include "paging.h"
#include "vfs.h"
#include "mem.h"
#include "serial.h"

#define USER_ADDR_LIMIT   0x00000000007fc000ULL /* below user stack region */
#define USER_STACK_TOP    0x0000000000800000ULL
#define USER_STACK_PAGES  4
#define USER_MAX_MAPPINGS 128

struct elf64_ehdr {
    uint8_t e_ident[16];
    uint16_t e_type;
    uint16_t e_machine;
    uint32_t e_version;
    uint64_t e_entry;
    uint64_t e_phoff;
    uint64_t e_shoff;
    uint32_t e_flags;
    uint16_t e_ehsize;
    uint16_t e_phentsize;
    uint16_t e_phnum;
    uint16_t e_shentsize;
    uint16_t e_shnum;
    uint16_t e_shstrndx;
} __attribute__((packed));

struct elf64_phdr {
    uint32_t p_type;
    uint32_t p_flags;
    uint64_t p_offset;
    uint64_t p_vaddr;
    uint64_t p_paddr;
    uint64_t p_filesz;
    uint64_t p_memsz;
    uint64_t p_align;
} __attribute__((packed));

#define PT_LOAD 1
#define PF_X 0x1u
#define PF_W 0x2u
#define PF_R 0x4u

struct user_mapping {
    uint64_t va;
    uint64_t pa;
    uint64_t flags;
};

struct user_program {
    uint64_t entry;
    uint64_t stack_top;
    struct user_mapping maps[USER_MAX_MAPPINGS];
    uint64_t map_count;
};

/* Saved by user_enter_asm and restored by user_exit_asm. */
uint64_t g_user_kernel_rsp;
int64_t g_user_exit_status;

int user_validate(uint64_t user_va, size_t len, int write)
{
    if (paging_check_user_access(user_va, len, write) != 0)
        return -1;
    return 0;
}

int user_copy_string(uint64_t user_va, char *dst, size_t cap)
{
    if (!dst || cap == 0)
        return -1;
    for (size_t i = 0; i < cap; i++) {
        if (user_validate(user_va + i, 1, 0) != 0)
            return -1;
        char c = *(const volatile char *)(uintptr_t)(user_va + i);
        dst[i] = c;
        if (c == '\0')
            return 0;
    }
    return -1;
}

static uint64_t align_down(uint64_t x)
{
    return x & ~(PAGE_SIZE_4K - 1);
}

static uint64_t align_up(uint64_t x)
{
    return (x + PAGE_SIZE_4K - 1) & ~(PAGE_SIZE_4K - 1);
}

static uint64_t user_flags_for_segment(uint32_t p_flags)
{
    uint64_t flags = PAGE_PRESENT | PAGE_USER;
    if (p_flags & PF_W)
        flags |= PAGE_WRITE;
    if (!(p_flags & PF_X) && paging_nx_enabled())
        flags |= PAGE_NX;
    return flags;
}

static int user_map_page(struct user_program *prog, uint64_t va,
                         uint64_t flags, uint64_t *pa_out)
{
    if ((flags & PAGE_WRITE) && !(flags & PAGE_NX) && paging_nx_enabled())
        return -1; /* Enforce W^X when NX is available. */

    for (uint64_t i = 0; i < prog->map_count; i++) {
        struct user_mapping *mapping = &prog->maps[i];
        if (mapping->va != va)
            continue;

        uint64_t merged = PAGE_PRESENT | PAGE_USER;
        if ((mapping->flags & PAGE_WRITE) || (flags & PAGE_WRITE))
            merged |= PAGE_WRITE;
        if ((mapping->flags & PAGE_NX) && (flags & PAGE_NX))
            merged |= PAGE_NX;
        if ((merged & PAGE_WRITE) && !(merged & PAGE_NX) &&
            paging_nx_enabled())
            return -1;
        if (merged != mapping->flags) {
            if (paging_map_page(va, mapping->pa, merged) != 0)
                return -1;
            mapping->flags = merged;
        }
        if (pa_out)
            *pa_out = mapping->pa;
        return 0;
    }

    uint64_t existing;
    if (paging_virt_to_phys(va, &existing) == 0)
        return -1; /* Refuse to adopt a mapping not owned by this process. */
    if (prog->map_count >= USER_MAX_MAPPINGS)
        return -1;
    uint64_t pa = page_alloc();
    if (!pa)
        return -1;
    if (paging_map_page(va, pa, flags) != 0) {
        page_free(pa);
        return -1;
    }
    prog->maps[prog->map_count].va = va;
    prog->maps[prog->map_count].pa = pa;
    prog->maps[prog->map_count].flags = flags;
    prog->map_count++;
    if (pa_out)
        *pa_out = pa;
    return 0;
}

static int user_load_elf(const struct vfs_file *file, struct user_program *prog)
{
    if (!prog)
        return -1;
    memset(prog, 0, sizeof(*prog));
    if (!file || !file->data || file->size < sizeof(struct elf64_ehdr))
        return -1;
    const uint8_t *image = (const uint8_t *)file->data;
    const struct elf64_ehdr *eh = (const struct elf64_ehdr *)image;

    if (eh->e_ident[0] != 0x7f || eh->e_ident[1] != 'E' ||
        eh->e_ident[2] != 'L' || eh->e_ident[3] != 'F')
        return -1;
    if (eh->e_ident[4] != 2 || eh->e_ident[5] != 1)
        return -1; /* ELF64 little-endian */
    if (eh->e_type != 2 || eh->e_machine != 62)
        return -1; /* ET_EXEC, x86-64 */
    if (eh->e_phentsize != sizeof(struct elf64_phdr) ||
        eh->e_phnum == 0 || eh->e_phnum > 16)
        return -1;
    if (eh->e_phoff > file->size ||
        (uint64_t)eh->e_phnum * sizeof(struct elf64_phdr) >
            file->size - eh->e_phoff)
        return -1;

    uint64_t loaded_segments = 0;
    int entry_executable = 0;

    for (uint16_t i = 0; i < eh->e_phnum; i++) {
        const struct elf64_phdr *ph = (const struct elf64_phdr *)
            (image + eh->e_phoff + (uint64_t)i * sizeof(*ph));
        if (ph->p_type != PT_LOAD || ph->p_memsz == 0)
            continue;
        if ((ph->p_flags & PF_W) && (ph->p_flags & PF_X))
            return -1; /* Reject writable/executable segments (W^X). */
        if (ph->p_vaddr < 0x1000 || ph->p_vaddr >= USER_ADDR_LIMIT ||
            ph->p_memsz > USER_ADDR_LIMIT - ph->p_vaddr)
            return -1;
        if (ph->p_offset > file->size ||
            ph->p_filesz > file->size - ph->p_offset ||
            ph->p_filesz > ph->p_memsz)
            return -1;

        uint64_t start = align_down(ph->p_vaddr);
        uint64_t end = align_up(ph->p_vaddr + ph->p_memsz);
        if (end > USER_ADDR_LIMIT)
            return -1;

        uint64_t seg_flags = user_flags_for_segment(ph->p_flags);
        for (uint64_t va = start; va < end; va += PAGE_SIZE_4K) {
            uint64_t pa;
            if (user_map_page(prog, va, seg_flags, &pa) != 0)
                return -1;

            /* Copy the intersection of this page with the segment's file
             * backing; remaining bytes stay zero (bss). */
            uint64_t page_end = va + PAGE_SIZE_4K;
            uint64_t copy_lo = va > ph->p_vaddr ? va : ph->p_vaddr;
            uint64_t seg_file_end = ph->p_vaddr + ph->p_filesz;
            uint64_t copy_hi = page_end < seg_file_end ?
                               page_end : seg_file_end;
            if (copy_hi > copy_lo) {
                uint8_t *dst = (uint8_t *)(uintptr_t)
                    (paging_hhdm_offset() + pa + (copy_lo - va));
                const uint8_t *src = image + ph->p_offset +
                                     (copy_lo - ph->p_vaddr);
                memcpy(dst, src, (size_t)(copy_hi - copy_lo));
            }
        }

        loaded_segments++;
        if ((ph->p_flags & PF_X) && eh->e_entry >= ph->p_vaddr &&
            eh->e_entry < ph->p_vaddr + ph->p_memsz)
            entry_executable = 1;
    }

    if (loaded_segments == 0 || !entry_executable ||
        eh->e_entry < 0x1000 || eh->e_entry >= USER_ADDR_LIMIT)
        return -1;
    prog->entry = eh->e_entry;

    /* Map the user stack (zeroed, writable, non-executable pages). */
    uint64_t stack_flags = PAGE_PRESENT | PAGE_USER | PAGE_WRITE;
    if (paging_nx_enabled())
        stack_flags |= PAGE_NX;
    uint64_t stack_base = USER_STACK_TOP - USER_STACK_PAGES * PAGE_SIZE_4K;
    for (uint64_t i = 0; i < USER_STACK_PAGES; i++) {
        if (user_map_page(prog, stack_base + i * PAGE_SIZE_4K, stack_flags,
                          0) != 0)
            return -1;
    }
    prog->stack_top = USER_STACK_TOP;
    return 0;
}

static void user_cleanup(struct user_program *prog)
{
    for (uint64_t i = 0; i < prog->map_count; i++) {
        paging_unmap_page(prog->maps[i].va);
        page_free(prog->maps[i].pa);
    }
    prog->map_count = 0;
}

int user_run(const struct bootinfo *info)
{
    vfs_init(info);
    vfs_print_listing();

    const struct vfs_file *init = vfs_find("/init.elf");
    if (!init) {
        serial_write("ERROR: /init.elf not found in VFS\n");
        return -1;
    }

    struct user_program prog;
    memset(&prog, 0, sizeof(prog));
    if (user_load_elf(init, &prog) != 0) {
        serial_write("ERROR: failed to load /init.elf\n");
        user_cleanup(&prog);
        return -1;
    }

    serial_write("ring3: entering /init.elf at RIP=");
    serial_write_hex(prog.entry);
    serial_write(" RSP=");
    serial_write_hex(prog.stack_top);
    serial_write("\n");

    g_user_exit_status = -1;
    syscall_reset();
    int64_t status = user_enter_asm(prog.entry, prog.stack_top);

    serial_write("ring3: user program exited with status ");
    serial_write_dec((uint64_t)status);
    serial_write("\n");

    user_cleanup(&prog);
    return (int)status;
}
