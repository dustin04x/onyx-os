/* BAREMETAL: ONYX userspace libc declarations (ring 3, int 0x80 ABI). */
#ifndef ONYX_USER_H
#define ONYX_USER_H

#include <stdint.h>
#include <stddef.h>

/* int 0x80 syscall numbers (must match kernel/src/syscall.c). */
#define SYS_WRITE   1
#define SYS_EXIT    2
#define SYS_TICKS   3
#define SYS_YIELD   4
#define SYS_GETPID  5
#define SYS_OPEN    6
#define SYS_READ    7
#define SYS_CLOSE   8
#define SYS_LSEEK   9
#define SYS_STAT   10
#define SYS_MKDIR  11
#define SYS_UNLINK 12
#define SYS_RMDIR  13
#define SYS_GETDENTS 14
#define SYS_GETCHAR 15
#define SYS_SPAWN   19
#define SYS_WAIT    20
#define SYS_GETPPID 16

/* Open flags (must match kernel/include/vfs.h). */
#define O_RDONLY  0x0000
#define O_WRONLY  0x0001
#define O_RDWR    0x0002
#define O_ACCMODE 0x0003
#define O_CREAT   0x0100
#define O_TRUNC   0x0200
#define O_APPEND  0x0400

/* Exactly 16 bytes, matches kernel struct onyx_stat. */
struct onyx_stat {
    uint64_t size;
    uint32_t type;
    uint32_t flags;
};

#define ONYX_STAT_FILE 0
#define ONYX_STAT_DIR  1

long write(int fd, const void *buf, size_t len);
long read(int fd, void *buf, size_t len);
long open(const char *path, int flags);
long close(int fd);
unsigned long uptime_ticks(void);
long getpid(void);
long getppid(void);
void yield(void);
void sys_exit(int status) __attribute__((noreturn));
long lseek(int fd, uint64_t offset);
long stat(const char *path, struct onyx_stat *buf);
long mkdir(const char *path);
long unlink(const char *path);
long rmdir(const char *path);
long getdents(int fd, void *buf, size_t len);
long getchar(void);

/* Spawn a ring-3 program by VFS path. Returns the new pid, or -1 on failure. */
long spawn(const char *path);

/* Wait for child pid to exit. Returns the child's exit status. Blocks the
 * caller (cooperatively) until the child has exited. */
long wait(long pid);

char *getenv(const char *name);
void *memset(void *dst, int c, size_t n);
void *memcpy(void *dst, const void *src, size_t n);
size_t strlen(const char *s);
int strcmp(const char *a, const char *b);
extern char **environ;
void puts(const char *s);
void print_uint(uint64_t value);

/* Minimal printf supporting %s %d %u %x %c %%. Returns number of chars
 * written (best effort). */
int printf(const char *fmt, ...);

/* Static-arena allocator. free() is a no-op for the bump arena. */
void *malloc(size_t n);
void free(void *p);

#endif /* ONYX_USER_H */
