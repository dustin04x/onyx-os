/* Interrupt descriptor table, exception trap frame and dispatcher. */
#ifndef ONYX_IDT_H
#define ONYX_IDT_H

#include <stdint.h>

/* Stack layout built by the assembly stub + CPU.
 * cpu.S pushes rax...r15 in that order, so the lowest address holds r15. */
struct trap_frame {
    uint64_t r15, r14, r13, r12, r11, r10, r9, r8;
    uint64_t rbp, rdi, rsi, rdx, rcx, rbx, rax;
    uint64_t vector;
    uint64_t error_code;
    uint64_t rip;
    uint64_t cs;
    uint64_t rflags;
    uint64_t rsp;
    uint64_t ss;
};

void idt_init(void);
void interrupt_dispatch(struct trap_frame *frame);
void trap_dispatch(struct trap_frame *frame) __attribute__((noreturn));

/* Syscall handler invoked for vector 0x80; returns normally after modifying
 * the saved frame (typically rax). */
void syscall_dispatch(struct trap_frame *frame);

/* Boot-time recoverable #PF probe for W^X self-testing. */
void idt_pf_probe_begin(uint64_t expected_cr2, uint64_t recover_rip);
int idt_pf_probe_end(uint64_t *err_out, uint64_t *cr2_out);

#endif
