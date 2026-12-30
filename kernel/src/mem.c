/* Freestanding memory primitives. Built with -ffreestanding -fno-builtin;
 * no-tree-loop-distribute-patterns keeps GCC from turning these loops back
 * into recursive calls to themselves. */
#include <stddef.h>
#include <stdint.h>

#define ONYX_NO_LOOP_DIST \
    __attribute__((optimize("no-tree-loop-distribute-patterns")))

ONYX_NO_LOOP_DIST
void *memcpy(void *dest, const void *src, size_t n)
{
    unsigned char *d = (unsigned char *)dest;
    const unsigned char *s = (const unsigned char *)src;

    for (size_t i = 0; i < n; i++)
        d[i] = s[i];
    return dest;
}

ONYX_NO_LOOP_DIST
void *memset(void *dest, int value, size_t n)
{
    unsigned char *d = (unsigned char *)dest;
    unsigned char v = (unsigned char)value;

    for (size_t i = 0; i < n; i++)
        d[i] = v;
    return dest;
}

ONYX_NO_LOOP_DIST
void *memmove(void *dest, const void *src, size_t n)
{
    unsigned char *d = (unsigned char *)dest;
    const unsigned char *s = (const unsigned char *)src;

    if ((uintptr_t)d == (uintptr_t)s || n == 0)
        return dest;

    if ((uintptr_t)d < (uintptr_t)s) {
        for (size_t i = 0; i < n; i++)
            d[i] = s[i];
    } else {
        for (size_t i = n; i > 0; i--)
            d[i - 1] = s[i - 1];
    }
    return dest;
}

ONYX_NO_LOOP_DIST
int memcmp(const void *lhs, const void *rhs, size_t n)
{
    const unsigned char *a = (const unsigned char *)lhs;
    const unsigned char *b = (const unsigned char *)rhs;

    for (size_t i = 0; i < n; i++) {
        if (a[i] != b[i])
            return (int)a[i] - (int)b[i];
    }
    return 0;
}

ONYX_NO_LOOP_DIST
int consttime_memcmp(const void *lhs, const void *rhs, size_t n)
{
    const volatile unsigned char *a = (const volatile unsigned char *)lhs;
    const volatile unsigned char *b = (const volatile unsigned char *)rhs;
    unsigned char diff = 0;

    for (size_t i = 0; i < n; i++)
        diff |= (unsigned char)(a[i] ^ b[i]);
    return diff != 0;
}
