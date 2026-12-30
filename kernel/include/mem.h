/* Freestanding memory primitives (memset, memcpy, memmove, memcmp).
 * Defined in kernel/src/mem.c with -ffreestanding -fno-builtin. */
#ifndef ONYX_MEM_H
#define ONYX_MEM_H

#include <stddef.h>
#include <stdint.h>

void *memset(void *dest, int value, size_t n);
void *memcpy(void *dest, const void *src, size_t n);
void *memmove(void *dest, const void *src, size_t n);
int memcmp(const void *lhs, const void *rhs, size_t n);
int consttime_memcmp(const void *lhs, const void *rhs, size_t n);

#endif /* ONYX_MEM_H */
