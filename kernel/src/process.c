/* Static process table and current-process pointer for BAREMETAL: ONYX.
 *
 * No scheduler exists yet: the single ring-3 init program is created as pid 1
 * and becomes current while it runs. Process state and pid 1's exit status
 * stay in the table after exit so future wait()/debugger work can inspect it.
 */
#include <stddef.h>
#include <stdint.h>

#include "fd.h"
#include "cpu.h"
#include "mem.h"
#include "paging.h"
#include "process.h"
#include "serial.h"
#include "user.h"

static struct process g_processes[MAX_PROCESSES];
static struct process *g_current;
static uint64_t g_next_pid = PROCESS_PID_INIT;
static int g_initialized;

/* Cooperative ready list (PR6). A simple bounded queue of READY processes. */
#define READY_MAX MAX_PROCESSES
static struct process *g_ready[READY_MAX];
static int g_ready_head;
static int g_ready_count;

int ready_enqueue(struct process *proc)
{
    if (!g_initialized || !proc)
        return -1;
    if (g_ready_count >= READY_MAX)
        return -1;
    int slot = (g_ready_head + g_ready_count) % READY_MAX;
    g_ready[slot] = proc;
    g_ready_count++;
    return 0;
}

struct process *ready_dequeue(void)
{
    if (!g_initialized || g_ready_count == 0)
        return NULL;

    /* Priority round-robin: pick the earliest READY process with the highest
     * priority value. */
    int best_offset = -1;
    int best_prio = -1;
    for (int i = 0; i < g_ready_count; i++) {
        int slot = (g_ready_head + i) % READY_MAX;
        struct process *cand = g_ready[slot];
        if (!cand || cand->state != PROCESS_STATE_READY)
            continue;
        if ((int)cand->priority > best_prio) {
            best_prio = (int)cand->priority;
            best_offset = i;
        }
    }
    if (best_offset < 0) {
        g_ready_count = 0;
        return NULL;
    }

    int chosen_slot = (g_ready_head + best_offset) % READY_MAX;
    struct process *proc = g_ready[chosen_slot];
    for (int i = best_offset; i > 0; i--) {
        int dst = (g_ready_head + i) % READY_MAX;
        int src = (g_ready_head + i - 1) % READY_MAX;
        g_ready[dst] = g_ready[src];
    }
    g_ready[g_ready_head] = NULL;
    g_ready_head = (g_ready_head + 1) % READY_MAX;
    g_ready_count--;
    return proc;
}

_Static_assert(MAX_PROCESSES > 0, "process table must have at least one slot");
_Static_assert(PROCESS_NAME_MAX > 1, "process name needs room for a terminator");
_Static_assert(PROCESS_PID_INVALID == 0ULL, "pid 0 is reserved as invalid");
_Static_assert(PROCESS_PID_INIT == 1ULL, "init pid must be 1");
_Static_assert(PROCESS_STATE_UNUSED == 0, "unused state must be zero");

/* Return the table index of proc, or -1 when proc is not a valid slot
 * pointer. Pointer arithmetic is done through uintptr_t to avoid comparing
 * pointers to unrelated objects. */
static int process_slot_index(const struct process *proc)
{
    uintptr_t base = (uintptr_t)&g_processes[0];
    uintptr_t end = base + sizeof(g_processes);
    uintptr_t addr = (uintptr_t)proc;

    if (!proc || addr < base || addr >= end)
        return -1;
    uintptr_t offset = addr - base;
    if (offset % sizeof(struct process) != 0)
        return -1;
    return (int)(offset / sizeof(struct process));
}

static int process_pid_in_use(uint64_t pid)
{
    if (pid == PROCESS_PID_INVALID)
        return 1;
    for (int i = 0; i < MAX_PROCESSES; i++) {
        if (g_processes[i].state != PROCESS_STATE_UNUSED &&
            g_processes[i].pid == pid)
            return 1;
    }
    return 0;
}

static void process_set_name(struct process *proc, const char *name)
{
    size_t i = 0;
    while (i + 1 < PROCESS_NAME_MAX && name[i] != '\0') {
        proc->name[i] = name[i];
        i++;
    }
    proc->name[i] = '\0';
}

