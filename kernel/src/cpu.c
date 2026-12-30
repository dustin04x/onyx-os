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

void cpu_enable_smep_smap(void)
{
    if (cpu_has_smep()) {
        uint64_t cr4;
        __asm__ volatile("mov %%cr4, %0" : "=r"(cr4));
        cr4 |= (1ULL << 20);
        __asm__ volatile("mov %0, %%cr4" : : "r"(cr4) : "memory");
        serial_write("smep ok\n");
    } else {
        serial_write("smep skip\n");
    }
    if (cpu_has_smap()) {
        /* SMAP detected but deferred: the kernel accesses user memory
         * directly in syscall.c without stac/clac wrappers. Enabling SMAP
         * now would fault on those accesses. */
        serial_write("smap detected (deferred)\n");
    } else {
        serial_write("smap skip\n");
    }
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
