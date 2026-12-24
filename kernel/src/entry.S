/* Minimal M1 entry point: prove that Limine can load and enter the kernel.
 * Stack setup and serial output arrive in M2.
 */

    .section .text
    .global kernel_entry
    .type kernel_entry, @function
kernel_entry:
    cli
.Lhalt:
    hlt
    jmp .Lhalt
    .size kernel_entry, . - kernel_entry

    .section .note.GNU-stack, "", @progbits
