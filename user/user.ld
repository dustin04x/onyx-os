/* Userspace ELF at 0x400000 (single image, page-separated segments). */
ENTRY(_start)

SECTIONS {
    . = 0x400000;
    .text : {
        *(.text.start)
        *(.text*)
    }
    .rodata ALIGN(0x1000) : {
        *(.rodata*)
    }
    .data ALIGN(0x1000) : {
        *(.data*)
    }
    .bss ALIGN(0x1000) : {
        *(.bss*)
        *(COMMON)
    }
    /DISCARD/ : {
        *(.comment)
        *(.eh_frame*)
        *(.note*)
    }
}
