/* Low-level CPU structures and descriptor-table load helpers. */
#ifndef IRONCORE_CPU_H
#define IRONCORE_CPU_H

#include <stdint.h>

struct gdtr {
    uint16_t limit;
    uint64_t base;
} __attribute__((packed));

struct idtr {
    uint16_t limit;
    uint64_t base;
} __attribute__((packed));

/* Loads the GDT, reloads DS/ES/FS/GS/SS and CS (via lretq), then LTR 0x18. */
void cpu_load_gdt(const struct gdtr *desc);
void cpu_load_idt(const struct idtr *desc);

#endif
