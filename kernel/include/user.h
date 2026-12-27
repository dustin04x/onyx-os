/* Ring-3 ELF loader, syscall helpers and user process lifecycle. */
#ifndef ONYX_USER_H
#define ONYX_USER_H

#include <stdint.h>
#include <stddef.h>

struct bootinfo;

/* Load and run /init.elf from the VFS in ring 3. Returns the exit status
 * (or -1 if loading failed). */
int user_run(const struct bootinfo *info);
void syscall_reset(void);

/* Helpers used by the syscall dispatcher. */
int user_copy_string(uint64_t user_va, char *dst, size_t cap);
int user_validate(uint64_t user_va, size_t len, int write);

/* Assembly trampolines (user_switch.S). */
int64_t user_enter_asm(uint64_t rip, uint64_t rsp);
void user_exit_asm(void) __attribute__((noreturn));

extern uint64_t g_user_kernel_rsp;
extern int64_t g_user_exit_status;

#endif /* ONYX_USER_H */
