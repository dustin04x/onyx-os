/* System call dispatch for int 0x80 (ring 3 ABI).
 * rax = syscall number, rdi/rsi/rdx = arguments, return value in rax. */
#include <stdint.h>

#include "idt.h"
#include "irq.h"
#include "paging.h"
#include "serial.h"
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

#define ENOSYS 38
#define EBADF  9
#define EINVAL 22
#define ENOENT 2

#define USER_MAX_FDS 8

struct user_fd {
    int used;
    const struct vfs_file *file;
    uint64_t offset;
};

static struct user_fd g_fds[USER_MAX_FDS];

static void reset_fds(void)
{
    for (int i = 0; i < USER_MAX_FDS; i++) {
        g_fds[i].used = 0;
        g_fds[i].file = 0;
        g_fds[i].offset = 0;
    }
}

static int64_t sys_write(uint64_t fd, uint64_t buf, uint64_t len)
{
    if (fd != 1 && fd != 2)
        return -EBADF;
    if (len == 0)
        return 0;
    if (user_validate(buf, (size_t)len, 0) != 0)
        return -EINVAL;
    const char *p = (const char *)(uintptr_t)buf;
    for (uint64_t i = 0; i < len; i++)
        serial_putc(p[i]);
    return (int64_t)len;
}

static int64_t sys_open(uint64_t path_va)
{
    char path[128];
    if (user_copy_string(path_va, path, sizeof(path)) != 0)
        return -EINVAL;
    const struct vfs_file *file = vfs_find(path);
    if (!file)
        return -ENOENT;
    for (int i = 3; i < USER_MAX_FDS; i++) {
        if (!g_fds[i].used) {
            g_fds[i].used = 1;
            g_fds[i].file = file;
            g_fds[i].offset = 0;
            return i;
        }
    }
    return -24; /* EMFILE */
}

static int64_t sys_read(uint64_t fd, uint64_t buf, uint64_t len)
{
    if (fd < 3 || fd >= USER_MAX_FDS || !g_fds[fd].used)
        return -EBADF;
    if (len == 0)
        return 0;
    if (user_validate(buf, (size_t)len, 1) != 0)
        return -EINVAL;
    const struct vfs_file *file = g_fds[fd].file;
    if (g_fds[fd].offset >= file->size)
        return 0;
    uint64_t avail = file->size - g_fds[fd].offset;
    uint64_t n = len < avail ? len : avail;
    const uint8_t *src = (const uint8_t *)file->data + g_fds[fd].offset;
    uint8_t *dst = (uint8_t *)(uintptr_t)buf;
    for (uint64_t i = 0; i < n; i++)
        dst[i] = src[i];
    g_fds[fd].offset += n;
    return (int64_t)n;
}

static int64_t sys_close(uint64_t fd)
{
    if (fd < 3 || fd >= USER_MAX_FDS || !g_fds[fd].used)
        return -EBADF;
    g_fds[fd].used = 0;
    g_fds[fd].file = 0;
    g_fds[fd].offset = 0;
    return 0;
}

/* Called by user_run() before entering ring 3. */
void syscall_reset(void)
{
    reset_fds();
}

void syscall_dispatch(struct trap_frame *frame)
{
    uint64_t num = frame->rax;
    int64_t ret;

    switch (num) {
    case SYS_WRITE:
        ret = sys_write(frame->rdi, frame->rsi, frame->rdx);
        break;
    case SYS_EXIT:
        g_user_exit_status = (int64_t)frame->rdi;
        user_exit_asm();
        /* Unreachable. */
    case SYS_TICKS:
        ret = (int64_t)timer_ticks();
        break;
    case SYS_YIELD:
        interrupts_enable();
        __asm__ volatile("hlt");
        interrupts_disable();
        ret = 0;
        break;
    case SYS_GETPID:
        ret = 1;
        break;
    case SYS_OPEN:
        ret = sys_open(frame->rdi);
        break;
    case SYS_READ:
        ret = sys_read(frame->rdi, frame->rsi, frame->rdx);
        break;
    case SYS_CLOSE:
        ret = sys_close(frame->rdi);
        break;
    default:
        ret = -ENOSYS;
        break;
    }

    frame->rax = (uint64_t)ret;
}
