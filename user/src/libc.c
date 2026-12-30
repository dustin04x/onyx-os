/* Minimal freestanding userspace libc over the int 0x80 system call ABI. */
#include "onyx_user.h"
#include <stdarg.h>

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

static inline long syscall3(long num, long a1, long a2, long a3)
{
    long ret;
    __asm__ volatile("int $0x80"
                     : "=a"(ret)
                     : "a"(num), "D"(a1), "S"(a2), "d"(a3)
                     : "rcx", "r11", "memory");
    return ret;
}

static inline long syscall2(long num, long a1, long a2)
{
    long ret;
    __asm__ volatile("int $0x80"
                     : "=a"(ret)
                     : "a"(num), "D"(a1), "S"(a2)
                     : "rcx", "r11", "memory");
    return ret;
}

static inline long syscall1(long num, long a1)
{
    long ret;
    __asm__ volatile("int $0x80"
                     : "=a"(ret)
                     : "a"(num), "D"(a1)
                     : "rcx", "r11", "memory");
    return ret;
}

static inline long syscall0(long num)
{
    long ret;
    __asm__ volatile("int $0x80"
                     : "=a"(ret)
                     : "a"(num)
                     : "rcx", "r11", "memory");
    return ret;
}

long write(int fd, const void *buf, size_t len)
{
    return syscall3(SYS_WRITE, fd, (long)buf, (long)len);
}

long read(int fd, void *buf, size_t len)
{
    return syscall3(SYS_READ, fd, (long)buf, (long)len);
}

long open(const char *path, int flags)
{
    return syscall2(SYS_OPEN, (long)path, (long)flags);
}

long close(int fd)
{
    return syscall1(SYS_CLOSE, fd);
}

unsigned long uptime_ticks(void)
{
    return (unsigned long)syscall0(SYS_TICKS);
}

char **environ = 0;

long getpid(void)
{
    return syscall0(SYS_GETPID);
}

long getppid(void)
{
    return syscall0(SYS_GETPPID);
}

char *getenv(const char *name)
{
    if (!name || !environ)
        return (char *)0;
    size_t nlen = strlen(name);
    for (char **e = environ; *e; e++) {
        const char *s = *e;
        size_t i = 0;
        int match = 1;
        while (i < nlen) {
            if (s[i] != name[i]) { match = 0; break; }
            i++;
        }
        if (match && s[nlen] == '=') {
            return (char *)(s + nlen + 1);
        }
    }
    return (char *)0;
}

void yield(void)
{
    (void)syscall0(SYS_YIELD);
}

void sys_exit(int status)
{
    syscall1(SYS_EXIT, status);
    for (;;)
        __asm__ volatile("hlt");
}

void *memset(void *dst, int c, size_t n)
{
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0; i < n; i++)
        p[i] = (uint8_t)c;
    return dst;
}

void *memcpy(void *dst, const void *src, size_t n)
{
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (size_t i = 0; i < n; i++)
        d[i] = s[i];
    return dst;
}

size_t strlen(const char *s)
{
    size_t n = 0;
    while (s[n])
        n++;
    return n;
}

int strcmp(const char *a, const char *b)
{
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return (unsigned char)*a - (unsigned char)*b;
}

void puts(const char *s)
{
    write(1, s, strlen(s));
}

void print_uint(uint64_t value)
{
    char buf[32];
    size_t i = 0;
    if (value == 0) {
        buf[i++] = '0';
    } else {
        while (value > 0 && i < sizeof(buf)) {
            buf[i++] = (char)('0' + (value % 10));
            value /= 10;
        }
    }
    char out[32];
    size_t j = 0;
    while (i > 0)
        out[j++] = buf[--i];
    write(1, out, j);
}

long lseek(int fd, uint64_t offset)
{
    return syscall2(SYS_LSEEK, (long)fd, (long)offset);
}

long stat(const char *path, struct onyx_stat *buf)
{
    return syscall2(SYS_STAT, (long)path, (long)buf);
}

long mkdir(const char *path)
{
    return syscall1(SYS_MKDIR, (long)path);
}

long unlink(const char *path)
{
    return syscall1(SYS_UNLINK, (long)path);
}

long rmdir(const char *path)
{
    return syscall1(SYS_RMDIR, (long)path);
}

long getdents(int fd, void *buf, size_t len)
{
    return syscall3(SYS_GETDENTS, (long)fd, (long)buf, (long)len);
}

