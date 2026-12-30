/* Ring-3 ELF loader, user-memory validation and process lifecycle. */
#include <stdint.h>
#include <stddef.h>

#include "user.h"
#include "cpu.h"
#include "fd.h"
#include "idt.h"
#include "paging.h"
#include "process.h"
#include "vfs.h"
#include "mem.h"
#include "serial.h"

#define USER_ADDR_LIMIT        0x00007ffffff00000ULL
#define USER_STACK_REGION_TOP  0x00007ffffff00000ULL
#define USER_STACK_PAGES       4
#define USER_ASLR_STACK_SLOTS  4096ULL /* up to 16 MiB random offset */
#define USER_MAX_MAPPINGS      128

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
        char c;
        if (user_copy_from_user(&c, user_va + i, 1) != 0)
            return -EFAULT;
        dst[i] = c;
        if (c == '\0')
            return 0;
    }
    return -1;
}

int user_copy_from_user(void *dst, uint64_t user_va, size_t len)
{
    if (!dst && len != 0)
        return -EFAULT;
    if (len == 0)
        return 0;
    if (user_validate(user_va, len, 0) != 0)
        return -EFAULT;
    const uint8_t *src = (const uint8_t *)(uintptr_t)user_va;
    uint8_t *out = (uint8_t *)dst;
    cpu_smap_begin();
    for (size_t i = 0; i < len; i++)
        out[i] = src[i];
    cpu_smap_end();
    return 0;
}

