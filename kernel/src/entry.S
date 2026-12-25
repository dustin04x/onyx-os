/* BAREMETAL: ONYX kernel entry point.
 *
 * Limine enters here on its own boot stack with interrupts in an unspecified
 * state. We clear .bss while still on the boot stack, switch to the kernel
 * stack that lives inside .bss (and was just zeroed), and call kmain.
 * Nothing from Limine's stack is used after the switch.
 */
    .section .text
    .global kernel_entry
    .type kernel_entry, @function
kernel_entry:
    cli
    cld
    /* Zero .bss: [__bss_start, __bss_end). */
    lea __bss_start(%rip), %rdi
    lea __bss_end(%rip), %rcx
    sub %rdi, %rcx
    xor %eax, %eax
    rep stosb

    /* Switch to the 16-byte aligned top of the kernel stack. */
    lea kernel_stack_top(%rip), %rsp
    and $-16, %rsp
    xor %rbp, %rbp
    call kmain

.Lhalt:
    cli
    hlt
    jmp .Lhalt
    .size kernel_entry, . - kernel_entry

    .section .bss
    .balign 16
    .global kernel_stack_bottom
kernel_stack_bottom:
    .skip 16384
    .global kernel_stack_top
kernel_stack_top:

    .section .note.GNU-stack, "", @progbits
