# BAREMETAL: ONYX — User Guide

## Booting
```bash
make iso
qemu-system-x86_64 -M q35 -m 128M -accel tcg,thread=single -no-reboot \
    -boot d -cdrom build/onyx.iso -serial stdio
```

## Using the Debugger
```bash
make run-debug  # Starts QEMU with GDB stub on port 1234
./.venv/bin/python -m baremetal_onyx --elf build/kernel.elf --host 127.0.0.1 --port 1234
```

### Commands
- `break <addr|symbol>` — Set breakpoint
- `continue` / `c` — Continue execution
- `step` / `s` — Step one instruction
- `next` / `n` — Step over
- `finish` — Step out
- `print <expr>` — Evaluate expression
- `x <addr>` — Examine memory
- `info registers` — Show all registers
- `bt` — Backtrace

### Panels
1. Disassembly — Current instruction stream
2. Registers — All CPU registers
3. Symbols — ELF symbol table
4. Memory — Memory dump at RSP
5. Variables — DWARF variables at RIP
6. Watchpoints — Hardware watchpoints
7. Call Stack — Unwound backtrace
8. Source — Source code (if DWARF line info available)

## Keyboard Shortcuts
- `1-8` — Switch to panel
- `Tab` — Next panel
- `q` — Quit
