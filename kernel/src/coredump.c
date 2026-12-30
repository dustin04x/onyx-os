/* Kernel panic with register/backtrace/memory dump and ELF64 user core dumps. */
#include "coredump.h"
#include "alloc.h"
#include "idt.h"
#include "mem.h"
#include "paging.h"
#include "process.h"
#include "serial.h"
#include "user.h"
#include "vfs.h"

struct elf64_ehdr_core {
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

struct elf64_phdr_core {
    uint32_t p_type;
    uint32_t p_flags;
    uint64_t p_offset;
    uint64_t p_vaddr;
    uint64_t p_paddr;
    uint64_t p_filesz;
    uint64_t p_memsz;
    uint64_t p_align;
} __attribute__((packed));

struct onyx_core_note {
    uint64_t pid;
    uint64_t vector;
    uint64_t error_code;
    uint64_t rip;
    uint64_t rsp;
    uint64_t rflags;
    uint64_t rax, rbx, rcx, rdx;
    uint64_t rsi, rdi, rbp;
    uint64_t r8, r9, r10, r11, r12, r13, r14, r15;
} __attribute__((packed));

__attribute__((noreturn))
void kpanic(const char *msg)
{
    __asm__ volatile("cli");
    serial_write("\n=== KERNEL PANIC ===\n");
    serial_write("Reason: ");
    serial_write(msg ? msg : "unknown");
    serial_write("\n");

    uint64_t cr2 = 0, cr3 = 0, rsp = 0, rbp = 0;
    __asm__ volatile("mov %%cr2, %0" : "=r"(cr2));
    __asm__ volatile("mov %%cr3, %0" : "=r"(cr3));
    __asm__ volatile("mov %%rsp, %0" : "=r"(rsp));
    __asm__ volatile("mov %%rbp, %0" : "=r"(rbp));

    serial_write("CR2="); serial_write_hex(cr2);
    serial_write(" CR3="); serial_write_hex(cr3);
    serial_write(" RSP="); serial_write_hex(rsp);
    serial_write(" RBP="); serial_write_hex(rbp);
    serial_write("\n");

    struct alloc_stats st;
    alloc_get_stats(&st);
    serial_write("Memory: total_pages="); serial_write_dec(st.total_pages);
    serial_write(" free_pages="); serial_write_dec(st.free_pages);
    serial_write(" slab_pages="); serial_write_dec(st.slab_pages);
    serial_write("\nBacktrace:\n");

    uint64_t *fp = (uint64_t *)(uintptr_t)rbp;
    for (int depth = 0; depth < 16 && fp; depth++) {
        uint64_t pa = 0;
        if ((uint64_t)(uintptr_t)fp < 0xffffffff80000000ULL ||
            paging_virt_to_phys((uint64_t)(uintptr_t)fp, &pa) != 0)
            break;
        uint64_t ret_rip = fp[1];
        uint64_t next_fp = fp[0];
        serial_write("  #");
        serial_write_dec((uint64_t)depth);
        serial_write(" ");
        serial_write_hex(ret_rip);
        serial_write("\n");
        if (next_fp <= (uint64_t)(uintptr_t)fp)
            break;
        fp = (uint64_t *)(uintptr_t)next_fp;
    }

    serial_halt_forever();
}

void coredump_write_user(const struct process *proc, const struct trap_frame *frame)
{
    if (!frame)
        return;

    uint64_t stack_page = frame->rsp & ~(PAGE_SIZE_4K - 1);
    uint8_t stack_buf[2048];
    uint64_t copy_va = frame->rsp;
    if (copy_va + sizeof(stack_buf) > stack_page + PAGE_SIZE_4K)
        copy_va = (stack_page + PAGE_SIZE_4K) - sizeof(stack_buf);
    int has_stack = (user_copy_from_user(stack_buf, copy_va, sizeof(stack_buf)) == 0);

    size_t hdr_size = sizeof(struct elf64_ehdr_core) +
                      (has_stack ? 2 : 1) * sizeof(struct elf64_phdr_core);
    size_t note_off = hdr_size;
    size_t note_size = sizeof(struct onyx_core_note);
    size_t stack_off = note_off + note_size;
    size_t total_size = stack_off + (has_stack ? sizeof(stack_buf) : 0);

    uint8_t *dump = (uint8_t *)kmalloc(total_size);
    if (!dump)
        return;
    memset(dump, 0, total_size);

    struct elf64_ehdr_core *eh = (struct elf64_ehdr_core *)dump;
    eh->e_ident[0] = 0x7F; eh->e_ident[1] = 'E';
    eh->e_ident[2] = 'L';  eh->e_ident[3] = 'F';
    eh->e_ident[4] = 2;    eh->e_ident[5] = 1;
    eh->e_ident[6] = 1;
    eh->e_type = 4; /* ET_CORE */
    eh->e_machine = 62; /* EM_X86_64 */
    eh->e_version = 1;
    eh->e_phoff = sizeof(struct elf64_ehdr_core);
    eh->e_ehsize = sizeof(struct elf64_ehdr_core);
    eh->e_phentsize = sizeof(struct elf64_phdr_core);
    eh->e_phnum = has_stack ? 2 : 1;

    struct elf64_phdr_core *ph = (struct elf64_phdr_core *)(eh + 1);
    ph[0].p_type = 4; /* PT_NOTE */
    ph[0].p_offset = note_off;
    ph[0].p_filesz = note_size;

    if (has_stack) {
        ph[1].p_type = 1; /* PT_LOAD */
        ph[1].p_flags = 6; /* PF_R | PF_W */
        ph[1].p_offset = stack_off;
        ph[1].p_vaddr = copy_va;
        ph[1].p_filesz = sizeof(stack_buf);
        ph[1].p_memsz = sizeof(stack_buf);
        ph[1].p_align = PAGE_SIZE_4K;
        memcpy(dump + stack_off, stack_buf, sizeof(stack_buf));
    }

    struct onyx_core_note *note = (struct onyx_core_note *)(dump + note_off);
    note->pid = proc ? proc->pid : 0;
    note->vector = frame->vector;
    note->error_code = frame->error_code;
    note->rip = frame->rip;
    note->rsp = frame->rsp;
    note->rflags = frame->rflags;
    note->rax = frame->rax; note->rbx = frame->rbx;
    note->rcx = frame->rcx; note->rdx = frame->rdx;
    note->rsi = frame->rsi; note->rdi = frame->rdi;
    note->rbp = frame->rbp;
    note->r8  = frame->r8;  note->r9  = frame->r9;
    note->r10 = frame->r10; note->r11 = frame->r11;
    note->r12 = frame->r12; note->r13 = frame->r13;
    note->r14 = frame->r14; note->r15 = frame->r15;

    struct onyx_stat st;
    const char *path = (vfs_stat("/disk", &st) == 0) ? "/disk/CORE.ELF" : "/core.elf";
    if (vfs_create_file(path) == 0 && vfs_truncate_path(path) == 0 &&
        vfs_write_file(path, dump, total_size, 0) == 0) {
        serial_write("coredump: wrote ");
        serial_write(path);
        serial_write(" (");
        serial_write_dec(total_size);
        serial_write(" bytes)\n");
    }

    kfree(dump);
}
