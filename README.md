# BAREMETAL: ONYX

BAREMETAL: ONYX is a small freestanding higher-half x86-64 kernel that boots under QEMU
via Limine, paired with a Linux host debugger that talks to QEMU's GDB stub
directly over the GDB Remote Serial Protocol (RSP). The debugger has a compact,
radare2-visual-style terminal interface (Textual) with live disassembly, a
single-function control-flow graph, registers, ELF symbols, memory, DWARF
variables and hardware watchpoints. Every value shown in the interface comes
from the running target or the kernel ELF — there are no simulated or invented
registers, instructions or memory.

## Current status

`DEVELOPMENT.md` is the authoritative living plan, decisions log and status
record. At the time of writing:

Milestones M0–M8 and expansion Phases 0–8 are complete: the original Limine
ISO build, serial boot, kernel GDT/IDT/workload and RSP debugger are joined by
4-level paging and a physical page allocator, PIC/PIT timer interrupts, a
ring-3 init process loaded from Limine modules with int `0x80` syscalls and a
read-only VFS, debugger register/memory writes, hardware watchpoints and DWARF
variable inspection, plus optional KVM/UEFI boot, a raw USB image target and a
CI workflow. `sh scripts/verify.sh` (or `make verify`) runs the full
clean-build, serial, selftest, unit, real-QEMU integration and hygiene suite,
including optional KVM and UEFI checks when the host supports them. The final
local run passed with 263 unit tests, 11 live-QEMU integration tests, and both
optional KVM and UEFI smoke checks.

## Architecture

Two halves: a freestanding higher-half x86-64 kernel that boots under QEMU via
Limine, and a Python host debugger that speaks RSP directly to QEMU's built-in
GDB stub. They are wired together only through TCP `127.0.0.1:1234`.

### Build pipeline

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
                       |  limine bios-install (Limine host tool, built on demand)
                       v
                  build/onyx.iso   (BIOS + UEFI; Limine modules: /init.elf, /hello.txt)
                       |
                       |  make usb  ->  build/onyx-usb.img (raw, byte-identical, validated)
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

### Host debugger

```text
Python debugger (host, .venv, PYTHONPATH=debugger)
  baremetal_onyx package:
    rsp/        RSP codec, transport, remote session
    registers   target.xml + xi:include parsing, g/G decode/encode
    target      memory/breakpoints/watchpoints, stop classification
    symbols     ELF .symtab
    dwarf       bounded DWARF variable evaluation
    disasm      Capstone disassembly
    cfg         single-function intraprocedural CFG
    controller  async state machine, writes, watchpoints
    ui/         Textual TUI (seven panels) + theme
        |
        |  TCP 127.0.0.1:1234, direct RSP (no GDB subprocess)
        |  target.xml + g/G, m/M memory, P registers,
        |  Z0/z0 breakpoints, Z2/Z3/Z4 watchpoints, s/c, 0x03 pause
        v
   (attaches to the QEMU guest above)
```

## Debugger screenshot

![BAREMETAL: ONYX live debugger — real QEMU capture](docs/screenshots/onyx-debugger.svg)

Live capture from the running QEMU target (no mock data). Seven Textual panels —
disassembly, control-flow graph, registers, ELF symbols, memory, DWARF variables
and hardware watchpoints — showing a real stop inside `workload_loop` with a live
memory view and an armed hardware write watchpoint. Captured headlessly with
Textual Pilot against the live QEMU GDB stub.

### Directory layout

```text
Makefile                  # kernel + userland build, ISO/USB, QEMU run, tests, verification
README.md                 # this file
DEVELOPMENT.md            # plan, decisions, phase/milestone status, verification log
requirements.txt          # runtime Python deps (textual, capstone, pyelftools)
requirements-dev.txt      # -r requirements.txt + pytest + pytest-asyncio
pytest.ini                # pythonpath=debugger, testpaths=debugger/tests
kernel/                   # linker script, limine.conf, headers, C and GNU asm sources
user/                     # ring-3 init ELF, minimal libc, linker script, /hello.txt
scripts/                  # ISO/USB, serial/debug run, KVM/OVMF checks, verify helpers
.github/workflows/        # CI running make verify under TCG on Ubuntu
third_party/limine/       # pinned Limine v12.12.0 boot files + provenance/license
debugger/baremetal_onyx/  # host Python package (RSP, target, symbols, DWARF, disasm, cfg, controller, ui)
debugger/tests/unit/      # pytest, no QEMU
debugger/tests/integration/  # pytest with real QEMU (qemu_harness.py)
docs/screenshots/         # real live-QEMU debugger capture used by this README
```