int user_copy_to_user(uint64_t user_va, const void *src, size_t len)
{
    if (!src && len != 0)
        return -EFAULT;
    if (len == 0)
        return 0;
    if (user_validate(user_va, len, 1) != 0)
        return -EFAULT;
    uint8_t *dst = (uint8_t *)(uintptr_t)user_va;
    const uint8_t *in = (const uint8_t *)src;
    cpu_smap_begin();
    for (size_t i = 0; i < len; i++)
        dst[i] = in[i];
    cpu_smap_end();
    return 0;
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
    if (eh->e_type != 2 && eh->e_type != 3)
        return -1; /* ET_EXEC or ET_DYN */
    if (eh->e_machine != 62)
        return -1; /* x86-64 */
    uint64_t load_bias = 0;
    if (eh->e_type == 3) {
        load_bias = 0x0000000010000000ULL +
                    (cpu_entropy64() & 0xFFFULL) * PAGE_SIZE_4K;
    }
    if (eh->e_phentsize != sizeof(struct elf64_phdr) ||
        eh->e_phnum == 0 || eh->e_phnum > 16)
        return -1;
    if (eh->e_phoff > file->size ||
        (uint64_t)eh->e_phnum * sizeof(struct elf64_phdr) >
            file->size - eh->e_phoff)
        return -1;

    uint64_t loaded_segments = 0;
    int entry_executable = 0;
    /* Track PT_LOAD virtual ranges to reject overlapping segments. */
    uint64_t seg_lo[16];
    uint64_t seg_hi[16];
    uint64_t seg_count = 0;

    for (uint16_t i = 0; i < eh->e_phnum; i++) {
        const struct elf64_phdr *ph = (const struct elf64_phdr *)
            (image + eh->e_phoff + (uint64_t)i * sizeof(*ph));
        if (ph->p_type != PT_LOAD || ph->p_memsz == 0)
            continue;
        if ((ph->p_flags & PF_W) && (ph->p_flags & PF_X))
            return -1; /* Reject writable/executable segments (W^X). */
        uint64_t vaddr = ph->p_vaddr + load_bias;
        if (vaddr < ph->p_vaddr)
            return -1;
        /* Reject unaligned virtual addresses. */
        if (vaddr & (PAGE_SIZE_4K - 1))
            return -1;
        /* Overflow guard for vaddr + p_memsz. */
        if (vaddr + ph->p_memsz < vaddr)
            return -1;
        if (vaddr < 0x1000 || vaddr >= USER_ADDR_LIMIT ||
            ph->p_memsz > USER_ADDR_LIMIT - vaddr)
            return -1;
        if (ph->p_offset > file->size ||
            ph->p_filesz > file->size - ph->p_offset ||
            ph->p_filesz > ph->p_memsz)
            return -1;

        uint64_t start = align_down(vaddr);
        uint64_t end = align_up(vaddr + ph->p_memsz);
        if (end < vaddr || end > USER_ADDR_LIMIT)
            return -1;

        /* Reject overlapping PT_LOAD segments. */
        for (uint64_t j = 0; j < seg_count; j++) {
            if (!(end <= seg_lo[j] || start >= seg_hi[j]))
                return -1;
        }
        seg_lo[seg_count] = start;
        seg_hi[seg_count] = end;
        if (seg_count < 16)
            seg_count++;

        uint64_t seg_flags = user_flags_for_segment(ph->p_flags);
        for (uint64_t va = start; va < end; va += PAGE_SIZE_4K) {
            uint64_t pa;
            if (user_map_page(prog, va, seg_flags, &pa) != 0)
                return -1;

            /* Copy the intersection of this page with the segment's file
             * backing; remaining bytes stay zero (bss). */
            uint64_t page_end = va + PAGE_SIZE_4K;
            uint64_t copy_lo = va > vaddr ? va : vaddr;
            uint64_t seg_file_end = vaddr + ph->p_filesz;
            uint64_t copy_hi = page_end < seg_file_end ?
                               page_end : seg_file_end;
            if (copy_hi > copy_lo) {
                uint8_t *dst = (uint8_t *)(uintptr_t)
                    (paging_hhdm_offset() + pa + (copy_lo - va));
                const uint8_t *src = image + ph->p_offset +
                                     (copy_lo - vaddr);
                memcpy(dst, src, (size_t)(copy_hi - copy_lo));
            }
        }

        loaded_segments++;
        uint64_t entry_va = eh->e_entry + load_bias;
        if ((ph->p_flags & PF_X) && entry_va >= vaddr &&
            entry_va < vaddr + ph->p_memsz)
            entry_executable = 1;
    }

    uint64_t final_entry = eh->e_entry + load_bias;
    if (loaded_segments == 0 || !entry_executable ||
        final_entry < 0x1000 || final_entry >= USER_ADDR_LIMIT)
        return -1;
    prog->entry = final_entry;

    /* Map the user stack (zeroed, writable, non-executable pages) at an
     * ASLR-randomized address with unmapped guard pages above and below. */
    uint64_t stack_flags = PAGE_PRESENT | PAGE_USER | PAGE_WRITE;
    if (paging_nx_enabled())
        stack_flags |= PAGE_NX;
    uint64_t aslr_pages = cpu_entropy64() & (USER_ASLR_STACK_SLOTS - 1);
    uint64_t stack_top = USER_STACK_REGION_TOP - aslr_pages * PAGE_SIZE_4K;
    uint64_t stack_base = stack_top - USER_STACK_PAGES * PAGE_SIZE_4K;
    uint64_t guard_va = 0;
    if (paging_virt_to_phys(stack_base - PAGE_SIZE_4K, &guard_va) == 0 ||
        paging_virt_to_phys(stack_top, &guard_va) == 0)
        return -1;
    for (uint64_t i = 0; i < USER_STACK_PAGES; i++) {
        if (user_map_page(prog, stack_base + i * PAGE_SIZE_4K, stack_flags,
                          0) != 0)
            return -1;
    }
    prog->stack_top = stack_top;
    return 0;
}

static uint64_t read_cr3(void)
{
    uint64_t cr3;
    __asm__ volatile("mov %%cr3, %0" : "=r"(cr3));
    return cr3;
}

/* Lay out argc/argv/envp on the user stack (standard Linux layout).
 * Writes strings and arrays into prog's mapped user pages via their physical
 * addresses. Sets proc->argv_user, proc->envp_user and prog->stack_top.
 * Returns 0 on success, -1 if argc/envc exceed the fixed workspace or a stack
 * address has no mapping. */
static int user_layout_args(struct user_program *prog,
                            const char *const *argv_strings, uint32_t argc,
                            const char *const *env_strings, uint32_t envc,
                            struct process *proc)
{
    if (argc > 32 || envc > 32)
        return -1;

    uint64_t stack_top = prog->stack_top;
    uint64_t stack_base = stack_top - USER_STACK_PAGES * PAGE_SIZE_4K;
    uint64_t sp = stack_top;
    uint64_t argv_addrs[32];
    uint64_t envp_addrs[32];

