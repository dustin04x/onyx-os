# ADR-0004: Capstone for Disassembly

## Status
Accepted

## Context
The debugger needs to disassemble x86-64 instructions. Options:
- Custom hand-rolled decoder
- Capstone library
- LLVM disassembler

## Decision
Use Capstone 5.x for all disassembly. No custom decoder.

## Consequences
- Accurate instruction boundaries and operand decoding
- Handles all x86-64 instruction forms including implicit registers
- Removes ~850 lines of custom decoder code
- Dependency on capstone (available in .venv)