## Prerequisites

Kernel/build tools on the host (Arch Linux package names in parentheses):

- GCC (`gcc`), GNU binutils (`binutils`, providing `as`/`ld`/`nm`/`readelf`/`objdump`)
- GNU make (`make`)
- QEMU x86-64 (`qemu-system-x86_64`, package `qemu-system-x86` or `qemu-full`)
- `xorriso` (used directly with `-as mkisofs`)
- `timeout` (GNU coreutils)
- Limine host tool is built from the vendored source in `third_party/limine/`
  by `make iso`; it is not committed.

`nasm` and `mkisofs` are **not** required.

Host Python:

- Python 3.14 (tested with 3.14.10) in a project-local `.venv`, with pinned
  dependencies from `requirements-dev.txt` (Textual 8.2.8, Capstone 5.0.9,
  pyelftools 0.33, pytest 9.2.0, pytest-asyncio 1.5.0).
- Do **not** install these into the system Python. Always use `.venv/bin/python`
  or activate the venv.

QEMU runs with TCG single-threaded by default (`-accel tcg,thread=single`),
which is deterministic and reliable for GDB-stub debugging. KVM is optional and
never used implicitly: `make run-serial-kvm`, `make run-debug-kvm`,
`make debug-kvm` or `QEMU_ACCEL=kvm` first validate `/dev/kvm` (character device,
read/write) and `vmx`/`svm` CPU support. If validation fails the command stops
with an actionable error instead of silently falling back to TCG. Breakpoint and
stepping behavior may be less predictable under KVM; use TCG for debugging.

UEFI boot is optional: `make run-serial-uefi` locates OVMF firmware (or uses
`ONYX_OVMF_FIRMWARE`, or `ONYX_OVMF_CODE` + `ONYX_OVMF_VARS`) and boots the same
ISO in UEFI mode. Missing OVMF is an error for that target; `make verify` skips
only its optional UEFI smoke check when no firmware is installed.

## Setup and build

All commands are Fish-compatible. Run them from the repository root.

Create the virtual environment only if it does not already exist, then install
dependencies:

```fish
if not test -x .venv/bin/python
    python3 -m venv .venv
end
./.venv/bin/python -m pip install -r requirements-dev.txt
```

Optionally activate it in your shell (not required if you use `.venv/bin/python`):

```fish
source .venv/bin/activate.fish
```

Build the kernel ELF, ring-3 init ELF and hybrid BIOS/UEFI ISO
(`build/kernel.elf`, `build/user.elf`, `build/onyx.iso`):

```fish
make iso
```

Create a validated raw hybrid BIOS/UEFI image suitable for writing to a USB
device or disk (`build/onyx-usb.img`):

```fish
make usb
```

`make usb` validates the ISO's size, MBR boot signature and nonempty partition
table, then copies it byte-identically inside `build/`; it never opens or
writes a block device itself, and prints a `dd` command you can review. Boot
from physical hardware has not been tested on this project.

`make clean` removes `build/` (kernel/user objects, ELFs, ISO, USB image, staged
ISO directory, logs, kernel map). It does **not** remove `.venv/` or
`third_party/`.

## Running the kernel

Serial boot check — bounded QEMU run, serial log to `build/logs/serial.log`,
printed to the terminal; succeeds when the `serial boot OK` marker is present.
`make verify` additionally requires all boot markers (`Paging enabled`,
`timer IRQ ok`, `VFS files:`, `ring3: init complete, status=42`,
`workload started`), demonstrating paging, the 100 Hz timer IRQ, the VFS,
ring-3 init and the kernel workload:

```fish
make run-serial
```

Optional accelerated and firmware variants:

```fish
make run-serial-kvm   # KVM; validates /dev/kvm + vmx/svm first; log serial-kvm.log
make run-serial-uefi  # UEFI via OVMF; log serial-uefi.log
```

Run under QEMU with the GDB stub enabled (`-gdb tcp:$GDB_HOST:$GDB_PORT`, no
`-S`; the kernel boots immediately and QEMU stops the vCPU when a debugger
attaches). Serial output is visible on the console:

```fish
make run-debug
```

Use `make run-debug-kvm` for the same debug target under KVM, or set
`QEMU_ACCEL` (supported values: `tcg`, `tcg,thread=single`,
`tcg,thread=multi`, `kvm`).

In a second terminal, launch the debugger UI:

```fish
make debugger
```

Or run the Python entry point directly:

```fish
env PYTHONPATH=debugger ./.venv/bin/python -m baremetal_onyx --kernel build/kernel.elf --host 127.0.0.1 --port 1234
```

Add `--no-connect` to start disconnected and connect with F4/`r` later.

A single-command wrapper that starts QEMU, launches the TUI, and cleans up
QEMU on exit:

```fish
make debug
```

`make debug-kvm` runs the same wrapper with KVM validated first.
`make run-debug` + `make debugger` remain available for two-terminal use.

### GDB stub security

The QEMU GDB stub (`-gdb tcp:...`) is **unauthenticated**: anyone who can reach the TCP port can attach, inspect registers and memory, and control the target. The `run_debug.sh` and `run_qemu_debug.sh` wrappers therefore bind the stub to `127.0.0.1` (loopback only) by default. To intentionally allow a non-loopback bind, export `ONYX_ALLOW_REMOTE_GDB=1` first — this is unsafe outside a trusted, isolated network and is not recommended.

If the GDB port is busy, choose another port with `GDB_PORT`:

```fish
env GDB_PORT=1235 make run-debug
env PYTHONPATH=debugger ./.venv/bin/python -m baremetal_onyx --kernel build/kernel.elf --host 127.0.0.1 --port 1235
```

## Debugger usage

See `DEVELOPMENT.md` for exact specifications.

1. Start the target with `make run-debug` (it boots normally; QEMU stops the
   vCPU when the debugger attaches, so the workload is already running and real
   kernel addresses are visible).
2. Start the debugger with `make debugger` or the CLI above. It attempts to
   connect automatically.
3. Use F4/`r` to detach/reconnect at any time, including after a dropped
   connection.

### Screen layout

- **Header:** title, protocol, current state, and stop reason.
- **Panels:** seven panels — **DISASSEMBLY** (dominant width), **CONTROL FLOW**,
  **REGISTERS**, **VARIABLES**, **WATCHPOINTS**, **SYMBOLS**, **MEMORY**. Wide
  terminals show all seven; narrow terminals show one active panel at a time and
  use `1`–`7`/Tab to switch.
- **Footer:** context-sensitive key hints for the current state.
- **Theme:** black background, compact monospace layout, distinct styles for
  addresses, mnemonics, registers, operands, symbol labels, current RIP, cursor,
  breakpoints, true/false CFG edges, errors and stale/disconnected data. No
  animations.

### Key bindings

Global function keys take priority; letter aliases work when focus is not in a
text input.

| Key | Action |
|---|---|
| `F5` / `c` | Continue |
| `F6` / `p` | Pause a running target |
| `F10` / `s` | Single-step (when stopped) |
| `F2` / `b` | Toggle breakpoint at the disassembly cursor |
| `F4` / `r` | Reconnect / detach and reconnect |
| `m` | Open memory address/symbol input |
| `w` | Open memory write input: `<address-or-symbol> <hex bytes>` |
| `v` | Open register write input: `<register>=<value>` |
| `t` | Toggle an 8-byte hardware write watchpoint at the disassembly cursor |
| `Esc` | Leave the active input (return focus) |
| `1`–`7` / `Tab` | Focus/select a panel (narrow layout switches active panel) |
| `Up` / `Down` | Move the disassembly cursor (or symbol selection) |
| `Home` / `h` | Return the disassembly cursor to the real RIP |
| `Enter` | On a symbol: show it in the disassembly view |
| `q` | Quit |

### Important semantics

- **Cursor vs RIP:** the cursor is where breakpoint toggling and navigation act;
  the real RIP is a separate highlight and only moves when the target stops at a
  new address.
- **Running state is stale:** while the target runs, register, memory and
  disassembly content is marked stale/dimmed rather than presented as live.
  Target-changing actions (continue, step, breakpoint, cursor/RIP navigation,
  memory/register writes, watchpoints) are disabled. Pause (F6/`p`), Reconnect
  (F4/`r`), panel switching (`1`–`7`/Tab), and Quit (`q`) remain active.
