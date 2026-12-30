/* Ring-3 ELF loader, syscall helpers and user process lifecycle. */
#ifndef ONYX_USER_H
#define ONYX_USER_H

#include <stdint.h>
#include <stddef.h>

struct bootinfo;
struct process;

/* Load and run /init.elf from the VFS in ring 3. Returns the exit status
 * (or -1 if loading failed). */
int user_run(const struct bootinfo *info);

/* Spawn a ring-3 program by VFS path as a new scheduled process. Returns the
 * new pid, or -1 on failure. Does not switch CR3 or make the process current;
 * the scheduler runs it later. */
int64_t user_spawn(const char *path);
void syscall_reset(void);

struct trap_frame;

/* Fork the current process, returning child pid in parent or -1 on error. */
int64_t user_fork(const struct trap_frame *frame);

/* Replace current process image with ELF at path and update trap_frame. */
int user_exec_replace(const char *path, struct trap_frame *frame);

/* Helpers used by the syscall dispatcher. */
int user_copy_string(uint64_t user_va, char *dst, size_t cap);
int user_validate(uint64_t user_va, size_t len, int write);

/* Safe user-memory accessors. Return 0 on success, -EFAULT if the user
 * pointer is invalid or the access cannot be completed. */
int user_copy_from_user(void *dst, uint64_t user_va, size_t len);
int user_copy_to_user(uint64_t user_va, const void *src, size_t len);

#define EFAULT 14

/* Assembly trampolines (user_switch.S). */
int64_t user_enter_asm(uint64_t rip, uint64_t rsp);
/* Restore a previously saved ring-3 context from proc and iretq to it. Used to
 * resume a process that blocked in sys_yield() or sys_wait(). */
int64_t user_resume_asm(struct process *proc) __attribute__((nonnull));
void user_exit_asm(void) __attribute__((noreturn));

extern uint64_t g_user_kernel_rsp;
extern int64_t g_user_exit_status;

#endif /* ONYX_USER_H */
