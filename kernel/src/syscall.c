/* System call dispatch for int 0x80 (ring 3 ABI).
 * rax = syscall number, rdi/rsi/rdx = arguments, return value in rax. */
#include <stdint.h>

#include "idt.h"

void syscall_dispatch(struct trap_frame *frame)
{
    /* Phase 2 implements the real table; until then report ENOSYS. */
    frame->rax = (uint64_t)-38;
}