- **Disconnected/connecting:** no target snapshot is kept; panels show explicit
  placeholders ("no data"), never old values as if live.
- **Memory:** hex + ASCII, read/write while stopped. The default view is raw
  stack memory at the real RSP; `m` opens an address or symbol input. `w` writes
  hex bytes via bounded RSP `M` packets to a hex address (or listed symbol name)
  and then re-anchors the view on the written address. Qwords that exactly equal
  known symbol addresses are annotated as "symbol match"; this is **not** a
  backtrace. Read failures display an explicit unreadable message, distinct from
  zero bytes.
- **Register writes:** `v` accepts `<register>=<value>` (decimal or `0x` hex),
  writes with RSP `P`, and verifies the value by reading registers back from the
  target. Errors and target rejections are shown in the status line.
- **Breakpoints and watchpoints:** software breakpoints use `Z0`/`z0`; the
  debugger caches the original bytes and overlays them in disassembly so `0xCC`
  is never displayed as code. `t` toggles an 8-byte hardware write watchpoint at
  the disassembly cursor; the controller also supports hardware write/read/access
  watchpoints (`Z2`/`Z3`/`Z4`). Watchpoint stop replies (`watch`/`rwatch`/`awatch`)
  are classified and shown in the status line. Detach removes all active breakpoints and watchpoints.
  Hardware slots are limited by the emulated CPU, so the target may reject
  additional watchpoints with a clear error.
- **DWARF variables:** the **VARIABLES** panel reads DWARF from the kernel ELF,
  resolves variables in lexical scope at the live RIP, and evaluates common
  location expressions against current target registers and memory. Reads are
  bounded (64 KiB per variable, at most 256 array elements shown); unsupported
  expressions, malformed debug info and read failures are reported explicitly,
  never replaced with invented values.
- **Symbols:** only real ELF `.symtab` function symbols are listed. `Enter` jumps
  the disassembly view to that symbol, reading live target bytes.
- **Disassembly:** anchored at a function-symbol start (or requested address when
  no containing symbol exists) and decoded forward; a RIP or cursor inside
  another instruction is shown as a clearly labeled unaligned decode.

## Testing and verification

- **Unit tests** (`debugger/tests/unit`, `make test`): pytest with no
  QEMU. Fakes are allowed only at I/O boundaries (test RSP server, fake
  controller for Textual Pilot); production entry points never select a fake
  backend. Coverage target is 80% for pure Python modules.
- **Integration tests** (`debugger/tests/integration`, `make test-integration`): pytest against real QEMU only. `qemu_harness.py` starts a fresh QEMU
  instance per test/module with TCG, a free loopback port and serial to a log,
  waits for the workload-started marker with a deadline, and always kills its
  process group. Test facts come only from the real target, including live
  memory/register writes (restored afterwards), hardware watchpoints and DWARF
  variable evaluation. Missing QEMU, ISO or tools fail; tests never skip as a
  pass.
- **Exception selftests** (`make selftest`, also `make run-selftest`): builds and runs separate self-test images for `#UD` (no
  hardware error code) and `#GP` (with error code), checks the expected vector
  marker and that the handler halted; the handler also prints the saved
  RIP/CS/RFLAGS/RSP frame and registers. Normal images contain no deliberate traps.
- **Serial boot check** (`make run-serial`): bounded QEMU run; passes when
  `serial boot OK` appears in `build/logs/serial.log`. `make verify` requires
  that marker plus `Paging enabled`, `timer IRQ ok`, `VFS files:`,
  `ring3: init complete, status=42`, and `workload started`.
- **CI:** `.github/workflows/ci.yml` runs `make verify` under TCG on Ubuntu
  with Python 3.12 and uploads `build/logs` and `build/test-logs` when a run
  fails. KVM is not required in CI.

### `make verify`

`make verify` invokes `scripts/verify.sh` (a POSIX `/bin/sh` script that can be run from anywhere; it `cd`s to the repository
root). It performs, and fails loudly on the first failure:

1. Preflight check that the Makefile has the required targets (`clean`, `iso`,
   `usb`, `run-serial`, `run-serial-kvm`, `run-serial-uefi`, `run-debug-kvm`,
   `debug-kvm`, `test`, `test-integration`, and `selftest` or `run-selftest`),
   plus `sh -n` syntax checks for `scripts/*.sh`.
