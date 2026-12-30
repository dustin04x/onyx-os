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
    kfree(t);
}

void fd_table_reset(struct fd_table *t)
{
    if (!t)
        return;
    for (int i = 0; i < PROC_FD_MAX; i++) {
        t->entries[i].used = 0;
        t->entries[i].file = 0;
        t->entries[i].offset = 0;
        t->entries[i].oflags = 0;
    }
}

int fd_table_alloc(struct fd_table *t, const struct vfs_file *file, uint32_t oflags)
{
    if (!t || !file)
        return -1;
    for (int i = 3; i < PROC_FD_MAX; i++) {
        if (!t->entries[i].used) {
            t->entries[i].used = 1;
            t->entries[i].file = file;
            t->entries[i].offset = 0;
            t->entries[i].oflags = oflags;
            return i;
        }
    }
    return -1;
}

int fd_table_close(struct fd_table *t, int fd)
{
    if (!t || fd < 0 || fd >= PROC_FD_MAX || !t->entries[fd].used)
        return -1;
    t->entries[fd].used = 0;
    t->entries[fd].file = 0;
    t->entries[fd].offset = 0;
    return 0;
}