static int process_slot_blank(const struct process *p)
{
    return p->pid == PROCESS_PID_INVALID &&
           p->ppid == 0 &&
           p->exit_status == 0 &&
           p->state == PROCESS_STATE_UNUSED &&
           p->argc == 0 &&
           p->envc == 0 &&
           p->name[0] == '\0' &&
           p->cr3 == 0 &&
           p->fd_table == NULL &&
           p->argv_user == 0 &&
           p->envp_user == 0 &&
           p->entry == 0 &&
           p->user_stack_top == 0 &&
           p->kstack_base == 0 &&
           p->kstack_pages == 0 &&
           p->wait_pid == 0 &&
           p->pgid == 0 &&
           p->pending_signals == 0 &&
           p->caps == 0 &&
           p->syscall_allow_mask == 0 &&
           p->priority == 0 &&
           p->quantum_left == 0 &&
           p->fpu_valid == 0 &&
           p->cwd[0] == '\0' &&
           p->saved_ctx.r15 == 0 &&
           p->saved_ctx.rip == 0 &&
           p->ctx_valid == 0;
}

void process_init(void)
{
    memset(g_processes, 0, sizeof(g_processes));
    g_current = NULL;
    g_next_pid = PROCESS_PID_INIT;
    g_initialized = 1;
}

struct process *process_create(uint64_t ppid, const char *name)
{
    if (!g_initialized || !name || name[0] == '\0')
        return NULL;
    if (ppid != PROCESS_PID_INVALID && !process_find(ppid))
        return NULL;

    struct process *slot = NULL;
    for (int i = 0; i < MAX_PROCESSES; i++) {
        if (g_processes[i].state == PROCESS_STATE_UNUSED &&
            g_processes[i].pid == PROCESS_PID_INVALID) {
            slot = &g_processes[i];
            break;
        }
    }
    if (!slot)
        return NULL;

    uint64_t pid = g_next_pid;
    if (pid == PROCESS_PID_INVALID)
        pid = PROCESS_PID_INIT;
    for (int tries = 0; tries <= MAX_PROCESSES; tries++) {
        if (!process_pid_in_use(pid))
            break;
        pid++;
        if (pid == PROCESS_PID_INVALID)
            pid = PROCESS_PID_INIT;
    }
    if (process_pid_in_use(pid))
        return NULL;

    memset(slot, 0, sizeof(*slot));
    slot->fd_table = fd_table_create();
    if (!slot->fd_table) {
        /* Leave the slot fully blank so the UNUSED invariant holds. */
        memset(slot, 0, sizeof(*slot));
        return NULL;
    }
    slot->pid = pid;
    slot->ppid = ppid;
    slot->pgid = pid;
    slot->caps = CAP_ALL;
    slot->syscall_allow_mask = ~0ULL;
    if (ppid != PROCESS_PID_INVALID) {
        struct process *parent = process_find(ppid);
        if (parent) {
            slot->pgid = parent->pgid;
            slot->caps = parent->caps;
            slot->syscall_allow_mask = parent->syscall_allow_mask;
            memcpy(slot->cwd, parent->cwd, sizeof(slot->cwd));
        }
    }
    if (slot->cwd[0] == '\0') {
        slot->cwd[0] = '/';
        slot->cwd[1] = '\0';
    }
    slot->priority = PROC_PRIO_DEFAULT;
    slot->quantum_left = (uint8_t)(1U + slot->priority);
    slot->state = PROCESS_STATE_READY;
    process_set_name(slot, name);

    uint64_t next = pid + 1;
    if (next == PROCESS_PID_INVALID)
        next = PROCESS_PID_INIT;
    g_next_pid = next;
    return slot;
}

int process_free(struct process *proc)
{
    if (!g_initialized)
        return -1;
    if (process_slot_index(proc) < 0)
        return -1;
    if (proc->state == PROCESS_STATE_UNUSED)
        return -1;
    if (proc == g_current)
        return -1;
    fd_table_destroy(proc->fd_table);
    proc->fd_table = NULL;
    if (proc->cr3 != 0) {
        paging_free_user_address_space(proc->cr3);
        proc->cr3 = 0;
    }
    memset(proc, 0, sizeof(*proc));
    return 0;
}

struct process *process_find(uint64_t pid)
{
    if (!g_initialized || pid == PROCESS_PID_INVALID)
        return NULL;
    for (int i = 0; i < MAX_PROCESSES; i++) {
        if (g_processes[i].state != PROCESS_STATE_UNUSED &&
            g_processes[i].pid == pid)
            return &g_processes[i];
    }
    return NULL;
}

