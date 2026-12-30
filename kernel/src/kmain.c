/* BAREMETAL: ONYX kernel main: serial banner, Limine base revision check, GDT/IDT,
 * boot info summary, exception selftests or the infinite CPU workload. */
#include <stdint.h>

#include "bootinfo.h"
#include "cpu.h"
#include "gdt.h"
#include "idt.h"
#include "klog.h"
#include "onyx.h"
#include "limine.h"
#include "paging.h"
#include "process.h"
#include "selftest.h"
#include "serial.h"
#include "workload.h"

/* Limine request markers/requests live in dedicated linker sections so the
 * bootloader's scan finds them and nothing else lands in that range. */
__attribute__((used, section(".limine_requests_start")))
static volatile uint64_t limine_requests_start_marker[4] =
    LIMINE_REQUESTS_START_MARKER;

__attribute__((used, section(".limine_requests")))
static volatile uint64_t limine_base_revision[3] =
    LIMINE_BASE_REVISION(ONYX_LIMINE_BASE_REVISION);

__attribute__((used, section(".limine_requests_end")))
static volatile uint64_t limine_requests_end_marker[2] =
    LIMINE_REQUESTS_END_MARKER;

void kmain(void)
{
    serial_init();
    klog_init();
    serial_write(ONYX_NAME " version " ONYX_VERSION " serial boot\n");

    if (!LIMINE_BASE_REVISION_SUPPORTED(limine_base_revision)) {
        serial_write("ERROR: Limine base revision ");
        serial_write_dec(ONYX_LIMINE_BASE_REVISION);
        serial_write(" not supported\n");
        serial_halt_forever();
    }
    serial_write("Limine base revision supported: ");
    serial_write_dec(ONYX_LIMINE_BASE_REVISION);
    serial_write("\n");

    gdt_init();
    serial_write("GDT loaded (code=0x08 data=0x10 tss=0x18)\n");

    idt_init();
    serial_write("IDT loaded (256 entries, exceptions 0-31, IRQs 32-47, "
                 "syscall 0x80, #DF=IST1)\n");
    serial_write("PIC masked; interrupts disabled until paging\n");

    cpu_detect_smep_smap();
    cpu_enable_smep_smap();
    cpu_enable_fpu_sse();
    cpu_init_canary();

    struct bootinfo info;
    bootinfo_collect(&info);
    bootinfo_print(&info);

    process_init();
    if (process_table_check() != 0) {
        serial_write("ERROR: process table self-check failed\n");
        serial_halt_forever();
    }

    serial_write(ONYX_NAME " serial boot OK\n");

#ifdef ONYX_SELFTEST_UD
    selftest_ud2();
#elif defined(ONYX_SELFTEST_GP)
    selftest_gp();
#else
    /* Enable ONYX page tables, switch stacks, and enter the workload loop.
     * paging_init never returns. */
    paging_init(&info);
#endif
}
