# BAREMETAL: ONYX

A small freestanding higher-half x86-64 kernel that boots under QEMU via Limine,
plus a Python terminal debugger that speaks QEMU's GDB Remote Serial Protocol
(RSP) directly. Every register, instruction, symbol, variable and memory byte
shown by the debugger comes from the running target or the kernel ELF — there
are no simulated or invented values.

![BAREMETAL: ONYX debugger attached to a live QEMU target](docs/screenshots/onyx-debugger.png)

*Real capture of `make debug`: QEMU TCG target stopped in `test_function`, with
live disassembly, control-flow graph, registers, ELF symbols, DWARF variables
and memory. [Animated recording](docs/screenshots/onyx-debugger.gif).*

## What is in the box

- **Kernel:** Limine base revision 6 boot, higher-half link at
  `0xffffffff80000000`, own GDT/TSS/IDT, 4-level paging with a physical page
  allocator, remapped 8259 PIC + 100 Hz PIT timer, exception handlers, polled
  COM1 serial output, and a permanent CPU workload loop.
- **Userspace:** a single ring-3 init ELF loaded from Limine modules, entering
  at `0x400000`, calling int `0x80` syscalls (`write`, `exit`, `ticks`, `yield`,
  `getpid`, `open`, `read`, `close`) against a read-only module-backed VFS.
- **Host debugger:** Textual TUI with seven panels (disassembly, CFG, registers,
  symbols, memory, DWARF variables, hardware watchpoints), async RSP controller,
  ELF symbols, Capstone disassembly, bounded DWARF evaluation, register/memory
  writes, software breakpoints and `Z2`/`Z3`/`Z4` watchpoints.
- **Image targets:** hybrid BIOS/UEFI ISO (`build/onyx.iso`) and a validated raw
  USB image copy (`build/onyx-usb.img`). `make usb` never writes a block device.
- **Verification:** `make verify` runs clean build, serial boot markers, USB
  validation, exception selftests, unit tests, real-QEMU integration tests,
  optional KVM/UEFI smoke checks and git hygiene.

## Screenshots

**Live serial boot** — `make clean && make iso` followed by `make run-serial`
under TCG, showing the real Limine, paging, timer, VFS, ring-3 and workload
markers:

![Recording of make clean && make iso, then make run-serial](docs/screenshots/onyx-boot.gif)

*[Static screenshot](docs/screenshots/onyx-boot.png).*

**Live debugger** — `make debug` starts QEMU with a loopback GDB stub, waits for
the workload marker, launches the TUI and cleans QEMU up on exit:

![Recording of make debug, stepping and pausing the real target](docs/screenshots/onyx-debugger.gif)