struct process *process_current(void)
{
    return g_initialized ? g_current : NULL;
}

void process_clear_current(void)
{
    if (g_initialized)
        g_current = NULL;
}

int process_enter(struct process *proc)
{
    if (!g_initialized || !proc)
        return -1;
    if (process_slot_index(proc) < 0)
        return -1;
    if (proc != g_current && g_current != NULL)
        return -1;
    if (proc->state == PROCESS_STATE_RUNNING && proc == g_current)
        return 0;
    if (proc->state != PROCESS_STATE_READY)
        return -1;
    proc->state = PROCESS_STATE_RUNNING;
    proc->wait_pid = 0;
    proc->quantum_left = (uint8_t)(1U + proc->priority);
    g_current = proc;
    if (proc->cr3 != 0)
        paging_activate(proc->cr3);
    if (proc->fpu_valid)
        cpu_fpu_restore(proc->fpu_state);
    else {
        cpu_fpu_init_state(proc->fpu_state);
        proc->fpu_valid = 1;
    }
    return 0;
}

int process_exit_current(int64_t status)
{
    if (!g_initialized || !g_current)
        return -1;
    if (g_current->state != PROCESS_STATE_RUNNING)
        return -1;
    struct process *proc = g_current;
    proc->state = PROCESS_STATE_EXITED;
    proc->exit_status = status;
    g_current = NULL;
    paging_activate(paging_kernel_pml4_phys());

    /* Wake a parent blocked in sys_wait() on this pid so it can be resumed. */
    if (proc->ppid != PROCESS_PID_INVALID) {
        struct process *parent = process_find(proc->ppid);
        if (parent && parent->state == PROCESS_STATE_WAITING &&
            parent->wait_pid == proc->pid) {
            parent->saved_ctx.rax = (uint64_t)status;
            parent->ctx_valid = 1;
            parent->state = PROCESS_STATE_READY;
            (void)ready_enqueue(parent);
        }
    }
    return 0;
}

void process_save_context(struct process *proc, const struct trap_frame *frame)
{
    if (!g_initialized || !proc || !frame)
        return;
    proc->saved_ctx = *frame;
    proc->ctx_valid = 1;
    cpu_fpu_save(proc->fpu_state);
    proc->fpu_valid = 1;
}

static void process_terminate(struct process *proc, int64_t status)
{
    proc->state = PROCESS_STATE_EXITED;
    proc->exit_status = status;
    if (proc->ppid != PROCESS_PID_INVALID) {
        struct process *parent = process_find(proc->ppid);
        if (parent && parent->state == PROCESS_STATE_WAITING &&
            parent->wait_pid == proc->pid) {
            parent->saved_ctx.rax = (uint64_t)status;
            parent->ctx_valid = 1;
            parent->state = PROCESS_STATE_READY;
            (void)ready_enqueue(parent);
        }
    }
}

int process_send_signal(int64_t target, int sig)
{
    if (!g_initialized)
        return -1;
    if (sig != SIGKILL && sig != SIGTERM && sig != SIGSTOP &&
        sig != SIGCONT && sig != SIGSEGV)
        return -1;

    int delivered = 0;
    for (int i = 0; i < MAX_PROCESSES; i++) {
        struct process *p = &g_processes[i];
        if (p->state == PROCESS_STATE_UNUSED || p->state == PROCESS_STATE_EXITED)
            continue;
        int match = (target > 0 && p->pid == (uint64_t)target) ||
                    (target < -1 && p->pgid == (uint64_t)(-target));
        if (!match)
            continue;
        delivered = 1;

        if (sig == SIGSTOP) {
            if (p->state == PROCESS_STATE_READY || p->state == PROCESS_STATE_RUNNING)
                p->state = PROCESS_STATE_STOPPED;
        } else if (sig == SIGCONT) {
            if (p->state == PROCESS_STATE_STOPPED) {
                p->state = PROCESS_STATE_READY;
                (void)ready_enqueue(p);
            }
        } else if (sig == SIGKILL) {
            if (p != g_current)
                process_terminate(p, 128 + SIGKILL);
            else
                p->pending_signals |= (1U << SIGKILL);
        } else {
            p->pending_signals |= (1U << (unsigned)sig);
        }
    }
    return delivered ? 0 : -1;
}