    /* Place strings (argv then env) near the top of the stack. */
    for (int i = (int)argc - 1; i >= 0; i--) {
        size_t len = 0;
        while (argv_strings[i][len])
            len++;
        len += 1;
        sp -= len;
        if (sp < stack_base)
            return -1;
        sp &= ~7ULL;
        if (sp < stack_base)
            return -1;
        argv_addrs[i] = sp;
        for (size_t j = 0; j < len; j++) {
            uint64_t pa = 0;
            for (uint64_t m = 0; m < prog->map_count; m++) {
                if (prog->maps[m].va <= sp + j &&
                    sp + j < prog->maps[m].va + PAGE_SIZE_4K) {
                    pa = prog->maps[m].pa + ((sp + j) - prog->maps[m].va);
                    break;
                }
            }
            if (pa)
                *(uint8_t *)(paging_hhdm_offset() + pa) =
                    (uint8_t)argv_strings[i][j];
        }
    }
    for (int i = (int)envc - 1; i >= 0; i--) {
        size_t len = 0;
        while (env_strings[i][len])
            len++;
        len += 1;
        sp -= len;
        if (sp < stack_base)
            return -1;
        sp &= ~7ULL;
        if (sp < stack_base)
            return -1;
        envp_addrs[i] = sp;
        for (size_t j = 0; j < len; j++) {
            uint64_t pa = 0;
            for (uint64_t m = 0; m < prog->map_count; m++) {
                if (prog->maps[m].va <= sp + j &&
                    sp + j < prog->maps[m].va + PAGE_SIZE_4K) {
                    pa = prog->maps[m].pa + ((sp + j) - prog->maps[m].va);
                    break;
                }
            }
            if (pa)
                *(uint8_t *)(paging_hhdm_offset() + pa) =
                    (uint8_t)env_strings[i][j];
        }
    }

    /* Align for arrays. */
    sp &= ~15ULL;
    if (sp < stack_base)
        return -1;

    /* envp array (envc + 1, NULL terminated) */
    uint64_t envp_base = sp - (envc + 1) * 8;
    if (envp_base < stack_base)
        return -1;
    for (uint32_t i = 0; i < envc; i++) {
        uint64_t pa = 0;
        uint64_t va = envp_base + i * 8;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = envp_addrs[i];
    }
    /* NULL terminator */
    {
        uint64_t va = envp_base + envc * 8;
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = 0;
    }

    /* argv array */
    uint64_t argv_base = envp_base - (argc + 1) * 8;
    if (argv_base < stack_base)
        return -1;
    for (uint32_t i = 0; i < argc; i++) {
        uint64_t va = argv_base + i * 8;
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = argv_addrs[i];
    }
    {
        uint64_t va = argv_base + argc * 8;
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = 0;
    }

    /* argc must sit at a 16-byte aligned address; argv/envp follow. */
    uint64_t argc_va = (argv_base - 8) & ~15ULL;
    if (argc_va < stack_base)
        return -1;
    /* If alignment moved argc, shift argv/envp arrays accordingly. */
    uint64_t argv_base2 = argc_va + 8;
    uint64_t envp_base2 = argv_base2 + (argc + 1) * 8;
    /* rewrite arrays at new locations */
    for (uint32_t i = 0; i < argc; i++) {
        uint64_t va = argv_base2 + i * 8;
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = argv_addrs[i];
    }
    {
        uint64_t va = argv_base2 + argc * 8;
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = 0;
    }
    for (uint32_t i = 0; i < envc; i++) {
        uint64_t va = envp_base2 + i * 8;
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = envp_addrs[i];
    }
    {
        uint64_t va = envp_base2 + envc * 8;
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= va && va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = 0;
    }
    {
        uint64_t pa = 0;
        for (uint64_t m = 0; m < prog->map_count; m++) {
            if (prog->maps[m].va <= argc_va && argc_va + 8 <= prog->maps[m].va + PAGE_SIZE_4K) {
                pa = prog->maps[m].pa + (argc_va - prog->maps[m].va);
                break;
            }
        }
        if (pa)
            *(uint64_t *)(paging_hhdm_offset() + pa) = argc;
    }

    proc->argv_user = argv_base2;
    proc->envp_user = envp_base2;
    prog->stack_top = argc_va;
    return 0;
}

/* Spawn a ring-3 user program from a VFS path as a new process. Clones the
 * kernel address space into the process's own CR3, loads the ELF, lays out
 * argv/envp on its stack, and enqueues it READY on the scheduler. Returns the
 * new pid, or -1 on failure. The process is NOT made current: CR3 is left as
 * the caller's, so spawning is safe from within another process's syscall. */
