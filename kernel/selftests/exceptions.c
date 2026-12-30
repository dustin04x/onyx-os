/* BAREMETAL: ONYX adversarial exception selftests.
 *
 * Each function triggers one processor exception and halts through the common
 * trap dispatcher, which logs vector/error code/frame and "exception handler
 * halted". Built into separate kernel images by `make selftest` via the
 * ONYX_SELFTEST_* macros.
 *
 * selftest_ud2/selftest_gp run before paging is enabled (exceptions are not
 * maskable, so they fire with interrupts still disabled). selftest_pf runs from
 * paging_continuation() after the CR3 switch, so the null-page dereference is a
 * genuine not-present supervisor read fault (error code 0x0).
 */
#include "selftest.h"
#include "serial.h"

__attribute__((noreturn))
void selftest_ud2(void)
{
    serial_write("selftest: executing ud2 (#UD, no hardware error code)\n");
    __asm__ volatile("ud2");
    serial_halt_forever();
}

__attribute__((noreturn))
void selftest_gp(void)
{
    serial_write("selftest: loading invalid data segment selector 0x1234 (#GP)\n");
    __asm__ volatile("mov $0x1234, %%ax\n\tmov %%ax, %%ds" : : : "ax");
    serial_halt_forever();
}

__attribute__((noreturn))
void selftest_pf(void)
{
    serial_write("selftest: dereferencing unmapped page (#PF)\n");
    /* Virtual address 0 is unmapped in the higher-half page tables. */
    *(volatile uint64_t *)(uintptr_t)0 = 0;
    serial_halt_forever();
}