int process_oom_kill(void)
{
    if (!g_initialized)
        return -1;

    struct process *victim = NULL;
    uint64_t max_pages = 0;
    for (int i = 0; i < MAX_PROCESSES; i++) {
        struct process *p = &g_processes[i];
        if (p->state == PROCESS_STATE_UNUSED ||
            p->state == PROCESS_STATE_EXITED ||
            p == g_current ||
            p->pid == PROCESS_PID_INIT)
            continue;
        uint64_t pages = paging_count_user_pages(p->cr3);
        if (!victim || pages > max_pages) {
            victim = p;
            max_pages = pages;
        }
    }
    if (!victim)
        return -1;

    serial_write("oom-killer: killed pid=");
    serial_write_dec(victim->pid);
    serial_write(" pages=");
    serial_write_dec(max_pages);
    serial_write("\n");

    process_terminate(victim, 128 + SIGKILL);
    if (victim->cr3 != 0) {
        paging_free_user_address_space(victim->cr3);
        victim->cr3 = 0;
    }
    return 0;
}

void process_wake(struct process *proc)
{
    if (!g_initialized || !proc)
        return;
    if (proc->state == PROCESS_STATE_WAITING) {
        proc->state = PROCESS_STATE_READY;
        (void)ready_enqueue(proc);
    }
}

int64_t scheduler(void)
{
    int64_t last_status = 0;
    for (;;) {
        struct process *p = ready_dequeue();
        if (!p)
            break;
        if (p->pending_signals & ((1U << SIGKILL) | (1U << SIGTERM))) {
            int sig = (p->pending_signals & (1U << SIGKILL)) ? SIGKILL : SIGTERM;
            process_terminate(p, 128 + sig);
            last_status = 128 + sig;
            continue;
        }
        if (process_enter(p) != 0)
            continue;

        int64_t status;
        if (p->ctx_valid)
            status = user_resume_asm(p);
        else
            status = user_enter_asm(p->entry, p->user_stack_top);

        last_status = status;
        if (p->state == PROCESS_STATE_EXITED) {
            serial_write("process ");
            serial_write_dec(p->pid);
            serial_write(" exited with status ");
            serial_write_dec((uint64_t)status);
            serial_write("\n");
        }

        g_current = NULL;
        paging_activate(paging_kernel_pml4_phys());

        /* A parent blocked in wait() for this pid was woken with the status
         * already in its saved rax, so it will not call wait() again to reap
         * the zombie.  Reap the child here after its exit line is logged. */
        if (p->state == PROCESS_STATE_EXITED &&
            p->ppid != PROCESS_PID_INVALID) {
            struct process *parent = process_find(p->ppid);
            if (parent && parent->wait_pid == p->pid &&
                parent->state == PROCESS_STATE_READY) {
                (void)process_free(p);
            }
        }
    }
    return last_status;
}

int process_table_check(void)
{
    if (!g_initialized)
        return -1;

    int running = 0;
    for (int i = 0; i < MAX_PROCESSES; i++) {
        const struct process *p = &g_processes[i];
        if (p->state == PROCESS_STATE_UNUSED) {
            if (!process_slot_blank(p))
                return -1;
            continue;
        }
        if (p->state != PROCESS_STATE_READY &&
            p->state != PROCESS_STATE_RUNNING &&
            p->state != PROCESS_STATE_EXITED &&
            p->state != PROCESS_STATE_WAITING &&
            p->state != PROCESS_STATE_STOPPED)
            return -1;
        if (p->pid == PROCESS_PID_INVALID)
            return -1;
        if (p->name[0] == '\0' || p->name[PROCESS_NAME_MAX - 1] != '\0')
            return -1;
        if (p->state != PROCESS_STATE_EXITED && p->exit_status != 0)
            return -1;
        if (p->state == PROCESS_STATE_RUNNING)
            running++;
        for (int j = 0; j < i; j++) {
            if (g_processes[j].state != PROCESS_STATE_UNUSED &&
                g_processes[j].pid == p->pid)
                return -1;
        }
    }

    if (running > 1)
        return -1;
    if (g_current) {
        if (process_slot_index(g_current) < 0)
            return -1;
        if (g_current->state != PROCESS_STATE_RUNNING)
            return -1;
        if (running != 1)
            return -1;
    } else if (running != 0) {
        return -1;
    }
    return 0;
}
