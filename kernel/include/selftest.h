/* BAREMETAL: ONYX selftest framework hooks.
 *
 * Adversarial exception cases are compiled into separate kernel images via the
 * ONYX_SELFTEST_* macros and run once under QEMU by `make selftest`; each case
 * halts through serial_halt_forever(), either directly or via the common trap
 * dispatcher (idt.c:trap_dispatch), which prints the vector, error code, frame
 * and "exception handler halted".
 *
 *   ONYX_SELFTEST_UD        ud2, #UD vector 6, no hardware error code
 *   ONYX_SELFTEST_GP        invalid segment load, #GP vector 13
 *   ONYX_SELFTEST_PF        dereference unmapped page, #PF vector 14
 *   ONYX_SELFTEST_BIG_KERNEL pads .bss past 2 MiB (see paging.c)
 *
 * Normal images define none of these and boot the workload loop.
 */
#ifndef ONYX_SELFTEST_H
#define ONYX_SELFTEST_H

#include <stddef.h>
#include <stdint.h>

/* Run one compiled-in adversarial exception case. Does not return. */
__attribute__((noreturn)) void selftest_ud2(void);
__attribute__((noreturn)) void selftest_gp(void);
__attribute__((noreturn)) void selftest_pf(void);

#endif /* ONYX_SELFTEST_H */
