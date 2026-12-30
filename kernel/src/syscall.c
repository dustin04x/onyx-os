/* System call dispatch for int 0x80 (ring 3 ABI).
 * rax = syscall number, rdi/rsi/rdx = arguments, return value in rax. */
#include <stdint.h>

#include "cpu.h"
#include "fd.h"
#include "idt.h"
#include "irq.h"
#include "mem.h"
#include "paging.h"
#include "process.h"
#include "serial.h"
#include "trace.h"
#include "user.h"
#include "vfs.h"

#define SYS_WRITE    1
#define SYS_EXIT     2
#define SYS_TICKS    3
#define SYS_YIELD    4
#define SYS_GETPID   5
#define SYS_OPEN     6
#define SYS_READ     7
#define SYS_CLOSE    8
#define SYS_LSEEK    9
#define SYS_STAT    10
#define SYS_MKDIR   11
#define SYS_UNLINK  12
#define SYS_RMDIR   13
#define SYS_GETDENTS 14
#define SYS_GETCHAR 15
#define SYS_GETPPID 16
#define SYS_ABI_VERSION 17
#define SYS_TRACE      18
#define SYS_SPAWN   19
#define SYS_WAIT    20
#define SYS_FORK    21
#define SYS_EXEC    22
#define SYS_SETPGID 23
#define SYS_GETPGID 24
#define SYS_KILL    25
#define SYS_DUP     26
#define SYS_DUP2    27
#define SYS_PIPE    28
#define SYS_FCNTL   29
#define SYS_CHDIR   30
#define SYS_GETCWD  31
#define SYS_GETENTROPY 32
#define SYS_CAP_DROP   33
#define SYS_SECCOMP    34

#define EPERM  1
#define ENOSYS 38
#define EBADF  9
#define ECHILD 10
#define EPIPE  32
#define EINVAL 22
#define ENOENT 2
#define ESRCH  3
#define EACCES 13
#define EEXIST 17
#define ENOTDIR 20
#define EISDIR 21
#define EMFILE 24
#define ENOSPC 28
#define ENAMETOOLONG 36

static struct fd_table g_global_fd_table_storage;
static struct fd_table *g_global_fd_table = &g_global_fd_table_storage;

static struct fd_table *current_fd_table(void)
{
    struct process *p = process_current();
    if (p && p->fd_table)
        return p->fd_table;
    return g_global_fd_table;
}

static const char *current_cwd(void)
{
    struct process *p = process_current();
    if (p && p->cwd[0] == '/')
        return p->cwd;
    return "/";
}

static int copy_and_resolve_path(uint64_t path_va, char *out, size_t cap)
{
    char raw[VFS_PATH_MAX];
    if (user_copy_string(path_va, raw, sizeof(raw)) != 0)
        return -EINVAL;
    return vfs_resolve_path(current_cwd(), raw, out, cap);
}

static void reset_fds(void)
{
    fd_table_reset(g_global_fd_table);
}

