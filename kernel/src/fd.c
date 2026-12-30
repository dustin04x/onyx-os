/* Per-process file descriptor table implementation. */
#include <stddef.h>
#include <stdint.h>

#include "fd.h"
#include "mem.h"
#include "paging.h"

struct fd_table *fd_table_create(void)
{
    struct fd_table *t = (struct fd_table *)kmalloc(sizeof(*t));
    if (!t)
        return NULL;
    fd_table_reset(t);
    return t;
}

void fd_table_destroy(struct fd_table *t)
{
    if (!t)
        return;
    for (int i = 0; i < PROC_FD_MAX; i++) {
        if (t->entries[i].used)
            (void)fd_table_close(t, i);
    }
    kfree(t);
}

void fd_table_reset(struct fd_table *t)
{
    if (!t)
        return;
    for (int i = 0; i < PROC_FD_MAX; i++) {
        t->entries[i].used = 0;
        t->entries[i].kind = FD_KIND_NONE;
        t->entries[i].file = 0;
        t->entries[i].pipe = 0;
        t->entries[i].offset = 0;
        t->entries[i].oflags = 0;
        t->entries[i].fd_flags = 0;
    }
    /* Standard descriptors: 0 = stdin, 1 = stdout, 2 = stderr. */
    t->entries[0].used = 1;
    t->entries[0].kind = FD_KIND_CONSOLE;
    t->entries[0].oflags = O_RDONLY;
    t->entries[1].used = 1;
    t->entries[1].kind = FD_KIND_CONSOLE;
    t->entries[1].oflags = O_WRONLY;
    t->entries[2].used = 1;
    t->entries[2].kind = FD_KIND_CONSOLE;
    t->entries[2].oflags = O_WRONLY;
}

int fd_table_clone(struct fd_table *dst, const struct fd_table *src)
{
    if (!dst || !src)
        return -1;
    *dst = *src;
    for (int i = 0; i < PROC_FD_MAX; i++) {
        if (!dst->entries[i].used || !dst->entries[i].pipe)
            continue;
        if (dst->entries[i].kind == FD_KIND_PIPE_R)
            dst->entries[i].pipe->readers++;
        else if (dst->entries[i].kind == FD_KIND_PIPE_W)
            dst->entries[i].pipe->writers++;
    }
    return 0;
}

int fd_table_alloc(struct fd_table *t, const struct vfs_file *file, uint32_t oflags)
{
    if (!t || !file)
        return -1;
    for (int i = 0; i < PROC_FD_MAX; i++) {
        if (!t->entries[i].used) {
            t->entries[i].used = 1;
            t->entries[i].kind = FD_KIND_FILE;
            t->entries[i].file = file;
            t->entries[i].pipe = 0;
            t->entries[i].offset = (oflags & O_APPEND) ? file->size : 0;
            t->entries[i].oflags = oflags;
            t->entries[i].fd_flags = 0;
            return i;
        }
    }
    return -1;
}

int fd_table_close(struct fd_table *t, int fd)
{
    if (!t || fd < 0 || fd >= PROC_FD_MAX || !t->entries[fd].used)
        return -1;
    struct fd_entry *e = &t->entries[fd];
    if (e->pipe) {
        if (e->kind == FD_KIND_PIPE_R && e->pipe->readers > 0)
            e->pipe->readers--;
        else if (e->kind == FD_KIND_PIPE_W && e->pipe->writers > 0)
            e->pipe->writers--;
        if (e->pipe->readers == 0 && e->pipe->writers == 0)
            kfree(e->pipe);
    }
    e->used = 0;
    e->kind = FD_KIND_NONE;
    e->file = 0;
    e->pipe = 0;
    e->offset = 0;
    e->oflags = 0;
    e->fd_flags = 0;
    return 0;
}

int fd_table_dup(struct fd_table *t, int oldfd, int min_fd)
{
    if (!t || oldfd < 0 || oldfd >= PROC_FD_MAX || !t->entries[oldfd].used)
        return -1;
    if (min_fd < 0 || min_fd >= PROC_FD_MAX)
        return -1;
    for (int i = min_fd; i < PROC_FD_MAX; i++) {
        if (!t->entries[i].used) {
            t->entries[i] = t->entries[oldfd];
            t->entries[i].fd_flags = 0;
            if (t->entries[i].pipe) {
                if (t->entries[i].kind == FD_KIND_PIPE_R)
                    t->entries[i].pipe->readers++;
                else if (t->entries[i].kind == FD_KIND_PIPE_W)
                    t->entries[i].pipe->writers++;
            }
            return i;
        }
    }
    return -1;
}

int fd_table_dup2(struct fd_table *t, int oldfd, int newfd)
{
    if (!t || oldfd < 0 || oldfd >= PROC_FD_MAX || !t->entries[oldfd].used)
        return -1;
    if (newfd < 0 || newfd >= PROC_FD_MAX)
        return -1;
    if (oldfd == newfd)
        return newfd;
    if (t->entries[newfd].used)
        (void)fd_table_close(t, newfd);
    t->entries[newfd] = t->entries[oldfd];
    t->entries[newfd].fd_flags = 0;
    if (t->entries[newfd].pipe) {
        if (t->entries[newfd].kind == FD_KIND_PIPE_R)
            t->entries[newfd].pipe->readers++;
        else if (t->entries[newfd].kind == FD_KIND_PIPE_W)
            t->entries[newfd].pipe->writers++;
    }
    return newfd;
}

int fd_table_pipe(struct fd_table *t, int *rfd_out, int *wfd_out)
{
    if (!t || !rfd_out || !wfd_out)
        return -1;
    int rfd = -1, wfd = -1;
    for (int i = 0; i < PROC_FD_MAX; i++) {
        if (!t->entries[i].used) {
            if (rfd < 0)
                rfd = i;
            else {
                wfd = i;
                break;
            }
        }
    }
    if (rfd < 0 || wfd < 0)
        return -1;

    struct pipe_buf *p = (struct pipe_buf *)kmalloc(sizeof(*p));
    if (!p)
        return -1;
    p->readers = 1;
    p->writers = 1;

    t->entries[rfd].used = 1;
    t->entries[rfd].kind = FD_KIND_PIPE_R;
    t->entries[rfd].pipe = p;
    t->entries[rfd].oflags = O_RDONLY;
    t->entries[rfd].fd_flags = 0;

    t->entries[wfd].used = 1;
    t->entries[wfd].kind = FD_KIND_PIPE_W;
    t->entries[wfd].pipe = p;
    t->entries[wfd].oflags = O_WRONLY;
    t->entries[wfd].fd_flags = 0;

    *rfd_out = rfd;
    *wfd_out = wfd;
    return 0;
}
