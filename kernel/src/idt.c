/* 256-entry IDT with present interrupt gates for vectors 0-31.
 * Vector 8 (#DF) uses IST1. Dispatcher prints the full trap frame and halts. */
#include <stdint.h>

#include "cpu.h"
#include "idt.h"
#include "serial.h"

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

extern uint64_t isr_stub_table[32];

static void idt_set_gate(int vector, uint64_t handler, uint8_t ist)
{
    idt[vector].offset_low = (uint16_t)(handler & 0xFFFFu);
    idt[vector].selector = 0x08;
    idt[vector].ist = (uint8_t)(ist & 0x7u);
    idt[vector].type_attr = 0x8E; /* present, DPL0, 64-bit interrupt gate */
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

    for (int v = 0; v < 32; v++) {
        uint8_t ist = (v == 8) ? 1 : 0;
        idt_set_gate(v, isr_stub_table[v], ist);
    }

    struct idtr desc;
    desc.limit = (uint16_t)(sizeof(idt) - 1);
    desc.base = (uint64_t)idt;
    cpu_load_idt(&desc);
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
    serial_write("EXCEPTION: vector=");
    serial_write_dec(f->vector);
    serial_write(" error=");
    serial_write_hex(f->error_code);
    serial_write("\n");

    print_hex_field("RIP=", f->rip);
    print_hex_field(" CS=", f->cs);
    print_hex_field(" RFLAGS=", f->rflags);
    print_hex_field(" RSP=", f->rsp);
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
