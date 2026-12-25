/* BAREMETAL: ONYX kernel ELF layout for Limine base revision 6.
 *
 * The executable is linked in the higher half. Limine loads the PT_LOAD
 * segments and honours the ELF entry point.
 *
 * IMPORTANT: everything lives in ONE RWE PT_LOAD segment. Limine rejects an
 * ELF whose WA .limine_requests section (start marker, base revision tag,
 * request structs, end marker) lands in a read-only segment; a split
 * R/RW/RWE layout fails with the CPU stuck in real mode (Limine never jumps
 * to the kernel). Verified by isolation builds: single RWE segment boots,
 * 3-segment layout does not.
 */

OUTPUT_FORMAT(elf64-x86-64)
ENTRY(kernel_entry)

PHDRS
{
    text PT_LOAD FLAGS((1 << 0) | (1 << 1) | (1 << 2));  /* R W E */
}

SECTIONS
{
    . = 0xffffffff80000000;
    __kernel_start = .;

    .text : {
        *(.text .text.*)
    } :text

    .rodata : {
        *(.rodata .rodata.*)
    } :text

    /* Kept between the Limine scan markers; no unrelated data in here. */
    .limine_requests : {
        KEEP(*(.limine_requests_start))
        KEEP(*(.limine_requests))
        KEEP(*(.limine_requests_end))
    } :text

    .data : {
        *(.data .data.*)
    } :text

    .bss : {
        __bss_start = .;
        *(.bss .bss.*)
        *(COMMON)
        __bss_end = .;
    } :text

    __kernel_end = .;

    /DISCARD/ : {
        *(.eh_frame)
        *(.note .note.*)
        *(.comment)
    }
}