long getchar(void)
{
    return syscall0(SYS_GETCHAR);
}

long spawn(const char *path)
{
    return syscall2(SYS_SPAWN, (long)path, 0);
}

long wait(long pid)
{
    return syscall1(SYS_WAIT, pid);
}

/* ---- Minimal printf ---- */
static void putc_char(char c)
{
    write(1, &c, 1);
}

static void put_uint(uint64_t v, int base)
{
    char buf[32];
    size_t i = 0;
    if (v == 0) buf[i++] = '0';
    else while (v > 0 && i < sizeof(buf)) {
        int d = (int)(v % (uint64_t)base);
        buf[i++] = (char)(d < 10 ? '0' + d : 'a' + (d - 10));
        v /= (uint64_t)base;
    }
    while (i > 0) putc_char(buf[--i]);
}

int printf(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    int n = 0;
    for (const char *p = fmt; *p; p++) {
        if (*p != '%') { putc_char(*p); n++; continue; }
        p++;
        if (!*p) break;
        switch (*p) {
            case 's': {
                const char *s = va_arg(ap, const char *);
                if (!s) s = "(null)";
                size_t l = strlen(s);
                write(1, s, l);
                n += (int)l;
                break;
            }
            case 'd': {
                int v = va_arg(ap, int);
                long wide = v;
                if (wide < 0) { putc_char('-'); n++; wide = -wide; }
                put_uint((uint64_t)wide, 10);
                n++;
                break;
            }
            case 'u':
                put_uint(va_arg(ap, unsigned int), 10);
                n++;
                break;
            case 'x':
                put_uint(va_arg(ap, unsigned int), 16);
                n++;
                break;
            case 'c':
                putc_char((char)va_arg(ap, int));
                n++;
                break;
            case '%':
                putc_char('%');
                n++;
                break;
            default:
                putc_char('%');
                putc_char(*p);
                n += 2;
                break;
        }
    }
    va_end(ap);
    return n;
}

/* ---- Static arena allocator ---- */
#define ARENA_SIZE (64 * 1024)
static char arena[ARENA_SIZE];
static size_t arena_used = 0;

void *malloc(size_t n)
{
    if (n == 0) n = 1;
    /* align to 8 bytes */
    size_t aligned = (n + 7) & ~((size_t)7);
    if (arena_used + aligned > ARENA_SIZE)
        return (void *)0;
    void *p = &arena[arena_used];
    arena_used += aligned;
    return p;
}

void free(void *p)
{
    (void)p;
    /* bump arena: no-op */
}

long fork(void)
{
    return syscall0(SYS_FORK);
}

long exec(const char *path)
{
    return syscall1(SYS_EXEC, (long)path);
}

long setpgid(long pid, long pgid)
{
    return syscall2(SYS_SETPGID, pid, pgid);
}

long getpgid(long pid)
{
    return syscall1(SYS_GETPGID, pid);
}

long kill(long pid, int sig)
{
    return syscall2(SYS_KILL, pid, (long)sig);
}

long dup(int oldfd)
{
    return syscall1(SYS_DUP, oldfd);
}

long dup2(int oldfd, int newfd)
{
    return syscall2(SYS_DUP2, oldfd, newfd);
}

long pipe(int fds[2])
{
    return syscall1(SYS_PIPE, (long)fds);
}

long fcntl(int fd, int cmd, long arg)
{
    return syscall3(SYS_FCNTL, fd, cmd, arg);
}

long chdir(const char *path)
{
    return syscall1(SYS_CHDIR, (long)path);
}

long getcwd(char *buf, size_t size)
{
    return syscall2(SYS_GETCWD, (long)buf, (long)size);
}

uint64_t __stack_chk_guard = 0x5959595959595959ULL;

void __onyx_init_canary(void)
{
    uint64_t v = (uint64_t)syscall0(SYS_GETENTROPY);
    if (v != 0)
        __stack_chk_guard = v;
}

void __stack_chk_fail(void)
{
    puts("ring3: stack canary corrupted!\n");
    sys_exit(134);
}

uint64_t getentropy64(void)
{
    return (uint64_t)syscall0(SYS_GETENTROPY);
}

long cap_drop(uint32_t mask)
{
    return syscall1(SYS_CAP_DROP, (long)mask);
}

long seccomp_allow(uint64_t allow_mask)
{
    return syscall1(SYS_SECCOMP, (long)allow_mask);
}
