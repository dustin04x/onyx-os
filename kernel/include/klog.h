#ifndef ONYX_KLOG_H
#define ONYX_KLOG_H

#include <stdarg.h>
#include <stdint.h>

#define KLOG_RING_BYTES 4096
#define KLOG_SLOT_COUNT 32
#define KLOG_SLOT_SIZE  128

enum klog_level {
    KLOG_TRACE = 0,
    KLOG_DEBUG,
    KLOG_INFO,
    KLOG_WARN,
    KLOG_ERROR,
    KLOG_PANIC
};

struct klog_slot {
    uint8_t level;
    char text[KLOG_SLOT_SIZE - 1];
};

struct klog_ring {
    struct klog_slot slots[KLOG_SLOT_COUNT];
    uint32_t head;
    uint32_t count;
};

extern struct klog_ring klog_ring;

void klog_init(void);
void klog_vformat(int level, const char *fmt, va_list ap);
void klog(int level, const char *fmt, ...);
void klog_dump(void);

#endif /* ONYX_KLOG_H */