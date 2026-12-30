#include "klog.h"
#include <stddef.h>

#include "irq.h"
#include "serial.h"

struct klog_ring klog_ring;

static void append_char(char *buf, size_t cap, size_t *i, char c)
{
    if (*i + 1 < cap) {
        buf[(*i)++] = c;
    }
}

static void append_str(char *buf, size_t cap, size_t *i, const char *s)
{
    if (!s)
        s = "(null)";
    while (*s) {
        append_char(buf, cap, i, *s++);
    }
}

static void append_uint(char *buf, size_t cap, size_t *i, unsigned long long v, int base)
{
    char tmp[32];
    int n = 0;
    if (v == 0) {
        tmp[n++] = '0';
    } else {
        while (v > 0 && n < (int)sizeof(tmp) - 1) {
            unsigned int d = (unsigned int)(v % (unsigned long long)base);
            tmp[n++] = (char)(d < 10 ? '0' + d : 'a' + (d - 10));
            v /= (unsigned long long)base;
        }
    }
    while (n > 0) {
        append_char(buf, cap, i, tmp[--n]);
    }
}

static void append_int(char *buf, size_t cap, size_t *i, long long v)
{
    if (v < 0) {
        append_char(buf, cap, i, '-');
        append_uint(buf, cap, i, (unsigned long long)(-(v + 1)) + 1ULL, 10);
    } else {
        append_uint(buf, cap, i, (unsigned long long)v, 10);
    }
}

static void klog_format_slot(struct klog_slot *slot, int level, const char *fmt, va_list ap)
{
    slot->level = (uint8_t)level;
    size_t i = 0;
    size_t cap = sizeof(slot->text);
    while (fmt && *fmt && i + 1 < cap) {
        if (*fmt == '%') {
            fmt++;
            switch (*fmt) {
            case 'd':
                append_int(slot->text, cap, &i, va_arg(ap, int));
                break;
            case 'u':
                append_uint(slot->text, cap, &i, va_arg(ap, unsigned int), 10);
                break;
            case 'x':
                append_uint(slot->text, cap, &i, va_arg(ap, unsigned int), 16);
                break;
            case 's':
                append_str(slot->text, cap, &i, va_arg(ap, const char *));
                break;
            case 'c':
                append_char(slot->text, cap, &i, (char)va_arg(ap, int));
                break;
            case '%':
                append_char(slot->text, cap, &i, '%');
                break;
            default:
                append_char(slot->text, cap, &i, '%');
                if (*fmt)
                    append_char(slot->text, cap, &i, *fmt);
                break;
            }
        } else {
            append_char(slot->text, cap, &i, *fmt);
        }
        if (*fmt)
            fmt++;
    }
    slot->text[i] = '\0';
}

void klog_init(void)
{
    klog_ring.head = 0;
    klog_ring.count = 0;
    for (uint32_t i = 0; i < KLOG_SLOT_COUNT; i++) {
        klog_ring.slots[i].level = 0;
        klog_ring.slots[i].text[0] = '\0';
    }
    serial_write("klog: ring ready\n");
}

void klog_vformat(int level, const char *fmt, va_list ap)
{
    uint64_t flags = interrupts_save_disable();
    struct klog_slot *slot = &klog_ring.slots[klog_ring.head];
    va_list ap2;
    va_copy(ap2, ap);
    klog_format_slot(slot, level, fmt, ap2);
    va_end(ap2);

    klog_ring.head = (klog_ring.head + 1) % KLOG_SLOT_COUNT;
    if (klog_ring.count < KLOG_SLOT_COUNT)
        klog_ring.count++;

    serial_write(slot->text);
    if (level == KLOG_PANIC)
        klog_dump();
    interrupts_restore(flags);
}

void klog(int level, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    klog_vformat(level, fmt, ap);
    va_end(ap);
}

void klog_dump(void)
{
    serial_write("klog dump (tail):\n");
    uint32_t start = 0;
    if (klog_ring.count == KLOG_SLOT_COUNT)
        start = klog_ring.head;
    for (uint32_t i = 0; i < klog_ring.count; i++) {
        uint32_t idx = (start + i) % KLOG_SLOT_COUNT;
        serial_write("[");
        serial_write_dec(klog_ring.slots[idx].level);
        serial_write("] ");
        serial_write(klog_ring.slots[idx].text);
        if (klog_ring.slots[idx].text[0] != '\0') {
            /* ensure newline if missing */
        }
    }
}