static int64_t sys_write(uint64_t fd, uint64_t buf, uint64_t len)
{
    struct fd_table *t = current_fd_table();
    if (fd >= PROC_FD_MAX || !t->entries[fd].used)
        return -EBADF;
    if ((t->entries[fd].oflags & O_ACCMODE) == O_RDONLY)
        return -EBADF;
    if (len == 0)
        return 0;
    if (user_validate(buf, (size_t)len, 0) != 0)
        return -EFAULT;

    if (t->entries[fd].kind == FD_KIND_CONSOLE) {
        for (uint64_t i = 0; i < len; i++) {
            char c;
            if (user_copy_from_user(&c, buf + i, 1) != 0)
                return -EFAULT;
            serial_putc(c);
        }
        return (int64_t)len;
    }

    if (t->entries[fd].kind == FD_KIND_PIPE_W) {
        struct pipe_buf *p = t->entries[fd].pipe;
        if (!p || p->readers == 0)
            return -EPIPE;
        uint64_t written = 0;
        while (written < len && p->count < PIPE_BUF_SIZE) {
            char c;
            if (user_copy_from_user(&c, buf + written, 1) != 0)
                return -EFAULT;
            p->data[p->tail] = (uint8_t)c;
            p->tail = (p->tail + 1) % PIPE_BUF_SIZE;
            p->count++;
            written++;
        }
        return (int64_t)written;
    }

    if (t->entries[fd].kind != FD_KIND_FILE)
        return -EBADF;

    const struct vfs_file *file = t->entries[fd].file;
    if (!file)
        return -EBADF;

    if (t->entries[fd].oflags & O_APPEND)
        t->entries[fd].offset = file->size;

    /* Copy from user space in page-sized chunks and write at the fd offset. */
    char kbuf[PAGE_SIZE_4K];
    uint64_t offset = t->entries[fd].offset;
    uint64_t remaining = len;
    uint64_t src = buf;
    while (remaining > 0) {
        uint64_t chunk = remaining < PAGE_SIZE_4K ? remaining : PAGE_SIZE_4K;
        if (user_copy_from_user(kbuf, src, chunk) != 0)
            return -EFAULT;
        int rc = vfs_write_file(file->path, kbuf, chunk, offset);
        if (rc != 0)
            return (int64_t)rc;
        offset += chunk;
        src += chunk;
        remaining -= chunk;
    }
    t->entries[fd].offset = offset;
    return (int64_t)len;
}

static int current_has_cap(uint32_t cap)
{
    struct process *p = process_current();
    if (!p)
        return 1;
    return (p->caps & cap) == cap;
}

static int64_t sys_open(uint64_t path_va, uint64_t flags)
{
    char path[VFS_PATH_MAX];
    if (copy_and_resolve_path(path_va, path, sizeof(path)) != 0)
        return -EINVAL;
    /* Only the low access bits and the creation/modification flags we
     * implement are allowed. */
    if ((flags & O_ACCMODE) != O_RDONLY &&
        (flags & O_ACCMODE) != O_WRONLY &&
        (flags & O_ACCMODE) != O_RDWR)
        return -EINVAL;
    if (flags & ~(O_ACCMODE | O_CREAT | O_TRUNC | O_APPEND))
        return -EINVAL;
    if (((flags & O_ACCMODE) != O_RDONLY || (flags & (O_CREAT | O_TRUNC))) &&
        !current_has_cap(CAP_FS_WRITE))
        return -EPERM;

    const struct vfs_file *file = vfs_find(path);
    if (!file) {
        if (!(flags & O_CREAT))
            return -ENOENT;
        if (vfs_create_file(path) != 0)
            return -ENOSPC;
        file = vfs_find(path);
        if (!file)
            return -ENOSPC;
    }
    if ((flags & O_TRUNC) && vfs_truncate_path(path) != 0)
        return -EACCES; /* read-only module file cannot be truncated */

    struct fd_table *t = current_fd_table();
    int fd = fd_table_alloc(t, file, (uint32_t)flags);
    if (fd < 0)
        return -EMFILE;
    return fd;
}

