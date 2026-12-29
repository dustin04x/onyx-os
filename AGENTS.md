# BAREMETAL: ONYX — AGENTS.md

High-signal notes for agents working on this repo. `README.md` and `DEVELOPMENT.md` cover the implemented project and usage; this file captures what an agent is most likely to get wrong.

## Project shape

- **BAREMETAL: ONYX** = a freestanding higher-half x86-64 kernel (C + GNU asm) booting under QEMU via Limine, a single ring-3 init ELF loaded from Limine modules with int `0x80` syscalls and a read-only VFS, plus a Linux host debugger (Python/Textual) that talks to QEMU's GDB stub over the raw GDB Remote Serial Protocol (RSP).
- Not a web app. No NASM, no mkisofs, no GDB subprocess, no libc in the kernel.
- Kernel entry: `0xffffffff80000000` (higher half). Limine base revision 6.
- Debugger talks TCP `127.0.0.1:1234` by default; decodes `g` via target XML and supports `P`/`G` register writes (verified by fresh `g` readback), `M` memory writes, `Z2`/`Z3`/`Z4` hardware watchpoints and bounded DWARF variable inspection.

## Exact commands (run from repo root)

```fish
# Build kernel ELF + ring-3 init ELF + hybrid BIOS/UEFI ISO
# (build/kernel.elf, build/user.elf, build/onyx.iso)
make iso

# Validated raw hybrid image for USB/disk writing (build/onyx-usb.img)
make usb

# Clean build outputs only (never .venv or third_party)
make clean

# Bounded TCG serial boot check: serial -> build/logs/serial.log,
# succeeds only when paging, timer, VFS, ring-3 status and workload markers appear
make run-serial

# Optional validated KVM / OVMF UEFI serial checks
make run-serial-kvm
make run-serial-uefi

# Unit tests (no QEMU). Uses .venv/bin/python per pytest.ini / requirements-dev.txt
./.venv/bin/python -m pytest debugger/tests/unit

# Full verification (preflight, build, serial, USB, optional KVM/UEFI,
# selftests, unit + real-QEMU integration, tracked-file and QEMU-leak checks)
make verify
```

Makefile targets currently defined: `all`, `iso`, `usb`, `run-serial`, `run-serial-kvm`, `run-serial-uefi`, `run-debug`, `run-debug-kvm`, `debugger`, `debug`, `debug-kvm`, `selftest`, `run-selftest`, `test`, `test-integration`, `verify`, `clean`.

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
- Phase 1 remaps the 8259 PIC to vectors 32–47 and runs PIT channel 0 at 100 Hz; `pic_init()` disables the local APIC via MSR `0x1B` (bit 11) so PIC IRQ0 is delivered under Limine/QEMU. Interrupts are enabled for the boot timer self-check and ring-3 `yield`, then disabled before the permanent workload loop so debugger tests stay deterministic.
- Own GDT/TSS/IDT with `#DF` IST1, a DPL3 `int 0x80` syscall gate, 4-level paging with a 2 MiB HHDM mapping (capped at 1 GiB) and a physical page allocator. Ring 3 uses user selectors `0x2b`/`0x33`; user ELF is `ET_EXEC` at `0x400000` with stack `0x7fc000..0x800000`.

## QEMU / GDB-stub facts (verified live on QEMU 11.1.4)

- Boot: `qemu-system-x86_64 -M q35 -m 128M -accel tcg,thread=single -no-reboot -boot d -cdrom build/onyx.iso -serial file:<log> -gdb tcp:127.0.0.1:1234`
- `run_serial.sh` expects QEMU exit 124 (timeout) or 137 (SIGKILL after `-k 1`) — anything else is a real failure. Timeout is normal because the kernel loops forever.
- Direct RSP (no `gdb` binary): `?` → `T05`, `qSupported`, `target.xml` (+ `xi:include` recursive), `g` blob decoded by XML register order (rax at 0…r15 at 120, rip at 128, eflags 136). `M` memory writes, `P`/`G` register writes with fresh `g` readback verification, `Z0`/`z0` software breakpoints, `Z2`/`Z3`/`Z4` hardware watchpoints, `s` single-step, `c` continue, raw `0x03` interrupt → `T02`, `D` detach (removes breakpoints and watchpoints).
- CPU stuck in real mode (CR0=0x10, EFER=0, CS≠higher-half) = Limine rejected the ELF and is not jumping to the kernel. Check request-section placement and ELF entry first.

## Testing

- Unit tests: `debugger/tests/unit/` — pytest, no QEMU, fakes only at I/O boundaries.
- Integration tests: `debugger/tests/integration/` — real QEMU, no mocks/skips; needs a built ISO. `qemu_harness.py` starts QEMU and polls the serial log for `workload started` (case-insensitive). Coverage includes memory/register writes (modified state restored), hardware watchpoints, live DWARF variables and a Textual Pilot workflow.
- Makefile targets that require optional host capabilities validate them first with explicit errors (KVM: `scripts/check_kvm.sh`; UEFI: `scripts/find_ovmf.sh`); never silently fall back. `scripts/verify.sh` skips only unavailable optional checks and reports the reason.
- `pytest.ini`: `pythonpath = debugger`, `testpaths = debugger/tests`, marker `integration`.
- Never fabricate registers, memory, instructions, or test results. Never use mocked registers/fabricated disassembly in the actual debugger.

## Git & commit hygiene

- Repo-local identity (no global git user on this machine): `dustin04x <dustin04x@users.noreply.github.com>`. Commit messages: `<type>: <description>` (feat/fix/refactor/docs/test/chore/perf/ci).
- `build/`, `.venv/`, `__pycache__/`, `*.log`, `*.py[cod]`, `.pytest_cache`, `htmlcov`, `.coverage`, `third_party/limine/limine(.exe)` are gitignored and must never be tracked.
- `scripts/verify.sh` fails if any generated/cache artifact is tracked by git.

## Authoritative sources

- `DEVELOPMENT.md` — plan revision 3, M0–M8 and Phases 0–8 status, decisions, verification log.
- `.github/workflows/ci.yml` — Ubuntu/Python 3.12 CI running `make verify` under TCG and uploading `build/logs` and `build/test-logs` on failure.
- `README.md` — implemented build, run, debugger, and verification usage.
- `scripts/verify.sh` — required Makefile target list and hygiene checks.
