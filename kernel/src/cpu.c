/* CPU feature detection (SMEP/SMAP) and stack canary support. */
#include <stdint.h>

#include "cpu.h"
#include "serial.h"

static int cpu_has_smep(void)
{
    uint32_t eax, ebx, ecx, edx;
    eax = 7; ecx = 0;
    __asm__ volatile("cpuid" : "=a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx) : "0"(eax), "2"(ecx));
    return (ebx & (1u << 7)) != 0;
}

static int cpu_has_smap(void)
{
    uint32_t eax, ebx, ecx, edx;
    eax = 7; ecx = 0;
    __asm__ volatile("cpuid" : "=a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx) : "0"(eax), "2"(ecx));
    return (ebx & (1u << 20)) != 0;
}

void cpu_detect_smep_smap(void)
{
    if (cpu_has_smep()) serial_write("smep supported\n");
    else serial_write("smep not supported (skip)\n");
    if (cpu_has_smap()) serial_write("smap supported\n");
    else serial_write("smap not supported (skip)\n");
}

static int g_smep_enabled;
static int g_smap_enabled;

void cpu_enable_smep_smap(void)
{
    if (cpu_has_smep()) {
        uint64_t cr4;
        __asm__ volatile("mov %%cr4, %0" : "=r"(cr4));
        cr4 |= (1ULL << 20);
        __asm__ volatile("mov %0, %%cr4" : : "r"(cr4) : "memory");
        g_smep_enabled = 1;
        serial_write("smep ok\n");
    } else {
        serial_write("smep skip\n");
    }
    if (cpu_has_smap()) {
        uint64_t cr4;
        __asm__ volatile("mov %%cr4, %0" : "=r"(cr4));
        cr4 |= (1ULL << 21);
        __asm__ volatile("mov %0, %%cr4" : : "r"(cr4) : "memory");
        g_smap_enabled = 1;
        serial_write("smap ok\n");
    } else {
        serial_write("smap skip\n");
    }
}

int cpu_smap_enabled(void)
{
    return g_smap_enabled;
}

void cpu_smap_begin(void)
{
    if (g_smap_enabled)
        __asm__ volatile(".byte 0x0f, 0x01, 0xcb" ::: "cc", "memory"); /* stac */
}

void cpu_smap_end(void)
{
    if (g_smap_enabled)
        __asm__ volatile(".byte 0x0f, 0x01, 0xca" ::: "cc", "memory"); /* clac */
}

static int cpu_has_rdrand(void)
{
    uint32_t eax = 1, ebx, ecx, edx;
    __asm__ volatile("cpuid" : "+a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx));
    return (ecx & (1u << 30)) != 0;
}

static uint64_t canary_value(void)
{
    uint64_t v = 0;
    if (cpu_has_rdrand()) {
        unsigned char ok = 0;
        __asm__ volatile("rdrand %0\n\tsetc %1" : "=r"(v), "=qm"(ok));
        if (ok && v != 0)
            return v;
    }
    uint32_t lo, hi;
    __asm__ volatile("rdtsc" : "=a"(lo), "=d"(hi));
    v = ((uint64_t)hi << 32) | lo;
    v ^= 0x5a5a5a5a5a5a5a5aULL;
    if (v == 0) v = 0xdeadbeefdeadbeefULL;
    return v;
}

uint64_t cpu_entropy64(void)
{
    return canary_value();
}

void cpu_enable_fpu_sse(void)
{
    uint64_t cr0, cr4;
    __asm__ volatile("mov %%cr0, %0" : "=r"(cr0));
    cr0 &= ~(1ULL << 2); /* Clear EM */
    cr0 |= (1ULL << 1);  /* Set MP */
    cr0 |= (1ULL << 5);  /* Set NE */
    __asm__ volatile("mov %0, %%cr0" : : "r"(cr0) : "memory");

    __asm__ volatile("mov %%cr4, %0" : "=r"(cr4));
    cr4 |= (1ULL << 9);  /* OSFXSR */
    cr4 |= (1ULL << 10); /* OSXMMEXCPT */
    __asm__ volatile("mov %0, %%cr4" : : "r"(cr4) : "memory");

    __asm__ volatile("fninit");
    serial_write("fpu/sse ok\n");
}

void cpu_fpu_save(void *buf512)
{
    __asm__ volatile("fxsave (%0)" : : "r"(buf512) : "memory");
}

void cpu_fpu_restore(const void *buf512)
{
    __asm__ volatile("fxrstor (%0)" : : "r"(buf512) : "memory");
}

void cpu_fpu_init_state(void *buf512)
{
    __asm__ volatile("fninit");
    cpu_fpu_save(buf512);
}

uint64_t __stack_chk_guard = 0;

void cpu_init_canary(void)
{
    __stack_chk_guard = canary_value();
    serial_write("canary ok\n");
}

void __stack_chk_fail(void)
{
    serial_write("stack canary corrupted\n");
    serial_halt_forever();
    __builtin_unreachable();
}
