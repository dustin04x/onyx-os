/* IRONCORE kernel ELF layout for Limine base revision 6.
 *
 * The executable is linked in the higher half. Limine loads the PT_LOAD
 * segments and honours the ELF entry point. Request markers and request
 * structs are kept in .limine_requests between the start/end markers; the
 * base revision tag lives in that same region.
 */

OUTPUT_FORMAT(elf64-x86-64)
ENTRY(kernel_entry)

PHDRS
{
    text PT_LOAD FLAGS((1 << 0) | (1 << 2));       /* R E */
    rodata PT_LOAD FLAGS((1 << 2));                 /* R   */
    data PT_LOAD FLAGS((1 << 1) | (1 << 2));       /* R W */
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
    } :rodata

    /* Kept between the Limine scan markers; no unrelated data in here. */
    .limine_requests : {
        KEEP(*(.limine_requests_start))
        KEEP(*(.limine_requests))
        KEEP(*(.limine_requests_end))
    } :rodata

    .data : {
        *(.data .data.*)
    } :data

    .bss : {
        __bss_start = .;
        *(.bss .bss.*)
        *(COMMON)
        __bss_end = .;
    } :data

    __kernel_end = .;

    /DISCARD/ : {
        *(.eh_frame)
        *(.note .note.*)
        *(.comment)
    }
}