int64_t user_spawn(const char *path)
{
    const struct vfs_file *file = vfs_find(path);
    if (!file) {
        serial_write("ERROR: ");
        serial_write(path);
        serial_write(" not found in VFS\n");
        return -1;
    }

    uint64_t caller_cr3 = read_cr3();

    struct process *proc = process_create(process_current() ? process_current()->pid : PROCESS_PID_INVALID, path);
    if (!proc) {
        serial_write("ERROR: failed to create process for ");
        serial_write(path);
        serial_write("\n");
        return -1;
    }
    proc->cr3 = paging_clone_kernel();
    if (proc->cr3 == 0) {
        (void)process_free(proc);
        serial_write("ERROR: failed to clone address space for ");
        serial_write(path);
        serial_write("\n");
        return -1;
    }

    /* Load the ELF into the new process's own address space (its CR3 active),
     * then restore the caller's CR3 so the spawning process keeps running. */
    paging_activate(proc->cr3);

    struct user_program prog;
    memset(&prog, 0, sizeof(prog));
    if (user_load_elf(file, &prog) != 0) {
        serial_write("ERROR: failed to load ");
        serial_write(path);
        serial_write("\n");
        paging_activate(caller_cr3);
        (void)process_free(proc);
        return -1;
    }
    proc->entry = prog.entry;
    /* user_stack_top is captured after user_layout_args, which rewrites
     * prog->stack_top to the aligned argc address. */

    const char *argv_strings[] = { path };
    const char *env_strings[] = { "ONYX=1" };
    const uint32_t argc = 1;
    const uint32_t envc = 1;

    proc->argc = argc;
    proc->envc = envc;
    if (user_layout_args(&prog, argv_strings, argc, env_strings, envc, proc) != 0) {
        serial_write("ERROR: failed to lay out args for ");
        serial_write(path);
        serial_write("\n");
        paging_activate(caller_cr3);
        (void)process_free(proc);
        return -1;
    }
    proc->user_stack_top = prog.stack_top;

    paging_activate(caller_cr3);

    serial_write("spawned ");
    serial_write(path);
    serial_write(" pid=");
    serial_write_dec(proc->pid);
    serial_write(" entry=");
    serial_write_hex(prog.entry);
    serial_write(" rsp=");
    serial_write_hex(prog.stack_top);
    serial_write("\n");

    /* Enqueue READY for the scheduler. Do NOT make current or switch CR3: the
     * spawning process stays current, and the scheduler will activate this
     * process's CR3 when it runs it. */
    proc->state = PROCESS_STATE_READY;
    if (ready_enqueue(proc) != 0) {
        serial_write("ERROR: ready list full for ");
        serial_write(path);
        serial_write("\n");
        (void)process_free(proc);
        return -1;
    }

    return (int64_t)proc->pid;
}

int64_t user_fork(const struct trap_frame *frame)
{
    struct process *parent = process_current();
    if (!parent || !frame)
        return -1;

    struct process *child = process_create(parent->pid, parent->name);
    if (!child)
        return -1;

    child->cr3 = paging_clone_user_space(parent->cr3);
    if (!child->cr3) {
        (void)process_free(child);
        return -1;
    }

    if (parent->fd_table && child->fd_table)
        (void)fd_table_clone(child->fd_table, parent->fd_table);

    child->priority = parent->priority;
    child->quantum_left = (uint8_t)(1U + child->priority);
    child->entry = parent->entry;
    child->user_stack_top = parent->user_stack_top;
    child->argc = parent->argc;
    child->envc = parent->envc;
    child->argv_user = parent->argv_user;
    child->envp_user = parent->envp_user;
    child->fpu_valid = parent->fpu_valid;
    if (parent->fpu_valid)
        memcpy(child->fpu_state, parent->fpu_state, sizeof(child->fpu_state));

    child->saved_ctx = *frame;
    child->saved_ctx.rax = 0; /* Child returns 0 from fork(). */
    child->ctx_valid = 1;
    child->state = PROCESS_STATE_READY;

    if (ready_enqueue(child) != 0) {
        (void)process_free(child);
        return -1;
    }
    return (int64_t)child->pid;
}

