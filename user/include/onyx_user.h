/* BAREMETAL: ONYX userspace libc declarations (ring 3, int 0x80 ABI). */
#ifndef ONYX_USER_H
#define ONYX_USER_H

#include <stdint.h>
#include <stddef.h>

long write(int fd, const void *buf, size_t len);
long read(int fd, void *buf, size_t len);
long open(const char *path);
long close(int fd);
unsigned long uptime_ticks(void);
long getpid(void);
void yield(void);
void sys_exit(int status) __attribute__((noreturn));

void *memset(void *dst, int c, size_t n);
void *memcpy(void *dst, const void *src, size_t n);
size_t strlen(const char *s);
void puts(const char *s);
void print_uint(uint64_t value);

#endif /* ONYX_USER_H */
