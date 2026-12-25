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

    /* Common stub: frame layout matches struct trap_frame in idt.h.
     * Stack on entry (low -> high): vector, error_code, rip, cs, rflags,
     * rsp, ss. We push rax..r15 so r15 ends up at the lowest address. */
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
    andq $-16, %rsp
    call trap_dispatch

.Lisr_halt:
    cli
    hlt
    jmp .Lisr_halt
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

    .section .note.GNU-stack, "", @progbits
