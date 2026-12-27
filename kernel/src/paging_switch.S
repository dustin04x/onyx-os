/* BAREMETAL: ONYX paging enable.
 *
 * Switches CR3 to a new page table and RSP to a new stack, then jumps to
 * paging_continuation (a higher-half VA mapped in the new page tables).
 *
 * Entry:  rdi = physical address of PML4
 *         rsi = new stack top (higher-half VA, 16-byte aligned)
 * Exit:   never (jumps to paging_continuation on the new stack)
 */
    .section .text
    .global paging_enable
    .type paging_enable, @function
paging_enable:
    mov %rdi, %cr3          /* load new PML4 physical address */
    mov %rsi, %rsp          /* switch to the new kernel stack */
    xor %rbp, %rbp          /* clear frame pointer on the new stack */
    jmp paging_continuation /* jump to higher-half continuation (new page tables) */
    .size paging_enable, . - paging_enable

    .section .note.GNU-stack, "", @progbits