2. `make clean` (removes only `build/`).
3. `make iso` and checks `build/onyx.iso` exists.
4. `make run-serial` and checks `build/logs/serial.log` has the boot markers
   listed above.
5. `make usb`, checks `build/onyx-usb.img` is non-empty and matches the ISO.
6. Optional KVM smoke (`make run-serial-kvm`) when `scripts/check_kvm.sh`
   reports KVM usable; otherwise prints why it was skipped. When available it
   must pass and its serial log must have the boot markers.
7. Optional UEFI smoke (`make run-serial-uefi`) when `scripts/find_ovmf.sh`
   finds OVMF firmware; otherwise prints a skip. When available it must pass and
   its serial log must have the boot markers.
8. Exception selftests via the detected target.
9. Unit tests via `make test`.
10. Real-QEMU integration tests via `make test-integration`.
11. Git hygiene: fails if generated/cache paths (`build/`, `.venv/`,
    `__pycache__`, `.pytest_cache`, `htmlcov`, `.coverage`, `*.pyc`/`*.pyo`,
    `*.log`, or the built `third_party/limine/limine`) are tracked by git. It
    does not fail on legitimate untracked source files.
12. Checks that no QEMU process using `onyx.iso` or `onyx-usb.img` is still
    running. It does **not** kill processes automatically (to avoid touching
    unrelated QEMU instances); it reports them and fails.

A missing dependency, failed test, skipped required target or leaked BAREMETAL: ONYX
QEMU process means verification fails. The script prints a concise PASS summary
only after every step succeeds.

## Limitations and model boundaries

Kernel / system scope (deliberate, see `DEVELOPMENT.md`):

- Implemented: 4-level paging with 4 KiB kernel pages and 2 MiB huge pages for
  the HHDM (one page directory, so up to 1 GiB of physical memory; larger RAM is
  rejected with an explicit error), a physical page allocator, remapped 8259 PIC (vectors 32–47) and
  100 Hz PIT timer, a single ring-3 init ELF loaded from Limine modules with
  int `0x80` syscalls, a read-only module-backed VFS and a minimal userspace
  libc. Ring-3 `write`, `exit`, `ticks`, `yield`, `getpid`, `open`, `read` and
  `close` are implemented.
- Remaining limits: one address space and one init process, no scheduler or
  preemptive multitasking, no SMP, networking, writable disks/filesystems,
  graphics mode or interrupt-driven I/O. Serial output is polled, the VFS is
  read-only, and user programs must be statically linked x86-64 `ET_EXEC`
  images.
- Interrupts are enabled only for the timer self-test and the ring-3 yield
  path, then disabled again before the permanent debugger workload loop so
  debugger tests stay deterministic. Exception handlers still print
  diagnostics and halt; there is no exception resume.
- Single vCPU under QEMU. TCG is the default and tested configuration; KVM,
  UEFI and the raw USB image are supported through optional targets, but boot
  from physical hardware has not been tested and `make usb` never writes a
  block device. KVM breakpoint/stepping behavior may differ from TCG.
- KASLR is disabled in `limine.conf`; debugger symbols assume linked ELF
  addresses match runtime addresses (tests verify live bytes against the ELF).

Debugger boundaries:

- Memory and registers are writable while stopped: memory writes use bounded
  RSP `M` packets and register writes use `P` (with fresh `g` readback). Hardware
  watchpoints use `Z2`/`Z3`/`Z4` for write/read/access and are limited by the
  target's available debug slots. Software breakpoints still use `Z0`/`z0`.
- No decompilation. DWARF variable inspection supports common location
  expressions and bounded reads only; it does not provide full stack unwinding
  or call-frame backtraces. Variables that cannot be located or read are shown
  with an explicit error rather than a fabricated value.
- No full stack unwinding: the memory panel shows raw memory at real RSP with
  exact symbol-address matches only.
- Disassembly is linear-sweep and anchored at a function symbol start or the
  requested address; it does not decode backwards to hide a misaligned RIP.
- CFG is a single-function, intraprocedural linear-sweep graph. Calls fall
  through and are annotated; indirect jumps and out-of-function targets are
  shown as unknown/external; there is no jump-table recovery or interprocedural
  analysis. Invalid/truncated decoding or a symbol without a size makes the CFG
  incomplete/unavailable with a reason.
