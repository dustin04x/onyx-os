/* CPU workload used to exercise the debugger on a real target. */
#ifndef IRONCORE_WORKLOAD_H
#define IRONCORE_WORKLOAD_H

#include <stdint.h>

int32_t test_function(int32_t a, int32_t b);
void workload_loop(void) __attribute__((noreturn));

#endif