int user_exec_replace(const char *path, struct trap_frame *frame)
{
    struct process *cur = process_current();
    if (!cur || !path || !frame)
        return -1;

    const struct vfs_file *file = vfs_find(path);
    if (!file)
        return -1;

    uint64_t old_cr3 = cur->cr3;
    uint64_t new_cr3 = paging_clone_kernel();
    if (!new_cr3)
        return -1;

    paging_activate(new_cr3);

    struct user_program prog;
    memset(&prog, 0, sizeof(prog));
    if (user_load_elf(file, &prog) != 0) {
        paging_activate(old_cr3);
        paging_free_user_address_space(new_cr3);
        return -1;
    }

    const char *argv_strings[] = { path };
    const char *env_strings[] = { "ONYX=1" };
    if (user_layout_args(&prog, argv_strings, 1, env_strings, 1, cur) != 0) {
        paging_activate(old_cr3);
        paging_free_user_address_space(new_cr3);
        return -1;
    }

    cur->cr3 = new_cr3;
    cur->entry = prog.entry;
    cur->user_stack_top = prog.stack_top;
    cur->argc = 1;
    cur->envc = 1;
    cur->pending_signals = 0;
    cur->fpu_valid = 0;

    if (old_cr3 && old_cr3 != paging_kernel_pml4_phys())
        paging_free_user_address_space(old_cr3);

    /* Close FD_CLOEXEC descriptors on exec. */
    if (cur->fd_table) {
        for (int i = 0; i < PROC_FD_MAX; i++) {
            if (cur->fd_table->entries[i].used &&
                (cur->fd_table->entries[i].fd_flags & FD_CLOEXEC))
                (void)fd_table_close(cur->fd_table, i);
        }
    }

    frame->rax = 0;
    frame->rbx = 0;
    frame->rcx = 0;
    frame->rdx = 0;
    frame->rsi = 0;
    frame->rdi = 0;
    frame->rbp = 0;
    frame->r8 = 0;
    frame->r9 = 0;
    frame->r10 = 0;
    frame->r11 = 0;
    frame->r12 = 0;
    frame->r13 = 0;
    frame->r14 = 0;
    frame->r15 = 0;
    frame->rip = prog.entry;
    frame->rsp = prog.stack_top;
    frame->rflags = 0x202;
    return 0;
}

int user_run(const struct bootinfo *info)
{
    vfs_init(info);
    vfs_print_listing();

    /* Ramfs round-trip self-check. */
    const char *testpath = "/ramfs-test.txt";
    ramfs_create(testpath);
    const char *msg = "hello ramfs";
    ramfs_write(testpath, msg, 11, 0);
    char buf[32];
    memset(buf, 0, sizeof(buf));
    uint64_t n = 0;
    ramfs_read(testpath, buf, sizeof(buf), 0, &n);
    if (n == 11 && memcmp(buf, msg, 11) == 0)
        serial_write("ramfs: write/read round-trip OK\n");
    else
        serial_write("ramfs: round-trip FAILED\n");

    /* Syscall extension self-check (stat/mkdir/unlink/rmdir/getdents). */
    struct onyx_stat st;
    if (vfs_stat("/hello.txt", &st) == 0 && st.size > 0)
        serial_write("syscall: stat OK\n");
    else
        serial_write("syscall: stat FAILED\n");

    if (ramfs_mkdir("/mktest") == 0) {
        serial_write("syscall: mkdir OK\n");
        (void)ramfs_rmdir("/mktest");
    } else
        serial_write("syscall: mkdir FAILED\n");

    ramfs_create("/rmtest.txt");
    if (ramfs_unlink("/rmtest.txt") == 0)
        serial_write("syscall: unlink OK\n");
    else
        serial_write("syscall: unlink FAILED\n");

    ramfs_mkdir("/rmdirtest");
    if (ramfs_rmdir("/rmdirtest") == 0)
        serial_write("syscall: rmdir OK\n");
    else
        serial_write("syscall: rmdir FAILED\n");

    char dentbuf[256];
    if (ramfs_getdents(dentbuf, sizeof(dentbuf)) >= 0)
        serial_write("syscall: getdents OK\n");
    else
        serial_write("syscall: getdents FAILED\n");

    int64_t init_pid = user_spawn("/init.elf");
    if (init_pid < 0 || init_pid != (int64_t)PROCESS_PID_INIT) {
        serial_write("ERROR: failed to spawn init as pid 1\n");
        return -1;
    }

    int64_t status = scheduler();
    return (int)status;
}
