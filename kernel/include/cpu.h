/* Low-level CPU structures and descriptor-table load helpers. */
#ifndef ONYX_CPU_H
#define ONYX_CPU_H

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

void cpu_detect_smep_smap(void);
void cpu_enable_smep_smap(void);
void cpu_enable_fpu_sse(void);
void cpu_fpu_save(void *buf512);
void cpu_fpu_restore(const void *buf512);
void cpu_fpu_init_state(void *buf512);
int cpu_smap_enabled(void);
void cpu_smap_begin(void);
void cpu_smap_end(void);
uint64_t cpu_entropy64(void);
void cpu_init_canary(void);

#endif
