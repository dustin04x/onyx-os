/* Own GDT (null, kernel code, kernel data, 16-byte TSS descriptor) and TSS.
 * Interrupts stay disabled and the PIC is untouched (masked by Limine). */
#include <stdint.h>

#include "cpu.h"
#include "gdt.h"

/* 64-bit TSS layout: 104 bytes. iopb_offset >= limit means no I/O bitmap, so
 * every port access from ring 0 with IOPL=0 would fault if attempted. */
struct tss {
    uint32_t reserved0;
    uint64_t rsp0;
    uint64_t rsp1;
    uint64_t rsp2;
    uint64_t reserved1;
    uint64_t ist1;
    uint64_t ist2;
    uint64_t ist3;
    uint64_t ist4;
    uint64_t ist5;
    uint64_t ist6;
    uint64_t ist7;
    uint64_t reserved2;
    uint16_t reserved3;
    uint16_t iopb_offset;
} __attribute__((packed));

_Static_assert(sizeof(struct tss) == 104, "unexpected 64-bit TSS size");

/* 7 qwords: null, code 0x08, data 0x10, TSS descriptor 0x18 (two qwords). */
static uint64_t gdt[7] __attribute__((aligned(16)));
static struct tss tss __attribute__((aligned(16)));

/* Dedicated stack for the double-fault IST (IST1). */
static uint8_t ist1_stack[16384] __attribute__((aligned(16)));

/* Dedicated ring-0 stack used when privilege changes enter the kernel. */
static uint8_t tss_rsp0_stack[16384] __attribute__((aligned(16)));

static void tss_descriptor_set(uint64_t *slot, uint64_t base, uint32_t limit)
{
    uint64_t low = 0;

    low |= (uint64_t)(limit & 0xFFFFu);
    low |= (uint64_t)(base & 0xFFFFFFu) << 16;
    low |= (uint64_t)0x89u << 40; /* present, DPL0, available 64-bit TSS */
    low |= (uint64_t)((limit >> 16) & 0xFu) << 48;
    low |= (uint64_t)((base >> 24) & 0xFFu) << 56;

    slot[0] = low;
    slot[1] = base >> 32;
}

void gdt_init(void)
{
    /* Null descriptor. */
    gdt[0] = 0;

    /* 0x08: 64-bit kernel code, present, DPL0, L=1, G=1. */
    gdt[1] = 0x00AF9A000000FFFFULL;

    /* 0x10: kernel data, present, DPL0, G=1. */
    gdt[2] = 0x00CF92000000FFFFULL;

    /* 0x28 (index 5): 64-bit user code (DPL3, selector 0x2b). */
    gdt[5] = 0x00AFFA000000FFFFULL;

    /* 0x30 (index 6): user data (DPL3, selector 0x33). */
    gdt[6] = 0x00CFF2000000FFFFULL;

    /* Clear TSS (entry.S already zeroed .bss; this keeps it explicit). */
    uint8_t *raw = (uint8_t *)&tss;
    for (uint64_t i = 0; i < (uint64_t)sizeof(tss); i++)
        raw[i] = 0;

    tss.rsp0 = (uint64_t)(tss_rsp0_stack + sizeof(tss_rsp0_stack));
    tss.ist1 = (uint64_t)(ist1_stack + sizeof(ist1_stack));
    tss.iopb_offset = (uint16_t)sizeof(tss);

    tss_descriptor_set(&gdt[3], (uint64_t)&tss, (uint32_t)sizeof(tss) - 1);

    struct gdtr desc;
    desc.limit = (uint16_t)(sizeof(gdt) - 1);
    desc.base = (uint64_t)gdt;
    cpu_load_gdt(&desc);
}
