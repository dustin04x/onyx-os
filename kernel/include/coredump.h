/* Kernel panic with register/backtrace/memory dump and ELF64 user core dumps. */
#ifndef ONYX_COREDUMP_H
#define ONYX_COREDUMP_H

#include <stdint.h>

struct trap_frame;
struct process;

__attribute__((noreturn))
void kpanic(const char *msg);

/* Write an ELF64 ET_CORE dump for a crashed ring-3 process. */
void coredump_write_user(const struct process *proc, const struct trap_frame *frame);

#endif /* ONYX_COREDUMP_H */