- Registers are decoded from the `g` packet using QEMU's advertised target XML
  plus its `xi:include` files; writes use `P`/`G` and are verified against a
  fresh `g` read.

## Troubleshooting

- **GDB port 1234 already in use:** find the listener with
  `ss -ltnp | grep 1234` (or `lsof -i :1234`), stop the stale process, or use
  another port (`env GDB_PORT=1235 make run-debug` and `--port 1235` for the
  debugger).
- **Stale QEMU left behind:** inspect with `pgrep -af qemu-system-x86_64`, then
  `kill <pid>`. Avoid `pkill -f qemu-system-x86_64`, which would kill unrelated
  QEMU sessions on your machine. `make verify` refuses to finish if a BAREMETAL: ONYX
  QEMU is still running.
- **Serial output / boot check fails:** inspect `build/logs/serial.log`.
  `run-serial` prints the log and fails if the expected marker is missing. The
  script runs QEMU with output redirected; to see firmware/Limine errors, run
  QEMU manually with serial on the terminal:

  ```fish
  qemu-system-x86_64 -M q35 -m 128M -display none -monitor none -nic none -no-reboot -boot d -cdrom build/onyx.iso -accel tcg,thread=single -serial stdio
  ```

  `timeout` terminating QEMU with status 124 (or 137 after `-k 1`) is expected
  — the kernel is designed to loop forever after booting; `make run-serial`
  still exits 0 when the serial marker is present.
- **`qemu-system-x86_64: command not found` or missing `xorriso`/`timeout`:**
  install the host packages listed in Prerequisites; these are kernel/build
  dependencies, not Python packages.
- **Python import errors / missing modules:** make sure you use
  `./.venv/bin/python` or `make` targets that use it, then re-run
  `./.venv/bin/python -m pip install -r requirements-dev.txt`. Do not install
  into the system Python.
- **Limine boot failure / no serial output:** confirm `make iso` rebuilt
  `build/onyx.iso` after kernel changes and that `third_party/limine/limine`
  built successfully. Check the QEMU console output using the manual invocation
  above. `make clean` then `make iso` forces a clean rebuild; `make clean` does
  not remove `.venv` or `third_party`.
- **KVM target fails before booting:** `scripts/check_kvm.sh` requires
  `/dev/kvm` to be a readable/writable character device and `vmx` or `svm` in
  `/proc/cpuinfo` (override only for tests with `KVM_DEVICE`/`KVM_CPUINFO`).
  TCG remains the default; KVM never falls back silently. Use TCG for
  deterministic debugger breakpoints/stepping.
- **UEFI target fails:** install OVMF (for example `ovmf` on Arch or Ubuntu), or
  point the scripts at firmware with `ONYX_OVMF_FIRMWARE` (combined image) or
  `ONYX_OVMF_CODE` + `ONYX_OVMF_VARS` (split code/variables files).
  `scripts/find_ovmf.sh` prints the selected firmware.
- **`make usb` fails:** it requires a built `build/onyx.iso` with a valid MBR
  boot signature and nonempty partition table; re-run `make iso`. The output is
  `build/onyx-usb.img`; review the printed `dd` command before writing any
  physical device yourself.
- **`make verify` fails at "no rule to make target":** a required target is
  missing from the Makefile or the selftest target has a different name; align
  it in the Makefile (`scripts/verify.sh` accepts `selftest` or `run-selftest`).
- **CI fails or logs are needed:** GitHub Actions runs `make verify` under TCG
  with Python 3.12; failed runs upload `build/logs` and `build/test-logs` as an
  artifact.

## Development notes

- Read `DEVELOPMENT.md` for milestones, detailed design decisions, test plan
  and the live status/verification log. Do not duplicate its status table here.
- Vendored Limine v12.12.0 files, checksums and upstream license are documented
  in `third_party/limine/PROVENANCE.md` and `third_party/limine/LICENSE`.
- The kernel, userspace and host debugger are released under the MIT license
  (see `LICENSE`). Vendored Limine v12.12.0 files retain their own BSD-2-Clause
  license (see `third_party/limine/LICENSE` and `PROVENANCE.md`).
- Kernel sources are freestanding C + GNU assembly (`gcc`, `as`, `ld`); the
  host debugger is Python in `.venv`; both build dependencies and Python
  dependencies are kept separate.
- Shell examples in this README are Fish-compatible; helper scripts in
  `scripts/` are POSIX `sh`.