static int64_t sys_read(uint64_t fd, uint64_t buf, uint64_t len)
{
    struct fd_table *t = current_fd_table();
    if (fd >= PROC_FD_MAX || !t->entries[fd].used)
        return -EBADF;
    if ((t->entries[fd].oflags & O_ACCMODE) == O_WRONLY)
        return -EBADF;
    if (len == 0)
        return 0;

    if (t->entries[fd].kind == FD_KIND_CONSOLE) {
        if (user_validate(buf, 1, 1) != 0)
            return -EFAULT;
        char c = (char)serial_getc();
        if (user_copy_to_user(buf, &c, 1) != 0)
            return -EFAULT;
        return 1;
    }

    if (t->entries[fd].kind == FD_KIND_PIPE_R) {
        struct pipe_buf *p = t->entries[fd].pipe;
        if (!p)
            return -EBADF;
        if (user_validate(buf, (size_t)len, 1) != 0)
            return -EFAULT;
        uint64_t read_n = 0;
        while (read_n < len && p->count > 0) {
            char c = (char)p->data[p->head];
            p->head = (p->head + 1) % PIPE_BUF_SIZE;
            p->count--;
            if (user_copy_to_user(buf + read_n, &c, 1) != 0)
                return -EFAULT;
            read_n++;
        }
        return (int64_t)read_n;
    }

    if (t->entries[fd].kind != FD_KIND_FILE)
        return -EBADF;

    const struct vfs_file *file = t->entries[fd].file;
    if (!file || t->entries[fd].offset >= file->size)
        return 0;
    uint64_t avail = file->size - t->entries[fd].offset;
    uint64_t n = len < avail ? len : avail;
    if (n == 0)
        return 0;
    if (user_validate(buf, (size_t)n, 1) != 0)
        return -EFAULT;
    if (file->data) {
        const uint8_t *src = (const uint8_t *)file->data + t->entries[fd].offset;
        if (user_copy_to_user(buf, src, (size_t)n) != 0)
            return -EFAULT;
    } else {
        char kbuf[PAGE_SIZE_4K];
        uint64_t off = t->entries[fd].offset;
        uint64_t done = 0;
        while (done < n) {
            uint64_t chunk = (n - done) < PAGE_SIZE_4K ? (n - done) : PAGE_SIZE_4K;
            uint64_t got = 0;
            if (vfs_read_file(file->path, kbuf, chunk, off + done, &got) != 0 || got == 0)
                break;
            if (user_copy_to_user(buf + done, kbuf, (size_t)got) != 0)
                return -EFAULT;
            done += got;
        }
        n = done;
    }
    t->entries[fd].offset += n;
    return (int64_t)n;
}

static int64_t sys_close(uint64_t fd)
{
    struct fd_table *t = current_fd_table();
    if (fd >= PROC_FD_MAX || !t->entries[fd].used)
        return -EBADF;
    (void)fd_table_close(t, (int)fd);
    return 0;
}

static int64_t sys_stat(uint64_t path_va, uint64_t stat_va)
{
    char path[VFS_PATH_MAX];
    if (copy_and_resolve_path(path_va, path, sizeof(path)) != 0)
        return -EINVAL;
    if (user_validate(stat_va, sizeof(struct onyx_stat), 1) != 0)
        return -EFAULT;
    struct onyx_stat st;
    memset(&st, 0, sizeof(st));
    if (vfs_stat(path, &st) != 0)
        return -ENOENT;
    if (user_copy_to_user(stat_va, &st, sizeof(st)) != 0)
        return -EFAULT;
    return 0;
}

static int64_t sys_mkdir(uint64_t path_va)
{
    if (!current_has_cap(CAP_FS_WRITE))
        return -EPERM;
    char path[VFS_PATH_MAX];
    if (copy_and_resolve_path(path_va, path, sizeof(path)) != 0)
        return -EINVAL;
    return vfs_mkdir_path(path);
}

static int64_t sys_unlink(uint64_t path_va)
{
    if (!current_has_cap(CAP_FS_WRITE))
        return -EPERM;
    char path[VFS_PATH_MAX];
    if (copy_and_resolve_path(path_va, path, sizeof(path)) != 0)
        return -EINVAL;
    return vfs_unlink_path(path);
}

static int64_t sys_rmdir(uint64_t path_va)
{
    if (!current_has_cap(CAP_FS_WRITE))
        return -EPERM;
    char path[VFS_PATH_MAX];
    if (copy_and_resolve_path(path_va, path, sizeof(path)) != 0)
        return -EINVAL;
    return vfs_rmdir_path(path);
}

