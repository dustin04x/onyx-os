/* Ring-3 entry and return trampoline.
 *
 * user_enter_asm(rip, rsp) saves the kernel callee-saved registers and stack
 * pointer, builds an iretq frame for ring 3 (user code 0x2b, user data 0x33,
 * IF=1), clears general-purpose registers, and drops to CPL3.
 * user_exit_asm() is called from the syscall handler on SYS_EXIT: it restores
 * the saved kernel stack and registers and returns to the C caller of
 * user_enter_asm with the exit status in rax.
 */
    .section .text

    .global user_enter_asm
    .type user_enter_asm, @function
user_enter_asm:
    pushq %rbp
    pushq %rbx
    pushq %r12
    pushq %r13
    pushq %r14
    pushq %r15
    movq %rsp, g_user_kernel_rsp(%rip)

    /* Build iretq stack frame: SS, RSP, RFLAGS, CS, RIP. */
    pushq $0x33
    pushq %rsi
    pushq $0x202
    pushq $0x2b
    pushq %rdi

    xorl %eax, %eax
    xorl %ebx, %ebx
    xorl %ecx, %ecx
    xorl %edx, %edx
    xorl %esi, %esi
    xorl %edi, %edi
    xorl %ebp, %ebp
    xorl %r8d, %r8d
    xorl %r9d, %r9d
    xorl %r10d, %r10d
    xorl %r11d, %r11d
    xorl %r12d, %r12d
    xorl %r13d, %r13d
    xorl %r14d, %r14d
    xorl %r15d, %r15d
    iretq
    .size user_enter_asm, . - user_enter_asm

    .global user_exit_asm
    .type user_exit_asm, @function
/* Restore the ring-3 context saved in proc->saved_ctx (a struct trap_frame at
 * struct process offset 0) and iretq back to CPL3. Entry: rdi = proc.
 * Returns to userspace at saved RIP/RSP with saved GPRs; rax holds the value
 * the blocked syscall should return (set by the wake path, e.g. wait status).
 * The scheduler's callee-saved registers are preserved via g_user_kernel_rsp
 * so user_exit_asm can restore them when this process blocks again. */
    .global user_resume_asm
    .type user_resume_asm, @function
user_resume_asm:
    pushq %rbp
    pushq %rbx
    pushq %r12
    pushq %r13
    pushq %r14
    pushq %r15
    movq %rsp, g_user_kernel_rsp(%rip)

    /* rsi = base pointer to proc->saved_ctx (struct trap_frame at offset 0).
     * Restore every GPR except rsi (the base) using it; rsi is restored last
     * so it remains valid for all the memory reads above. Offsets mirror
     * struct trap_frame in kernel/include/idt.h. */
    movq %rdi, %rsi
    movq 0(%rsi), %r15
    movq 8(%rsi), %r14
    movq 16(%rsi), %r13
    movq 24(%rsi), %r12
    movq 32(%rsi), %r11
    movq 40(%rsi), %r10
    movq 48(%rsi), %r9
    movq 56(%rsi), %r8
    movq 64(%rsi), %rbp
    movq 72(%rsi), %rdi
    movq 88(%rsi), %rdx
    movq 96(%rsi), %rcx
    movq 104(%rsi), %rbx
    movq 112(%rsi), %rax

    /* Build the iretq frame: SS, RSP, RFLAGS, CS, RIP. */
    pushq 168(%rsi) /* ss */
    pushq 160(%rsi) /* rsp */
    pushq 152(%rsi) /* rflags */
    pushq 144(%rsi) /* cs */
    pushq 136(%rsi) /* rip */

    /* Restore saved rsi now that all memory reads are done. */
    movq 80(%rsi), %rsi

    iretq
    .size user_resume_asm, . - user_resume_asm

user_exit_asm:
    movq g_user_kernel_rsp(%rip), %rsp
    popq %r15
    popq %r14
    popq %r13
    popq %r12
    popq %rbx
    popq %rbp
    movq g_user_exit_status(%rip), %rax
    ret
    .size user_exit_asm, . - user_exit_asm

    .section .note.GNU-stack, "", @progbits
