/* 8259 PIC remap, PIT timer and IRQ dispatch. */
#include "irq.h"
#include "coredump.h"
#include "idt.h"
#include "process.h"
#include "serial.h"
#include "user.h"

#define PIC1_CMD  0x20
#define PIC1_DATA 0x21
#define PIC2_CMD  0xA0
#define PIC2_DATA 0xA1

#define PIT_CHANNEL0 0x40
#define PIT_COMMAND  0x43
#define PIT_BASE_HZ  1193182u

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

static inline void io_wait(void)
{
    outb(0x80, 0);
}

static volatile uint64_t g_timer_ticks;
static volatile uint8_t g_spurious_irq7;
static volatile uint8_t g_spurious_irq15;
static volatile int g_watchdog_armed;
static volatile uint64_t g_watchdog_timeout;
static volatile uint64_t g_watchdog_deadline;

static int cpu_has_apic(void)
{
    uint32_t eax = 0, ebx, ecx, edx;
    __asm__ volatile("cpuid"
                     : "+a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx));
    if (eax < 1)
        return 0;
    eax = 1;
    __asm__ volatile("cpuid"
                     : "+a"(eax), "=b"(ebx), "=c"(ecx), "=d"(edx));
    return (edx & (1u << 9)) != 0;
}

static void local_apic_disable(void)
{
    if (!cpu_has_apic())
        return;
    uint32_t lo, hi;
    __asm__ volatile("rdmsr" : "=a"(lo), "=d"(hi) : "c"(0x1Bu));
    lo &= ~(1u << 11);
    __asm__ volatile("wrmsr" : : "a"(lo), "d"(hi), "c"(0x1Bu));
}

void pic_init(void)
{
    /* Make sure the 8259 PIC is the sole interrupt path while we bring up
     * legacy IRQs (LAPIC disabled). */
    local_apic_disable();
    /* ICW1: start initialization sequence in cascade mode. */
    outb(PIC1_CMD, 0x11); io_wait();
    outb(PIC2_CMD, 0x11); io_wait();
    /* ICW2: vector base offsets. */
    outb(PIC1_DATA, PIC1_IRQ_BASE); io_wait();
    outb(PIC2_DATA, PIC2_IRQ_BASE); io_wait();
    /* ICW3: master has slave on IRQ2, slave cascade identity 2. */
    outb(PIC1_DATA, 0x04); io_wait();
    outb(PIC2_DATA, 0x02); io_wait();
    /* ICW4: 8086/88 mode. */
    outb(PIC1_DATA, 0x01); io_wait();
    outb(PIC2_DATA, 0x01); io_wait();
    /* Mask every IRQ initially. */
    outb(PIC1_DATA, 0xFF);
    outb(PIC2_DATA, 0xFF);
}

void pic_send_eoi(uint8_t irq)
{
    if (irq >= 8)
        outb(PIC2_CMD, 0x20);
    outb(PIC1_CMD, 0x20);
}

void pic_unmask(uint8_t irq)
{
    if (irq < 8) {
        uint8_t mask = inb(PIC1_DATA);
        outb(PIC1_DATA, (uint8_t)(mask & ~(1u << irq)));
    } else if (irq < 16) {
        uint8_t mask = inb(PIC2_DATA);
        outb(PIC2_DATA, (uint8_t)(mask & ~(1u << (irq - 8))));
        /* Ensure cascade IRQ2 is unmasked on the master. */
        uint8_t master = inb(PIC1_DATA);
        outb(PIC1_DATA, (uint8_t)(master & ~(1u << 2)));
    }
}

void pic_mask(uint8_t irq)
{
    if (irq < 8) {
        uint8_t mask = inb(PIC1_DATA);
        outb(PIC1_DATA, (uint8_t)(mask | (1u << irq)));
    } else if (irq < 16) {
        uint8_t mask = inb(PIC2_DATA);
        outb(PIC2_DATA, (uint8_t)(mask | (1u << (irq - 8))));
    }
}

void pit_init(uint32_t hz)
{
    if (hz == 0)
        hz = 100;
    uint32_t divisor = PIT_BASE_HZ / hz;
    if (divisor == 0)
        divisor = 1;
    if (divisor > 0xFFFFu)
        divisor = 0xFFFFu;

    /* Channel 0, lobyte/hibyte, mode 2 (rate generator), binary. */
    outb(PIT_COMMAND, 0x34);
    outb(PIT_CHANNEL0, (uint8_t)(divisor & 0xFFu));
    outb(PIT_CHANNEL0, (uint8_t)((divisor >> 8) & 0xFFu));
}

uint64_t timer_ticks(void)
{
    return g_timer_ticks;
}

void timer_wait_ticks(uint64_t n)
{
    uint64_t target = g_timer_ticks + n;
    while (g_timer_ticks < target)
        __asm__ volatile("hlt");
}

/* Called from idt.c for vectors 32..47. Interrupt gate has cleared IF. */
void irq_dispatch(struct trap_frame *frame)
{
    uint8_t vector = (uint8_t)frame->vector;
    uint8_t irq = (uint8_t)(vector - PIC1_IRQ_BASE);

    if (irq == 7) {
        /* Spurious IRQ7: check ISR before sending EOI. */
        outb(PIC1_CMD, 0x0B);
        if ((inb(PIC1_CMD) & 0x80u) == 0) {
            g_spurious_irq7++;
            return;
        }
    } else if (irq == 15) {
        /* Spurious IRQ15: EOI to master only, none to slave. */
        outb(PIC2_CMD, 0x0B);
        if ((inb(PIC2_CMD) & 0x80u) == 0) {
            g_spurious_irq15++;
            outb(PIC1_CMD, 0x20);
            return;
        }
    }

    if (irq == 0) {
        g_timer_ticks++;
        if (g_watchdog_armed && g_timer_ticks >= g_watchdog_deadline) {
            pic_send_eoi(0);
            kpanic("watchdog timeout");
        }
        /* Preemptive scheduling (WS4 PR7): if a user process is running,
         * save its ring-3 context, mark it READY and requeue it, then drop
         * back to the scheduler via user_exit_asm() (which restores the
         * kernel stack saved by user_enter/user_resume). */
        struct process *cur = process_current();
        if (cur && cur->state == PROCESS_STATE_RUNNING) {
            if (cur->quantum_left > 1) {
                cur->quantum_left--;
                pic_send_eoi(0);
                return;
            }
            process_save_context(cur, frame);
            cur->ctx_valid = 1;
            cur->state = PROCESS_STATE_READY;
            (void)ready_enqueue(cur);
            process_clear_current();
            g_user_exit_status = 0;
            pic_send_eoi(0);
            user_exit_asm();
            /* Unreachable. */
        }
        pic_send_eoi(0);
        return;
    }

    /* Unexpected/unhandled IRQ: acknowledge and continue. */
    pic_send_eoi(irq);
}

/* Helper for boot-time diagnostics only. */
void irq_print_diagnostics(void)
{
    serial_write("spurious IRQ7=");
    serial_write_dec(g_spurious_irq7);
    serial_write(" IRQ15=");
    serial_write_dec(g_spurious_irq15);
    serial_write(" PIC masks=");
    serial_write_hex(inb(PIC1_DATA));
    serial_write("/");
    serial_write_hex(inb(PIC2_DATA));
    serial_write("\n");
}

void watchdog_enable(uint64_t timeout_ticks)
{
    g_watchdog_timeout = timeout_ticks ? timeout_ticks : 500;
    g_watchdog_deadline = g_timer_ticks + g_watchdog_timeout;
    g_watchdog_armed = 1;
}

void watchdog_kick(void)
{
    if (g_watchdog_armed)
        g_watchdog_deadline = g_timer_ticks + g_watchdog_timeout;
}

void watchdog_disable(void)
{
    g_watchdog_armed = 0;
}