Both recordings are generated from real runs by the VHS tapes in
`docs/recordings/`. To regenerate them on a machine with
[VHS](https://github.com/charmbracelet/vhs) and Fira Code installed:

```fish
env -u NO_COLOR COLORTERM=truecolor vhs docs/recordings/boot.tape
env -u NO_COLOR COLORTERM=truecolor vhs docs/recordings/debugger.tape
```

## Quick start

All commands are Fish-compatible and run from the repository root.

### Prerequisites

- `gcc`, GNU `binutils` (`as`/`ld`/`nm`/`readelf`/`objdump`), `make`
- `qemu-system-x86_64` (package `qemu-system-x86` or `qemu-full` on Arch)
- `xorriso` (invoked with `-as mkisofs`), GNU coreutils `timeout`
- Python 3.14 in a project-local `.venv`

`nasm` and `mkisofs` are **not** required. Limine's host tool is built from the
vendored `third_party/limine/` sources by `make iso`.

### Setup and build

```fish
if not test -x .venv/bin/python
    python3 -m venv .venv
end
./.venv/bin/python -m pip install -r requirements-dev.txt
```

Build the kernel ELF, ring-3 init ELF and hybrid BIOS/UEFI ISO
(`build/kernel.elf`, `build/user.elf`, `build/onyx.iso`):

```fish
make iso
```

Create the validated raw USB image copy (`build/onyx-usb.img`):

```fish
make usb
```

`make clean` removes only `build/`; it does not touch `.venv/` or
`third_party/`.

### Run the kernel

Bounded serial boot check; logs to `build/logs/serial.log` and succeeds on the
`serial boot OK` marker:

```fish
make run-serial
```

Optional KVM and UEFI variants (they validate prerequisites and fail with an
explicit error rather than silently falling back):

```fish
make run-serial-kvm    # requires /dev/kvm + vmx/svm
make run-serial-uefi   # locates OVMF firmware
```

Start QEMU with the GDB stub on `127.0.0.1:1234` (boots immediately; the vCPU
stops when a debugger attaches):

```fish
make run-debug
```

### Run the debugger

Single-command wrapper — starts QEMU, launches the TUI and cleans up QEMU on
exit:

```fish
make debug
```

Two-terminal workflow:

```fish
# terminal 1
make run-debug

# terminal 2
make debugger
```

Or invoke the Python entry point directly:

```fish
env PYTHONPATH=debugger ./.venv/bin/python -m baremetal_onyx --kernel build/kernel.elf --host 127.0.0.1 --port 1234
```

Add `--no-connect` to start disconnected and attach later with `F4`/`r`.
Use `make debug-kvm` or `make run-debug-kvm` for KVM after validation; TCG is
the default and the tested configuration for deterministic debugging.

The GDB stub is **unauthenticated** and binds to loopback only. Exporting
`ONYX_ALLOW_REMOTE_GDB=1` permits a non-loopback bind and is unsafe outside a
trusted isolated network. To use another port: `env GDB_PORT=1235 make debug`.

## Architecture

```text
kernel/src/*.S, *.c  +  kernel/linker.ld          user/src/*.S, *.c  +  user/user.ld
        |  gcc / GNU as / ld (freestanding)                |
        v                                                  v
   build/kernel.elf (higher half, 0xffffffff80000000)   build/user.elf (ring-3, 0x400000)
        |                                                  |
        +------------------+   +----------------------------+
                           v   v
            kernel/limine.conf  +  third_party/limine/*  +  user/hello.txt
                       |
                       |  scripts/make_iso.sh  (xorriso -as mkisofs, hybrid ISO)
                       |  Limine host tool (bios-install)
                       v
                  build/onyx.iso   (BIOS + UEFI; Limine modules: /init.elf, /hello.txt)
                       |
                       |  make usb  ->  build/onyx-usb.img (raw, byte-identical copy)
                       v
            qemu-system-x86_64  (TCG single-threaded by default; KVM/UEFI optional)
                       |  -cdrom build/onyx.iso  -serial file:build/logs/serial.log
                       |  -gdb tcp:127.0.0.1:1234  (no -S; boots immediately)
                       v
            QEMU guest: BAREMETAL: ONYX
              higher-half x86-64, 4-level paging + physical page allocator
              GDT/TSS/IDT, 8259 PIC (vectors 32-47), 100 Hz PIT timer
              ring-3 init ELF from Limine modules, int 0x80 syscalls, read-only VFS
              polled COM1 serial, QEMU built-in GDB stub
```

The host debugger connects to QEMU's built-in GDB stub over TCP
`127.0.0.1:1234` using its own RSP codec — no GDB subprocess. Its package
layout is:

```text
baremetal_onyx/
  rsp/        RSP codec, transport, remote session
  registers   target.xml + xi:include parsing, g/register writes
  target      memory/breakpoints/watchpoints, stop classification
  symbols     ELF .symtab function symbols
  dwarf       bounded DWARF variable evaluation
  disasm      Capstone disassembly
  cfg         single-function intraprocedural CFG
  controller  async state machine, writes, watchpoints
  ui/         Textual TUI (seven panels) + theme
```

### Layout

```text
Makefile                  # kernel + userland build, ISO/USB, QEMU run, tests, verify
DEVELOPMENT.md            # living plan, decisions, phase status, verification log
kernel/                   # linker script, limine.conf, headers, C and GNU asm sources
user/                     # ring-3 init ELF, minimal libc, linker script, /hello.txt
scripts/                  # ISO/USB, serial/debug run, KVM/OVMF checks, verify helpers
debugger/                 # host Python package, unit tests, real-QEMU integration tests
docs/recordings/          # VHS tapes for the screenshots and GIFs above
docs/screenshots/         # real live-QEMU captures used by this README
third_party/limine/       # pinned Limine v12.12.0 boot files + provenance/license
.github/workflows/ci.yml  # CI: make verify under TCG on Ubuntu
```

## Debugger reference

Exact specifications live in `DEVELOPMENT.md`.

### Key bindings

| Key | Action |
|---|---|
| `F5` / `c` | Continue |
| `F6` / `p` | Pause a running target |
| `F10` / `s` | Single-step (when stopped) |
| `F2` / `b` | Toggle breakpoint at the disassembly cursor |
| `F4` / `r` | Reconnect / detach and reconnect |
| `m` | Open memory address or function-symbol input |
| `w` | Open memory write input: `<address-or-symbol> <hex bytes>` |
| `v` | Open register write input: `<register>=<value>` |
| `t` | Toggle an 8-byte hardware write watchpoint at the cursor |
| `Esc` | Leave the active input |
| `1`–`7` / `Tab` | Select panel (narrow layout switches the active panel) |
| `Up` / `Down` | Move the disassembly cursor (or symbol selection) |
| `Home` / `h` | Return the disassembly cursor to the real RIP |
| `Enter` | On a symbol: show it in the disassembly view |
| `q` | Quit |

### Behavior

- **Cursor vs RIP:** the cursor is where breakpoint/navigation actions apply;
  the real RIP is a separate highlight and moves only when the target stops.
- **Running state is stale:** while running, target data is dimmed and marked
  stale; target-changing actions are disabled. Pause, reconnect, panel
  switching and quit stay active.
- **Disconnected:** panels show explicit "no data" placeholders, never old
  values as if live.
- **Memory:** hex + ASCII at the real RSP by default; `m` reads an address or
  function symbol; `w` writes bounded RSP `M` packets and re-anchors the view.
  Symbol-address matches are annotated as "symbol match" (not a backtrace).
- **Register writes:** `v` accepts decimal or `0x` hex, writes with RSP `P`,
  and verifies by reading the value back.
- **Breakpoints/watchpoints:** `Z0`/`z0` software breakpoints cache original
  bytes so `0xCC` is never shown as code; `t` toggles an 8-byte write
  watchpoint. Detach removes all active breakpoints and watchpoints. Hardware
  slots are target-limited.
- **DWARF variables:** resolved in lexical scope at the live RIP with bounded
  reads (64 KiB per variable, at most 256 array elements). Unsupported or
  unreadable values are reported explicitly, never invented.
- **No decompilation, no stack unwinding:** disassembly is linear-sweep and
  anchored at a function symbol start or requested address; CFG is
  single-function intraprocedural.

## Verification

```fish
make test             # unit tests, no QEMU
make test-integration # real-QEMU integration tests
make selftest         # #UD and #GP exception handler selftests
make verify           # full suite below
```

`make verify` runs `scripts/verify.sh`, which fails loudly on the first failure:

1. Preflight: required Makefile targets and `sh -n` syntax checks for `scripts/*.sh`.
2. `make clean` then `make iso`; checks `build/onyx.iso`.
3. `make run-serial`; requires `serial boot OK`, `Paging enabled`,
   `timer IRQ ok`, `VFS files:`, `ring3: init complete, status=42`, and
   `workload started` in `build/logs/serial.log`.
4. `make usb`; checks the raw image matches the ISO.
5. Optional KVM smoke when `scripts/check_kvm.sh` reports KVM usable (otherwise
   reports why it was skipped).
6. Optional UEFI smoke when `scripts/find_ovmf.sh` finds OVMF firmware.
7. Exception selftests (`#UD` without error code, `#GP` with error code).
8. Unit tests (`debugger/tests/unit`, 263 tests at last run).
9. Real-QEMU integration tests (`debugger/tests/integration`, 11 tests at last
   run; no mocks, never skip as pass).
10. Tracked-file hygiene: `build/`, `.venv/`, caches, logs and built Limine
    files must not be tracked.
11. No lingering BAREMETAL: ONYX QEMU process.

CI runs `make verify` under TCG on Ubuntu (`.github/workflows/ci.yml`).

## Scope and limitations

- Single vCPU, one address space and one init process; no scheduler/preemptive
  multitasking, SMP, networking, writable filesystems, graphics mode or
  interrupt-driven I/O.
- Interrupts are enabled for the timer self-check and ring-3 `yield`, then
  disabled before the permanent workload loop so debugger tests stay
  deterministic. Exception handlers print diagnostics and halt (no resume).
- HHDM uses 2 MiB pages over one page directory, supporting up to 1 GiB RAM;
  larger RAM is rejected with an explicit error. KASLR is disabled and symbols
  assume linked ELF addresses match runtime addresses.
- User programs must be statically linked x86-64 `ET_EXEC` images. The VFS is
  read-only and serial output is polled.
- KVM, UEFI and the raw USB image are supported through optional targets, but
  physical-hardware boot has not been tested and KVM breakpoint/stepping
  behavior may differ from TCG.
- Debugger DWARF support covers common location expressions and bounded reads;
  there is no full stack unwinding/backtrace or jump-table recovery in the CFG.

## Troubleshooting

- **Port 1234 busy:** find it with `ss -ltnp | grep 1234`, or use
  `env GDB_PORT=1235 make debug`.
- **Stale QEMU:** inspect with `pgrep -af qemu-system-x86_64` and kill the exact
  PID; avoid `pkill -f qemu-system-x86_64`. `make verify` reports lingering
  BAREMETAL: ONYX QEMU processes without killing them.
- **Serial boot fails:** inspect `build/logs/serial.log`. To watch firmware and
  serial on the terminal:

  ```fish
  qemu-system-x86_64 -M q35 -m 128M -display none -monitor none -nic none -no-reboot -boot d -cdrom build/onyx.iso -accel tcg,thread=single -serial stdio
  ```

  QEMU staying alive until stopped is expected: the kernel loops forever after
  booting. `make run-serial` handles this with `timeout` and exits 0 when the
  expected marker is present.
- **KVM/UEFI target fails:** KVM requires a read/write `/dev/kvm` and `vmx`/`svm`
  in `/proc/cpuinfo`. UEFI requires OVMF (`ovmf` package, or set
  `ONYX_OVMF_FIRMWARE`, or `ONYX_OVMF_CODE` + `ONYX_OVMF_VARS`).
  `scripts/check_kvm.sh` / `scripts/find_ovmf.sh` print the selected host path.
- **`make usb` fails:** it needs a valid MBR boot signature and nonempty
  partition table from `build/onyx.iso`; re-run `make iso`. Review the printed
  `dd` command before writing a physical device yourself.
- **Python import errors:** always run through `make` or `./.venv/bin/python`;
  reinstall with `./.venv/bin/python -m pip install -r requirements-dev.txt`.
- **CI logs:** failed runs upload `build/logs`, `build/test-logs`,
  `build/kernel.elf` and `build/kernel.map` as artifacts.

## Development notes

- `DEVELOPMENT.md` is the authoritative plan, decision log, milestone/phase
  status and verification log.
- Vendored Limine v12.12.0 provenance and checksums are in
  `third_party/limine/PROVENANCE.md`.
- BAREMETAL: ONYX is MIT licensed (`LICENSE`); vendored Limine files retain
  their BSD-2-Clause license (`third_party/limine/LICENSE`).
- Kernel sources are freestanding C + GNU assembly; helper scripts under
  `scripts/` are POSIX `sh`; README examples are Fish-compatible.
