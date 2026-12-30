# ADR-0003: Raw RSP Debugger (No GDB Subprocess)

## Status
Accepted

## Context
The debugger needs to communicate with QEMU's GDB stub. Options:
- Spawn a `gdb` subprocess and parse its output
- Use pygdbmi (Python GDB Machine Interface)
- Implement raw GDB Remote Serial Protocol (RSP) over TCP

## Decision
Implement raw RSP over TCP. No GDB subprocess. No pygdbmi dependency.

## Consequences
- Full control over the protocol (register decoding via target.xml, memory R/W, breakpoints, watchpoints)
- No external GDB binary dependency
- More code to maintain (RSP parsing, register decoding)
- Verified by direct comparison with QEMU's actual RSP responses
- P/G register writes verified by fresh g readback
