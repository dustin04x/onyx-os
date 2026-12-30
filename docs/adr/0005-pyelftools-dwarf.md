# ADR-0005: pyelftools for DWARF Parsing

## Status
Accepted

## Context
The debugger needs to parse DWARF debug info for source-level debugging. Options:
- Custom DWARF parser
- pyelftools library
- libdw via ctypes

## Decision
Use pyelftools for all DWARF parsing (line tables, CFI, variable locations, type info).

## Consequences
- No custom DWARF parser maintenance
- Supports DWARF 2-5
- Handles location lists, expression evaluation, type resolution
- Dependency on pyelftools (available in .venv)
