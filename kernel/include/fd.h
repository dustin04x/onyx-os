/* Per-process file descriptor table (WS4 PR4). */
#ifndef ONYX_FD_H
#define ONYX_FD_H

#include <stdint.h>

#include "vfs.h"

#define PROC_FD_MAX 16

struct fd_entry {
    int used;
    const struct vfs_file *file;
    uint64_t offset;
    uint32_t oflags; /* open flags (O_*) associated with this descriptor */
};

struct fd_table {
    struct fd_entry entries[PROC_FD_MAX];
};

struct fd_table *fd_table_create(void);
void fd_table_destroy(struct fd_table *t);
void fd_table_reset(struct fd_table *t);

int fd_table_alloc(struct fd_table *t, const struct vfs_file *file, uint32_t oflags);
int fd_table_close(struct fd_table *t, int fd);

#endif /* ONYX_FD_H */