static int64_t sys_getdents(uint64_t fd, uint64_t buf, uint64_t len)
{
    struct fd_table *t = current_fd_table();
    if (fd >= PROC_FD_MAX || !t->entries[fd].used)
        return -EBADF;
    if (user_validate(buf, (size_t)len, 1) != 0)
        return -EFAULT;
    if (len == 0)
        return 0;
    /* Read directory entries into a bounded internal buffer, capped at one
     * page. ramfs_getdents() itself never writes more than the size it is
     * given, so this cannot overflow. */
    char kbuf[PAGE_SIZE_4K];
    uint64_t read_len = len < PAGE_SIZE_4K ? len : PAGE_SIZE_4K;
    int n = vfs_getdents_path(current_cwd(), kbuf, read_len);
    if (n < 0)
        return (int64_t)n;
    if ((uint64_t)n > len)
        n = (int)len;
    if (user_copy_to_user(buf, kbuf, (size_t)n) != 0)
        return -EFAULT;
    return (int64_t)n;
}

static int64_t sys_getchar(void)
{
    return (int64_t)serial_getc();
}

/* Called by user_run() before entering ring 3. Resets the shared fd table;
 * process state is owned by process.c and must not be cleared here. */
void syscall_reset(void)
{
    reset_fds();
}

void syscall_dispatch(struct trap_frame *frame)
{
    uint64_t num = frame->rax;
    int64_t ret;

    struct process *cur_proc = process_current();
    if (cur_proc && num < 64 &&
        (cur_proc->syscall_allow_mask & (1ULL << num)) == 0) {
        trace_record(num, frame->rdi, frame->rsi, frame->rdx, -EPERM);
        frame->rax = (uint64_t)(-EPERM);
        return;
    }

    switch (num) {
    case SYS_WRITE:
        ret = sys_write(frame->rdi, frame->rsi, frame->rdx);
        break;
    case SYS_EXIT: {
        int64_t status = (int64_t)frame->rdi;
        (void)process_exit_current(status);
        g_user_exit_status = status;
        user_exit_asm();
        /* Unreachable. */
    }
    case SYS_TICKS:
        ret = (int64_t)timer_ticks();
        break;
    case SYS_YIELD: {
        /* Cooperatively give up the CPU: save our ring-3 context, mark
         * ourselves READY, enqueue, and switch to the next process. */
        struct process *cur = process_current();
        if (cur) {
            frame->rax = 0; /* yield returns 0 */
            process_save_context(cur, frame);
            cur->ctx_valid = 1;
            cur->state = PROCESS_STATE_READY;
            (void)ready_enqueue(cur);
            process_clear_current();
        }
        g_user_exit_status = 0;
        user_exit_asm();
        /* Unreachable. */
    }
    case SYS_GETPID: {
        const struct process *cur = process_current();
        ret = cur ? (int64_t)cur->pid : -1;
        break;
    }
    case SYS_OPEN:
        ret = sys_open(frame->rdi, frame->rsi);
        break;
    case SYS_READ:
        ret = sys_read(frame->rdi, frame->rsi, frame->rdx);
        break;
    case SYS_CLOSE:
        ret = sys_close(frame->rdi);
        break;
    case SYS_STAT:
        ret = sys_stat(frame->rdi, frame->rsi);
        break;
    case SYS_MKDIR:
        ret = sys_mkdir(frame->rdi);
        break;
    case SYS_UNLINK:
        ret = sys_unlink(frame->rdi);
        break;
    case SYS_RMDIR:
        ret = sys_rmdir(frame->rdi);
        break;
    case SYS_GETDENTS:
        ret = sys_getdents(frame->rdi, frame->rsi, frame->rdx);
        break;
    case SYS_GETCHAR:
        ret = sys_getchar();
        break;
    case SYS_LSEEK: {
        struct fd_table *t = current_fd_table();
        if (frame->rdi >= PROC_FD_MAX || !t->entries[frame->rdi].used) { ret = -EBADF; break; }
        if (frame->rsi > (uint64_t)INT64_MAX) { ret = -EINVAL; break; }
        t->entries[frame->rdi].offset = frame->rsi;
        ret = (int64_t)t->entries[frame->rdi].offset;
        break;
    }
    case SYS_GETPPID: {
        const struct process *cur = process_current();
        ret = cur ? (int64_t)cur->ppid : -1;
        break;
    }
    case SYS_ABI_VERSION:
        ret = 2;
        break;
    case SYS_TRACE:
        ret = trace_enable ? 1 : 0;
        trace_enable = frame->rdi ? 1 : 0;
        break;
    case SYS_SPAWN: {
        if (!current_has_cap(CAP_PROC_SPAWN)) {
            ret = -EPERM;
            break;
        }
        char path[VFS_PATH_MAX];
        if (copy_and_resolve_path(frame->rdi, path, sizeof(path)) != 0) {
            ret = -EINVAL;
            break;
        }
        ret = user_spawn(path);
        break;
    }
    case SYS_FORK:
        if (!current_has_cap(CAP_PROC_SPAWN)) {
            ret = -EPERM;
            break;
        }
        ret = user_fork(frame);
        break;
    case SYS_EXEC: {
        if (!current_has_cap(CAP_PROC_SPAWN)) {
            ret = -EPERM;
            break;
        }
        char path[VFS_PATH_MAX];
        if (copy_and_resolve_path(frame->rdi, path, sizeof(path)) != 0) {
            ret = -EINVAL;
            break;
        }
        if (user_exec_replace(path, frame) == 0) {
            trace_record(num, frame->rdi, frame->rsi, frame->rdx, 0);
            return; /* Preserve zeroed GPRs and new rip/rsp in frame. */
        }
        ret = -ENOENT;
        break;
    }
    case SYS_SETPGID: {
        if (!current_has_cap(CAP_SYS_ADMIN)) {
            ret = -EPERM;
            break;
        }
        struct process *cur = process_current();
        uint64_t pid = frame->rdi ? frame->rdi : (cur ? cur->pid : 0);
        uint64_t pgid = frame->rsi ? frame->rsi : pid;
        struct process *target = process_find(pid);
        if (!target) {
            ret = -ESRCH;
            break;
        }
        target->pgid = pgid;
        ret = 0;
        break;
    }
    case SYS_GETPGID: {
        struct process *cur = process_current();
        uint64_t pid = frame->rdi ? frame->rdi : (cur ? cur->pid : 0);
        struct process *target = process_find(pid);
        ret = target ? (int64_t)target->pgid : -ESRCH;
        break;
    }
    case SYS_KILL: {
        int64_t target = (int64_t)frame->rdi;
        int sig = (int)frame->rsi;
        struct process *cur = process_current();
        if (cur && target != (int64_t)cur->pid && !current_has_cap(CAP_KILL)) {
            ret = -EPERM;
            break;
        }
        if (process_send_signal(target, sig) != 0) {
            ret = -ESRCH;
            break;
        }
        if (cur && (cur->pending_signals & ((1U << SIGKILL) | (1U << SIGTERM)))) {
            int fatal = (cur->pending_signals & (1U << SIGKILL)) ? SIGKILL : SIGTERM;
            (void)process_exit_current(128 + fatal);
            g_user_exit_status = 128 + fatal;
            user_exit_asm();
        }
        ret = 0;
        break;
    }
    case SYS_DUP: {
        int fd = fd_table_dup(current_fd_table(), (int)frame->rdi, 0);
        ret = fd >= 0 ? fd : -EBADF;
        break;
    }
    case SYS_DUP2: {
        int fd = fd_table_dup2(current_fd_table(), (int)frame->rdi, (int)frame->rsi);
        ret = fd >= 0 ? fd : -EBADF;
        break;
    }
    case SYS_PIPE: {
        int fds[2] = { -1, -1 };
        if (user_validate(frame->rdi, sizeof(fds), 1) != 0) {
            ret = -EFAULT;
            break;
        }
        if (fd_table_pipe(current_fd_table(), &fds[0], &fds[1]) != 0) {
            ret = -EMFILE;
            break;
        }
        if (user_copy_to_user(frame->rdi, fds, sizeof(fds)) != 0) {
            (void)fd_table_close(current_fd_table(), fds[0]);
            (void)fd_table_close(current_fd_table(), fds[1]);
            ret = -EFAULT;
            break;
        }
        ret = 0;
        break;
    }
    case SYS_FCNTL: {
        struct fd_table *t = current_fd_table();
        int fd = (int)frame->rdi;
        int cmd = (int)frame->rsi;
        uint64_t arg = frame->rdx;
        if (fd < 0 || fd >= PROC_FD_MAX || !t->entries[fd].used) {
            ret = -EBADF;
            break;
        }
        if (cmd == F_DUPFD) {
            int nfd = fd_table_dup(t, fd, (int)arg);
            ret = nfd >= 0 ? nfd : -EBADF;
        } else if (cmd == F_GETFD) {
            ret = (int64_t)t->entries[fd].fd_flags;
        } else if (cmd == F_SETFD) {
            t->entries[fd].fd_flags = (uint32_t)(arg & FD_CLOEXEC);
            ret = 0;
        } else if (cmd == F_GETFL) {
            ret = (int64_t)t->entries[fd].oflags;
        } else if (cmd == F_SETFL) {
            t->entries[fd].oflags = (t->entries[fd].oflags & O_ACCMODE) |
                                    ((uint32_t)arg & O_APPEND);
            ret = 0;
        } else {
            ret = -EINVAL;
        }
        break;
    }
    case SYS_CHDIR: {
        struct process *cur = process_current();
        char path[VFS_PATH_MAX];
        if (!cur || copy_and_resolve_path(frame->rdi, path, sizeof(path)) != 0) {
            ret = -EINVAL;
            break;
        }
        if (!vfs_is_dir(path)) {
            ret = -ENOTDIR;
            break;
        }
        size_t i = 0;
        while (path[i] && i + 1 < sizeof(cur->cwd)) {
            cur->cwd[i] = path[i];
            i++;
        }
        cur->cwd[i] = '\0';
        ret = 0;
        break;
    }
    case SYS_GETCWD: {
        const char *cwd = current_cwd();
        size_t len = 0;
        while (cwd[len])
            len++;
        len++;
        if (frame->rsi < len) {
            ret = -EINVAL;
            break;
        }
        if (user_copy_to_user(frame->rdi, cwd, len) != 0) {
            ret = -EFAULT;
            break;
        }
        ret = (int64_t)frame->rdi;
        break;
    }
    case SYS_GETENTROPY:
        ret = (int64_t)cpu_entropy64();
        break;
    case SYS_CAP_DROP: {
        struct process *cur = process_current();
        if (!cur) {
            ret = -EPERM;
            break;
        }
        cur->caps &= ~((uint32_t)frame->rdi);
        ret = (int64_t)cur->caps;
        break;
    }
    case SYS_SECCOMP: {
        struct process *cur = process_current();
        if (!cur) {
            ret = -EPERM;
            break;
        }
        /* Irreversible: can only restrict the allowlist further. */
        cur->syscall_allow_mask &= frame->rdi;
        ret = 0;
        break;
    }
    case SYS_WAIT: {
        struct process *cur = process_current();
        uint64_t pid = frame->rdi;
        if (!cur) {
            ret = -ECHILD;
            break;
        }
        struct process *child = process_find(pid);
        if (!child || child->ppid != cur->pid) {
            ret = -ECHILD;
            break;
        }
        if (child->state == PROCESS_STATE_EXITED) {
            int64_t status = child->exit_status;
            /* Reap the child: free its address space/fd table and zero the
             * slot so the table stays slot_blank-clean for reuse. */
            (void)process_free(child);
            ret = status;
            break;
        }
        /* Valid live child: block until the child exits and wake us with
         * its status in saved rax. */
        process_save_context(cur, frame);
        cur->ctx_valid = 1;
        cur->state = PROCESS_STATE_WAITING;
        cur->wait_pid = pid;
        process_clear_current();
        g_user_exit_status = 0;
        user_exit_asm();
        /* Unreachable. */
    }
    default:
        ret = -ENOSYS;
        break;
    }

    trace_record(num, frame->rdi, frame->rsi, frame->rdx, ret);
    frame->rax = (uint64_t)ret;
}
