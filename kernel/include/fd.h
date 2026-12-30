/* Per-process file descriptor table with console, VFS file, and pipe support. */
#ifndef ONYX_FD_H
#define ONYX_FD_H

#include <stdint.h>

#include "vfs.h"

#define PROC_FD_MAX 16
#define PIPE_BUF_SIZE 4096

#define FD_CLOEXEC 1

#define F_DUPFD 0
#define F_GETFD 1
#define F_SETFD 2
#define F_GETFL 3
#define F_SETFL 4

enum fd_kind {
    FD_KIND_NONE    = 0,
    FD_KIND_CONSOLE = 1,
    FD_KIND_FILE    = 2,
    FD_KIND_PIPE_R  = 3,
    FD_KIND_PIPE_W  = 4,
};

struct pipe_buf {
    uint8_t data[PIPE_BUF_SIZE];
    uint32_t head;
    uint32_t tail;
    uint32_t count;
    uint32_t readers;
    uint32_t writers;
};

struct fd_entry {
    int used;
    enum fd_kind kind;
    const struct vfs_file *file;
    struct pipe_buf *pipe;
    uint64_t offset;
    uint32_t oflags;   /* open flags (O_*) associated with this descriptor */
    uint32_t fd_flags; /* descriptor flags (FD_CLOEXEC) */
};

struct fd_table {
    struct fd_entry entries[PROC_FD_MAX];
};

struct fd_table *fd_table_create(void);
void fd_table_destroy(struct fd_table *t);
void fd_table_reset(struct fd_table *t);
int fd_table_clone(struct fd_table *dst, const struct fd_table *src);

int fd_table_alloc(struct fd_table *t, const struct vfs_file *file, uint32_t oflags);
int fd_table_close(struct fd_table *t, int fd);
int fd_table_dup(struct fd_table *t, int oldfd, int min_fd);
int fd_table_dup2(struct fd_table *t, int oldfd, int newfd);
int fd_table_pipe(struct fd_table *t, int *rfd_out, int *wfd_out);

#endif /* ONYX_FD_H */
