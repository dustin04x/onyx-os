/* Observable CPU workload: branching test function and infinite loop. */
#include <stdint.h>

#include "workload.h"

volatile uint64_t workload_counter;
volatile int32_t workload_sink;

__attribute__((noinline, used))
int32_t test_function(int32_t a, int32_t b)
{
    if (a < 0) {
        if (b < 0)
            return a + b;
        return b - a;
    }
    if (a == 0) {
        if (b > 100)
            return 100;
        return b;
    }
    if ((a & 1) == 0) {
        if (a > b)
            return a - b;
        return b - a;
    }
    if (a > 1000)
        return 1000;
    return (a ^ b) + 1;
}

__attribute__((noinline, used, noreturn))
void workload_loop(void)
{
    int32_t a = 1;
    int32_t b = 2;

    for (;;) {
        workload_sink = test_function(a, b);
        workload_counter = workload_counter + 1;

        a += 3;
        if (a > 1000)
            a = -1000;
        b -= 5;
        if (b < -1000)
            b = 1000;
    }
}
