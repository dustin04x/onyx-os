/* Descriptor table loads and exception entry stubs.
 * Interrupts remain disabled; only CPU exceptions are routed through the IDT.
 */
    .section .text

    .global cpu_load_gdt
    .type cpu_load_gdt, @function
cpu_load_gdt:
    lgdt (%rdi)
    mov $0x10, %ax
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %fs
    mov %ax, %gs
    mov %ax, %ss
    pushq $0x08
    leaq .Lgdt_cs_reloaded(%rip), %rax
    pushq %rax
    lretq
.Lgdt_cs_reloaded:
    mov $0x18, %ax
    ltr %ax
    ret
    .size cpu_load_gdt, . - cpu_load_gdt

    .global cpu_load_idt
    .type cpu_load_idt, @function
cpu_load_idt:
    lidt (%rdi)
    ret
    .size cpu_load_idt, . - cpu_load_idt

    /* Stubs for vectors where the CPU does NOT push an error code. */
    .macro ISR_NOERR num
    .global isr_stub_\num
    .type isr_stub_\num, @function
isr_stub_\num:
    pushq $0
    pushq $\num
    jmp isr_common
    .size isr_stub_\num, . - isr_stub_\num
    .endm

    /* Stubs for vectors where the CPU already pushed an error code:
     * 8, 10, 11, 12, 13, 14, 17, 21, 29, 30. */
    .macro ISR_ERR num
    .global isr_stub_\num
    .type isr_stub_\num, @function
isr_stub_\num:
    pushq $\num
    jmp isr_common
    .size isr_stub_\num, . - isr_stub_\num
    .endm

    ISR_NOERR 0
    ISR_NOERR 1
    ISR_NOERR 2
    ISR_NOERR 3
    ISR_NOERR 4
    ISR_NOERR 5
    ISR_NOERR 6
    ISR_NOERR 7
    ISR_ERR   8
    ISR_NOERR 9
    ISR_ERR   10
    ISR_ERR   11
    ISR_ERR   12
    ISR_ERR   13
    ISR_ERR   14
    ISR_NOERR 15
    ISR_NOERR 16
    ISR_ERR   17
    ISR_NOERR 18
    ISR_NOERR 19
    ISR_NOERR 20
    ISR_ERR   21
    ISR_NOERR 22
    ISR_NOERR 23
    ISR_NOERR 24
    ISR_NOERR 25
    ISR_NOERR 26
    ISR_NOERR 27
    ISR_NOERR 28
    ISR_ERR   29
    ISR_ERR   30
    ISR_NOERR 31

    /* External IRQs 0..15 remapped to vectors 32..47. */
    ISR_NOERR 32
    ISR_NOERR 33
    ISR_NOERR 34
    ISR_NOERR 35
    ISR_NOERR 36
    ISR_NOERR 37
    ISR_NOERR 38
    ISR_NOERR 39
    ISR_NOERR 40
    ISR_NOERR 41
    ISR_NOERR 42
    ISR_NOERR 43
    ISR_NOERR 44
    ISR_NOERR 45
    ISR_NOERR 46
    ISR_NOERR 47

    /* Software syscall gate (int 0x80). */
    ISR_NOERR 128

    /* Common stub: frame layout matches struct trap_frame in idt.h.
     * Stack on entry (low -> high): vector, error_code, rip, cs, rflags,
     * rsp, ss. We push rax..r15 so r15 ends up at the lowest address.
     * interrupt_dispatch may modify the saved frame (syscall return value or
     * switching the return RIP/CS/RSP/SS); we then restore and iretq. */
    .type isr_common, @function
isr_common:
    pushq %rax
    pushq %rbx
    pushq %rcx
    pushq %rdx
    pushq %rsi
    pushq %rdi
    pushq %rbp
    pushq %r8
    pushq %r9
    pushq %r10
    pushq %r11
    pushq %r12
    pushq %r13
    pushq %r14
    pushq %r15

    movq %rsp, %rdi
    cld
    movq %rsp, %r12        /* save frame pointer (callee-saved across C call) */
    andq $-16, %rsp
    call interrupt_dispatch
    movq %r12, %rsp

    popq %r15
    popq %r14
    popq %r13
    popq %r12
    popq %r11
    popq %r10
    popq %r9
    popq %r8
    popq %rbp
    popq %rdi
    popq %rsi
    popq %rdx
    popq %rcx
    popq %rbx
    popq %rax
    addq $16, %rsp          /* discard vector + error_code */
    iretq
    .size isr_common, . - isr_common

    .section .rodata
    .balign 8
    .global isr_stub_table
isr_stub_table:
    .quad isr_stub_0,  isr_stub_1,  isr_stub_2,  isr_stub_3
    .quad isr_stub_4,  isr_stub_5,  isr_stub_6,  isr_stub_7
    .quad isr_stub_8,  isr_stub_9,  isr_stub_10, isr_stub_11
    .quad isr_stub_12, isr_stub_13, isr_stub_14, isr_stub_15
    .quad isr_stub_16, isr_stub_17, isr_stub_18, isr_stub_19
    .quad isr_stub_20, isr_stub_21, isr_stub_22, isr_stub_23
    .quad isr_stub_24, isr_stub_25, isr_stub_26, isr_stub_27
    .quad isr_stub_28, isr_stub_29, isr_stub_30, isr_stub_31
    .quad isr_stub_32, isr_stub_33, isr_stub_34, isr_stub_35
    .quad isr_stub_36, isr_stub_37, isr_stub_38, isr_stub_39
    .quad isr_stub_40, isr_stub_41, isr_stub_42, isr_stub_43
    .quad isr_stub_44, isr_stub_45, isr_stub_46, isr_stub_47

    .section .note.GNU-stack, "", @progbits
