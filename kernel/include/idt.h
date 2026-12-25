/* Interrupt descriptor table, exception trap frame and dispatcher. */
#ifndef IRONCORE_IDT_H
#define IRONCORE_IDT_H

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
void trap_dispatch(struct trap_frame *frame) __attribute__((noreturn));

#endif
