/* BAREMETAL: ONYX process model (single-process stage).
 *
 * PR2 introduces process state, a static process table and a current-process
 * pointer without changing the existing single ring-3 init flow. Process and
 * task are intentionally collapsed into one struct until a scheduler needs
 * separate kernel-thread state.
 *
 * Invariants:
 *  - Only entries in the table defined by process.c are valid struct process
 *    pointers.
 *  - A slot has PROCESS_STATE_UNUSED iff its pid is PROCESS_PID_INVALID, and
 *    unused slots are fully zeroed.
 *  - Live entries have a non-zero, unique pid and a NUL-terminated name.
 *  - exit_status is meaningful only when state == PROCESS_STATE_EXITED.
 *  - At most one process is PROCESS_STATE_RUNNING, and it is exactly the one
 *    returned by process_current(). process_current() is NULL while the kernel
 *    runs outside a process.
 */
#ifndef ONYX_PROCESS_H
#define ONYX_PROCESS_H

#include <stdint.h>

#include "idt.h" /* struct trap_frame, for saved ring-3 context */

#define MAX_PROCESSES       16
#define PROCESS_NAME_MAX    32
#define PROCESS_PID_INVALID 0ULL
#define PROCESS_PID_INIT    1ULL

enum process_state {
    PROCESS_STATE_UNUSED  = 0,
    PROCESS_STATE_READY   = 1,
    PROCESS_STATE_RUNNING = 2,
    PROCESS_STATE_EXITED  = 3,
    /* Blocked in sys_wait() until the waited-for child exits. */
    PROCESS_STATE_WAITING = 4,
    /* Stopped by SIGSTOP until SIGCONT. */
    PROCESS_STATE_STOPPED = 5,
};

#define PROC_PRIO_MAX 3
#define PROC_PRIO_DEFAULT 1

#define SIGKILL 9
#define SIGSEGV 11
#define SIGTERM 15
#define SIGCONT 18
#define SIGSTOP 19

/* Capability bits (no implicit root). */
#define CAP_FS_WRITE   (1U << 0)
#define CAP_PROC_SPAWN (1U << 1)
#define CAP_KILL       (1U << 2)
#define CAP_SYS_ADMIN  (1U << 3)
#define CAP_NET_RAW    (1U << 4)
#define CAP_ALL        (CAP_FS_WRITE | CAP_PROC_SPAWN | CAP_KILL | CAP_SYS_ADMIN | CAP_NET_RAW)

struct fd_table; /* defined by the per-process fd table work (PR4) */

struct process {
    /* Saved ring-3 context for a blocked/yielded process, so it can be
     * resumed with user_resume_asm(). Layout mirrors struct trap_frame (see
     * idt.h); user_resume_asm reads these fields directly at fixed offsets.
     * ctx_valid is 0 for a freshly created process (use user_enter_asm) and
     * 1 after it has blocked once (use user_resume_asm). */
    struct trap_frame saved_ctx;
    int ctx_valid;

    /* Identity and lifecycle. */
    uint64_t pid;
    uint64_t ppid;
    int64_t exit_status;
    enum process_state state;
    uint32_t argc;
    uint32_t envc;
    char name[PROCESS_NAME_MAX];

    /* Address-space root (PR3): physical PML4/CR3. 0 means the process shares
     * the current kernel/init page tables. */
    uint64_t cr3;

    /* Per-process fd table ownership slot (PR4). NULL means the process uses
     * the legacy shared global fd table in syscall.c. */
    struct fd_table *fd_table;

    /* User-space argv/envp layout (PR5). Zero until populated. */
    uint64_t argv_user;
    uint64_t envp_user;

    /* Ring-3 entry point and initial stack pointer (PR6), set by the ELF
     * loader so scheduler() can launch the process with user_enter_asm(). */
    uint64_t entry;
    uint64_t user_stack_top;

    /* Kernel stack metadata for a future scheduled process (PR6). Zero means
     * the process uses the current single kernel stack. */
    uint64_t kstack_base;
    uint64_t kstack_pages;

    /* pid a WAITING process is blocked on; meaningful only while state ==
     * PROCESS_STATE_WAITING. */
    uint64_t wait_pid;

    /* Preemptive priority scheduling, process group, signals, cwd, FPU/SSE. */
    uint64_t pgid;
    uint32_t pending_signals;
    uint32_t caps;
    uint64_t syscall_allow_mask;
    uint8_t priority;
    uint8_t quantum_left;
    int fpu_valid;
    uint8_t fpu_state[512] __attribute__((aligned(16)));
    char cwd[256];
};

/* Reset the process table and current pointer. Must run once during kernel
 * startup before any other process_* call. */
void process_init(void);

/* Allocate a READY process from a free table slot. ppid must be 0 (init) or an
 * existing pid. Returns NULL if the table is uninitialized, full, or the
 * arguments are invalid. */
struct process *process_create(uint64_t ppid, const char *name);

/* Release an allocated slot. Refuses NULL, pointers outside the table, unused
 * slots and the current process. */
int process_free(struct process *proc);

/* Look up a pid, including EXITED entries (needed by future wait()). Returns
 * NULL for pid 0 or unknown pids. */
struct process *process_find(uint64_t pid);

/* Current running process, or NULL while the kernel is not inside a process. */
struct process *process_current(void);

/* Make a READY process current and mark it RUNNING. Fails if another process
 * is already current or the process is not READY. */
int process_enter(struct process *proc);

/* Clear the current-process pointer (kernel is no longer inside a process).
 * Used by the syscall dispatcher when a process blocks or exits. */
void process_clear_current(void);

/* Mark the current process EXITED, store status, and clear current. Returns 0
 * on success, -1 if no RUNNING current process exists. */
int process_exit_current(int64_t status);

/* Verify table invariants listed above. Returns 0 when consistent, -1
 * otherwise. */
int process_table_check(void);

/* Cooperative scheduler (PR6). Runs READY processes from the ready list one
 * at a time, switching CR3 between them, until none remain. Returns the exit
 * status of the last process to exit, or 0 if none ran. Never returns while a
 * process is still runnable. */
int64_t scheduler(void);

/* Save the current ring-3 trap frame into proc so it can be resumed later.
 * Called from the syscall dispatcher while proc is current. */
void process_save_context(struct process *proc, const struct trap_frame *frame);

/* Send a signal to pid (or -pgid when pid < -1). Returns 0 or -1. */
int process_send_signal(int64_t target, int sig);

/* OOM killer: kill the largest non-init user process and free its memory. */
int process_oom_kill(void);

/* Mark proc READY and enqueue it (wake). Used when a waited-for child exits. */
void process_wake(struct process *proc);

/* Enqueue a READY process onto the scheduler ready list. */
int ready_enqueue(struct process *proc);

/* Dequeue the next READY process from the ready list, or NULL if empty. */
struct process *ready_dequeue(void);

#endif /* ONYX_PROCESS_H */
