# BAREMETAL: ONYX — Developer Guide

## Prerequisites
- Linux (Ubuntu/Arch)
- Python 3.12+ with venv
- GCC, GNU as, binutils, make
- QEMU (qemu-system-x86_64)
- xorriso

## Setup
```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements-dev.txt
```

## Build
```bash
make iso          # Build kernel + user ELF + ISO
make usb          # Build USB disk image
```

## Run
```bash
make run-serial   # Boot under QEMU, serial output to build/logs/serial.log
make run-debug     # Boot with GDB stub on port 1234
```

## Test
```bash
./.venv/bin/python -m pytest debugger/tests/unit      # Unit tests
./.venv/bin/python -m pytest debugger/tests/property   # Property tests
./.venv/bin/python -m pytest debugger/tests/e2e       # E2E tests (Textual)
./.venv/bin/python -m pytest debugger/tests/integration  # Real QEMU tests (needs ISO)
make verify       # Full verification (build + boot + tests + hygiene)
```

## Code Quality
```bash
make lint         # ruff check + ruff format --check
make typecheck    # mypy --strict
make static       # lint + typecheck + shellcheck
```

## Adding a Syscall
1. Add syscall number to `kernel/src/syscall.h`
2. Implement handler in `kernel/src/syscall.c`
3. Add user-space wrapper in `user/src/`
4. Add test in `debugger/tests/`

## Adding a Filesystem
1. Implement `file_operations` struct in `kernel/src/vfs.c`
2. Register in VFS mount table
3. Add integration test
