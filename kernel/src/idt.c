/* 256-entry IDT: present interrupt gates for exceptions 0-31, remapped PIC
 * IRQs 32-47 and a DPL3 int 0x80 syscall gate. Vector 8 (#DF) uses IST1. */
#include <stdint.h>

#include "cpu.h"
#include "coredump.h"
#include "idt.h"
#include "irq.h"
#include "process.h"
#include "serial.h"
#include "user.h"

struct idt_entry {
    uint16_t offset_low;
    uint16_t selector;
    uint8_t ist;
    uint8_t type_attr;
    uint16_t offset_mid;
    uint32_t offset_high;
    uint32_t zero;
} __attribute__((packed));

_Static_assert(sizeof(struct idt_entry) == 16, "unexpected IDT entry size");

static struct idt_entry idt[256] __attribute__((aligned(16)));

extern uint64_t isr_stub_table[48];
extern void isr_stub_128(void);

static void idt_set_gate(int vector, uint64_t handler, uint8_t ist,
                         uint8_t dpl)
{
    idt[vector].offset_low = (uint16_t)(handler & 0xFFFFu);
    idt[vector].selector = 0x08;
    idt[vector].ist = (uint8_t)(ist & 0x7u);
    /* present, DPL, 64-bit interrupt gate */
    idt[vector].type_attr = (uint8_t)(0x8E | ((dpl & 0x3u) << 5));
    idt[vector].offset_mid = (uint16_t)((handler >> 16) & 0xFFFFu);
    idt[vector].offset_high = (uint32_t)(handler >> 32);
    idt[vector].zero = 0;
}

void idt_init(void)
{
    for (int i = 0; i < 256; i++) {
        uint8_t *p = (uint8_t *)&idt[i];
        for (unsigned int j = 0; j < sizeof(idt[i]); j++)
            p[j] = 0;
    }

    for (int v = 0; v < 48; v++) {
        uint8_t ist = (v == 8) ? 1 : 0;
        idt_set_gate(v, isr_stub_table[v], ist, 0);
    }
    /* int 0x80 syscall gate must be callable from ring 3. */
    idt_set_gate(0x80, (uint64_t)(uintptr_t)isr_stub_128, 0, 3);

    struct idtr desc;
    desc.limit = (uint16_t)(sizeof(idt) - 1);
    desc.base = (uint64_t)idt;
    cpu_load_idt(&desc);
}

static uint64_t read_cr2(void);

static volatile int g_pf_probe_active;
static volatile int g_pf_probe_hit;
static volatile uint64_t g_pf_probe_expected_cr2;
static volatile uint64_t g_pf_probe_recover_rip;
static volatile uint64_t g_pf_probe_err;
static volatile uint64_t g_pf_probe_cr2;

void idt_pf_probe_begin(uint64_t expected_cr2, uint64_t recover_rip)
{
    g_pf_probe_hit = 0;
    g_pf_probe_err = 0;
    g_pf_probe_cr2 = 0;
    g_pf_probe_expected_cr2 = expected_cr2;
    g_pf_probe_recover_rip = recover_rip;
    g_pf_probe_active = 1;
}

int idt_pf_probe_end(uint64_t *err_out, uint64_t *cr2_out)
{
    int hit = g_pf_probe_hit;
    g_pf_probe_active = 0;
    g_pf_probe_recover_rip = 0;
    if (err_out)
        *err_out = g_pf_probe_err;
    if (cr2_out)
        *cr2_out = g_pf_probe_cr2;
    return hit;
}

void interrupt_dispatch(struct trap_frame *frame)
{
    if (frame->vector == 0x80) {
        syscall_dispatch(frame);
        return;
    }
    if (frame->vector >= PIC1_IRQ_BASE &&
        frame->vector < PIC1_IRQ_BASE + 16) {
        irq_dispatch(frame);
        return;
    }
    if (frame->vector == 14 && g_pf_probe_active &&
        (frame->cs & 3) == 0 && g_pf_probe_recover_rip != 0) {
        uint64_t cr2 = read_cr2();
        if (cr2 == g_pf_probe_expected_cr2) {
            g_pf_probe_hit = 1;
            g_pf_probe_err = frame->error_code;
            g_pf_probe_cr2 = cr2;
            frame->rip = g_pf_probe_recover_rip;
            g_pf_probe_active = 0;
            return;
        }
    }
    trap_dispatch(frame);
}

static uint64_t read_cr2(void)
{
    uint64_t value;
    __asm__ volatile("mov %%cr2, %0" : "=r"(value));
    return value;
}

static void print_hex_field(const char *name, uint64_t value)
{
    serial_write(name);
    serial_write_hex(value);
}

void trap_dispatch(struct trap_frame *f)
{
    if ((f->cs & 3) == 3) {
        struct process *cur = process_current();
        serial_write("ring3: pid=");
        serial_write_dec(cur ? cur->pid : 0);
        serial_write(" killed by SIGSEGV vector=");
        serial_write_dec(f->vector);
        serial_write(" err=");
        serial_write_hex(f->error_code);
        serial_write(" rip=");
        serial_write_hex(f->rip);
        if (f->vector == 14) {
            serial_write(" cr2=");
            serial_write_hex(read_cr2());
        }
        serial_write("\n");
        coredump_write_user(cur, f);
        (void)process_exit_current(128 + SIGSEGV);
        g_user_exit_status = 128 + SIGSEGV;
        user_exit_asm();
    }

    serial_write("EXCEPTION: vector=");
    serial_write_dec(f->vector);
    serial_write(" error=");
    serial_write_hex(f->error_code);
    serial_write("\n");

    print_hex_field("RIP=", f->rip);
    print_hex_field(" CS=", f->cs);
    print_hex_field(" RFLAGS=", f->rflags);
    if ((f->cs & 3) == 3 || f->vector == 8)
        print_hex_field(" RSP=", f->rsp);
    else
        serial_write(" RSP=<not pushed at CPL0>");
    serial_write("\n");

    if (f->vector == 14) {
        print_hex_field("CR2=", read_cr2());
        serial_write("\n");
    }

    print_hex_field("RAX=", f->rax);
    print_hex_field(" RBX=", f->rbx);
    print_hex_field(" RCX=", f->rcx);
    print_hex_field(" RDX=", f->rdx);
    serial_write("\n");

    print_hex_field("RSI=", f->rsi);
    print_hex_field(" RDI=", f->rdi);
    print_hex_field(" RBP=", f->rbp);
    print_hex_field(" R8=", f->r8);
    serial_write("\n");

    print_hex_field("R9=", f->r9);
    print_hex_field(" R10=", f->r10);
    print_hex_field(" R11=", f->r11);
    print_hex_field(" R12=", f->r12);
    serial_write("\n");

    print_hex_field("R13=", f->r13);
    print_hex_field(" R14=", f->r14);
    print_hex_field(" R15=", f->r15);
    serial_write("\n");

    serial_write("exception handler halted\n");
    serial_halt_forever();
}
