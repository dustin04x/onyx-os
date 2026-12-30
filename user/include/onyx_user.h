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

#define SIGKILL 9
#define SIGSEGV 11
#define SIGTERM 15
#define SIGCONT 18
#define SIGSTOP 19

#define F_DUPFD 0
#define F_GETFD 1
#define F_SETFD 2
#define F_GETFL 3
#define F_SETFL 4
#define FD_CLOEXEC 1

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
long fork(void);
long exec(const char *path);
long setpgid(long pid, long pgid);
long getpgid(long pid);
long kill(long pid, int sig);
long dup(int oldfd);
long dup2(int oldfd, int newfd);
long pipe(int fds[2]);
long fcntl(int fd, int cmd, long arg);
#define CAP_FS_WRITE   (1U << 0)
#define CAP_PROC_SPAWN (1U << 1)
#define CAP_KILL       (1U << 2)
#define CAP_SYS_ADMIN  (1U << 3)
#define CAP_NET_RAW    (1U << 4)

long chdir(const char *path);
long getcwd(char *buf, size_t size);
uint64_t getentropy64(void);
long cap_drop(uint32_t mask);
long seccomp_allow(uint64_t allow_mask);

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
