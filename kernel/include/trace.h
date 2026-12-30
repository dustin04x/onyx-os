#ifndef ONYX_TRACE_H
#define ONYX_TRACE_H

#include <stdint.h>

#define TRACE_RING_SIZE 64

struct trace_entry {
    uint64_t seq;
    uint64_t num;
    uint64_t arg0;
    uint64_t arg1;
    uint64_t arg2;
    uint64_t ret;
};

struct trace_ring {
    struct trace_entry entries[TRACE_RING_SIZE];
    uint64_t head;
    uint64_t count;
};

extern struct trace_ring trace_ring;
extern volatile int trace_enable;

void trace_record(uint64_t num, uint64_t a0, uint64_t a1, uint64_t a2, int64_t ret);

#endif /* ONYX_TRACE_H */
