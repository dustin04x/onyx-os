/* Userland entry point (crt0): read argc/argv/envp from stack, call main. */
    .section .text.start, "ax", @progbits
    .global _start
    .type _start, @function
_start:
    cld
    xorl %ebp, %ebp
    movq (%rsp), %rdi          /* argc */
    leaq 8(%rsp), %rsi         /* argv */
    movq %rdi, %rax
    incq %rax
    shlq $3, %rax
    leaq 8(%rsp,%rax), %rdx    /* envp */
    movq %rdx, environ(%rip)
    andq $-16, %rsp
    subq $8, %rsp              /* align for call */
    pushq %rdi
    pushq %rsi
    pushq %rdx
    call __onyx_init_canary
    popq %rdx
    popq %rsi
    popq %rdi
    call main
    movl %eax, %edi
    movl $2, %eax              /* SYS_EXIT */
    int $0x80
.Lhalt:
    hlt
    jmp .Lhalt
    .size _start, . - _start

    .section .note.GNU-stack, "", @progbits