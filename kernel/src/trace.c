#include <stdint.h>

#include "trace.h"

struct trace_ring trace_ring;
volatile int trace_enable = 0;

void trace_record(uint64_t num, uint64_t a0, uint64_t a1, uint64_t a2, int64_t ret)
{
    if (!trace_enable)
        return;
    uint64_t idx = trace_ring.head % TRACE_RING_SIZE;
    trace_ring.entries[idx].seq = trace_ring.count;
    trace_ring.entries[idx].num = num;
    trace_ring.entries[idx].arg0 = a0;
    trace_ring.entries[idx].arg1 = a1;
    trace_ring.entries[idx].arg2 = a2;
    trace_ring.entries[idx].ret = (uint64_t)ret;
    trace_ring.head++;
    trace_ring.count++;
}
