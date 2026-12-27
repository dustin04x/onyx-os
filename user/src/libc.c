/* Minimal freestanding userspace libc over the int 0x80 system call ABI. */
#include "onyx_user.h"

#define SYS_WRITE  1
#define SYS_EXIT   2
#define SYS_TICKS  3
#define SYS_YIELD  4
#define SYS_GETPID 5
#define SYS_OPEN   6
#define SYS_READ   7
#define SYS_CLOSE  8

static inline long syscall3(long num, long a1, long a2, long a3)
{
    long ret;
    __asm__ volatile("int $0x80"
                     : "=a"(ret)
                     : "a"(num), "D"(a1), "S"(a2), "d"(a3)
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

long open(const char *path)
{
    return syscall1(SYS_OPEN, (long)path);
}

long close(int fd)
{
    return syscall1(SYS_CLOSE, fd);
}

unsigned long uptime_ticks(void)
{
    return (unsigned long)syscall0(SYS_TICKS);
}

long getpid(void)
{
    return syscall0(SYS_GETPID);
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
