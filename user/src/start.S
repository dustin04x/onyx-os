/* Userland entry point: align stack, call main(), then SYS_EXIT. */
    .section .text.start, "ax", @progbits
    .global _start
    .type _start, @function
_start:
    cld
    xorl %ebp, %ebp
    andq $-16, %rsp
    call main
    movl %eax, %edi
    movl $2, %eax          /* SYS_EXIT */
    int $0x80
.Lhalt:
    hlt
    jmp .Lhalt
    .size _start, . - _start

    .section .note.GNU-stack, "", @progbits
