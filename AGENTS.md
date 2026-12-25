# BAREMETAL: ONYX — AGENTS.md

High-signal notes for agents working on this repo. `README.md` and `DEVELOPMENT.md` cover the full plan and usage; this file captures what an agent is most likely to get wrong.

## Project shape

- **BAREMETAL: ONYX** = a freestanding higher-half x86-64 kernel (C + GNU asm) booting under QEMU via Limine, plus a Linux host debugger (Python/Textual) that talks to QEMU's GDB stub over the raw GDB Remote Serial Protocol (RSP).
- Not a web app. No NASM, no mkisofs, no GDB subprocess, no libc in the kernel.
- Kernel entry: `0xffffffff80000000` (higher half). Limine base revision 6.
- Debugger talks TCP `127.0.0.1:1234` by default; decodes `g` blob via target XML (no per-register `p`/`P`).

## Exact commands (run from repo root)

```fish
# Build kernel ELF + hybrid BIOS/UEFI ISO (build/kernel.elf, build/onyx.iso)
make iso

# Clean build outputs only (never .venv or third_party)
make clean

# Bounded serial boot check: QEMU runs ~4s, serial -> build/logs/serial.log,
# succeeds only if marker "serial boot OK" appears
make run-serial

# Unit tests (no QEMU). Uses .venv/bin/python per pytest.ini / requirements-dev.txt
./venv/bin/python -m pytest debugger/tests/unit

# End-to-end verification (requires Makefile targets test/test-integration/selftest)
sh scripts/verify.sh
```

Makefile targets currently defined: `all`, `iso`, `run-serial`, `test`, `test-integration`, `clean`. Targets `debugger`, `debug`, `selftest`/`run-selftest`, `verify` are planned per `DEVELOPMENT.md` and `scripts/verify.sh` — if you see "No rule to make target", the lead still needs to wire them.

## Shell & dependency gotchas

- **Fish-compatible shell scripts.** Makefile recipes are POSIX `sh` (`SHELL := /bin/sh`).
- **Python deps live in project-local `.venv`.** Never `pip install` into system Python. Create/activate:
  ```fish
  if not test -x .venv/bin/python
      python3 -m venv .venv
  end
  ./.venv/bin/python -m pip install -r requirements-dev.txt
  source .venv/bin/activate.fish   # optional
  ```
- `nasm` and `mkisofs` are **not required** and should not be installed. Kernel uses GNU `as` (`.S` files); ISO uses `xorriso -as mkisofs` directly.
- `third_party/limine/` is vendored Limine v12.12.0. The `limine` host tool is built by `make iso` (not committed). Unused non-x86-64 release files were trimmed; keep the required set (`BOOTX64.EFI`, `limine-bios.sys`, `limine-bios-cd.bin`, `limine-uefi-cd.bin`, `limine.c`, `limine-bios-hdd.h`, `Makefile`, `LICENSE`).

## Kernel build rules (do not violate)

- Freestanding: `-ffreestanding -fno-builtin -fno-stack-protector -fno-stack-check -fno-lto -nostdlib -static -no-pie`, higher-half link via `kernel/linker.ld`.
- Kernel links to a **single RWE PT_LOAD segment** (`kernel/linker.ld`). `.limine_requests_start` / `.limine_requests` / `.limine_requests_end` are KEEP-merged into one `.limine_requests` section in that writable segment. Limine **rejects** an ELF whose WA request sections land in a read-only segment (symptom: CPU stuck in real mode, no jump to kernel). `limine_base_revision` tag goes in `.limine_requests`, not `_start`.
- `entry.S`: zero `.bss` on Limine's stack, switch to the BSS kernel stack, then `call kmain`. `__bss_start`/`__bss_end` come from `linker.ld`.
- Interrupts stay disabled; PIC left masked; own GDT/TSS/IDT with `#DF` IST1.

## QEMU / GDB-stub facts (verified live on QEMU 11.1.4)

- Boot: `qemu-system-x86_64 -M q35 -m 128M -accel tcg,thread=single -no-reboot -boot d -cdrom build/onyx.iso -serial file:<log> -gdb tcp:127.0.0.1:1234`
- `run_serial.sh` expects QEMU exit 124 (timeout) or 137 (SIGKILL after `-k 1`) — anything else is a real failure. Timeout is normal because the kernel loops forever.
- Direct RSP (no `gdb` binary): `?` → `T05`, `qSupported`, `target.xml` (+ `xi:include` recursive), `g` blob decoded by XML register order (rax at 0…r15 at 120, rip at 128, eflags 136). `Z0`/`z0` software breakpoints, `s` single-step, `c` continue, raw `0x03` interrupt → `T02`, `D` detach.
- CPU stuck in real mode (CR0=0x10, EFER=0, CS≠higher-half) = Limine rejected the ELF and is not jumping to the kernel. Check request-section placement and ELF entry first.

## Testing

- Unit tests: `debugger/tests/unit/` — pytest, no QEMU, fakes only at I/O boundaries.
- Integration tests: `debugger/tests/integration/` — real QEMU, no mocks/skips; needs a built ISO. `qemu_harness.py` starts QEMU and polls the serial log for `workload started` (case-insensitive).
- `pytest.ini`: `pythonpath = debugger`, `testpaths = debugger/tests`, marker `integration`.
- Never fabricate registers, memory, instructions, or test results. Never use mocked registers/fabricated disassembly in the actual debugger.

## Git & commit hygiene

- Repo-local identity (no global git user on this machine): `BAREMETAL: ONYX Agent <onyx@localhost>`. Commit messages: `<type>: <description>` (feat/fix/refactor/docs/test/chore/perf/ci).
- `build/`, `.venv/`, `__pycache__/`, `*.log`, `*.py[cod]`, `.pytest_cache`, `htmlcov`, `.coverage`, `third_party/limine/limine(.exe)` are gitignored and must never be tracked.
- `scripts/verify.sh` fails if any generated/cache artifact is tracked by git.

## Authoritative sources

- `DEVELOPMENT.md` — plan revision 2, milestone status, decisions, verification log.
- `README.md` — build/run/debugger usage (some sections document planned M4–M7 behavior not yet implemented).
- `scripts/verify.sh` — required Makefile target list and hygiene checks.
