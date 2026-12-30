/* 8259 PIC remap, PIT timer, and interrupt enable helpers. */
#ifndef ONYX_IRQ_H
#define ONYX_IRQ_H

#include <stdint.h>

#define PIC1_IRQ_BASE 32
#define PIC2_IRQ_BASE 40

/* Remap 8259 PIC to vectors 0x20-0x2F and mask all IRQs. */
void pic_init(void);
void pic_send_eoi(uint8_t irq);
void pic_unmask(uint8_t irq);
void pic_mask(uint8_t irq);

/* Program PIT channel 0 to fire IRQ0 at approximately hz hertz. */
void pit_init(uint32_t hz);

struct trap_frame;
void irq_dispatch(struct trap_frame *frame);
void irq_print_diagnostics(void);

/* Read the monotonic timer tick counter (incremented by IRQ0). */
uint64_t timer_ticks(void);

/* Wait until at least n additional timer ticks have elapsed (needs IF=1). */
void timer_wait_ticks(uint64_t n);

/* Watchdog timer (PIT-driven hang detection). */
void watchdog_enable(uint64_t timeout_ticks);
void watchdog_kick(void);
void watchdog_disable(void);

static inline void interrupts_enable(void)
{
    __asm__ volatile("sti" : : : "memory");
}

static inline void interrupts_disable(void)
{
    __asm__ volatile("cli" : : : "memory");
}

static inline uint64_t interrupts_save_disable(void)
{
    uint64_t flags;
    __asm__ volatile("pushfq; pop %0; cli" : "=r"(flags) : : "memory");
    return flags;
}

static inline void interrupts_restore(uint64_t flags)
{
    if (flags & (1ULL << 9))
        interrupts_enable();
    else
        interrupts_disable();
}

#endif /* ONYX_IRQ_H */
