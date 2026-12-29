/* COM1 (0x3F8) polled 115200 8N1 initialization and output helpers.
 *
 * No interrupts, FIFO-dependent IRQ or locking: the kernel is single-CPU with
 * interrupts disabled, so the transmitter holding register is either ready or
 * will be shortly; poll LSR bit 5 (THR empty) before each byte.
 */
#include "serial.h"

#define COM1_PORT 0x3F8

static inline void outb(uint16_t port, uint8_t value)
{
    __asm__ volatile("outb %0, %1" : : "a"(value), "Nd"(port));
}

static inline uint8_t inb(uint16_t port)
{
    uint8_t value;
    __asm__ volatile("inb %1, %0" : "=a"(value) : "Nd"(port));
    return value;
}

void serial_init(void)
{
    /* Standard 16550 initialization sequence. */
    outb(COM1_PORT + 1, 0x00); /* Disable all UART interrupts. */
    outb(COM1_PORT + 3, 0x80); /* Enable DLAB to set divisor. */
    outb(COM1_PORT + 0, 0x01); /* Divisor low: 115200 baud (115200 / 1). */
    outb(COM1_PORT + 1, 0x00); /* Divisor high. */
    outb(COM1_PORT + 3, 0x03); /* 8 bits, no parity, one stop bit; DLAB off. */
    outb(COM1_PORT + 2, 0xC7); /* Enable and clear FIFOs, 14-byte threshold. */
    outb(COM1_PORT + 4, 0x0B); /* RTS/DSR set, OUT2 (IRQs still disabled). */
}

void serial_putc(char c)
{
    /* Wait for the transmitter holding register to be empty. Avoid the
     * `pause` hint here: some QEMU TCG CPU models treat it as an invalid
     * opcode and raise #UD, which would make serial output itself fault. */
    while ((inb(COM1_PORT + 5) & 0x20) == 0) {
        __asm__ volatile("nop");
    }
    outb(COM1_PORT, (uint8_t)c);
}

void serial_write(const char *s)
{
    if (!s)
        return;
    while (*s)
        serial_putc(*s++);
}

void serial_write_hex(uint64_t value)
{
    static const char digits[] = "0123456789abcdef";
    serial_write("0x");
    for (int shift = 60; shift >= 0; shift -= 4)
        serial_putc(digits[(value >> shift) & 0xF]);
}

void serial_write_dec(uint64_t value)
{
    char buf[21];
    int i = 0;

    if (value == 0) {
        serial_putc('0');
        return;
    }
    while (value > 0) {
        buf[i++] = (char)('0' + (value % 10));
        value /= 10;
    }
    while (i > 0)
        serial_putc(buf[--i]);
}

void serial_halt_forever(void)
{
    for (;;) {
        __asm__ volatile("cli; hlt");
    }
}
