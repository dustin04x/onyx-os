/* Polled COM1 serial output. Interrupts stay disabled; the UART is polled. */
#ifndef ONYX_SERIAL_H
#define ONYX_SERIAL_H

#include <stdint.h>

void serial_init(void);
void serial_putc(char c);
int serial_getc(void); /* blocks until a byte is available on COM1 */
void serial_write(const char *s);
void serial_write_hex(uint64_t value);
void serial_write_dec(uint64_t value);
void serial_halt_forever(void) __attribute__((noreturn));

#endif
