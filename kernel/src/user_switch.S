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
