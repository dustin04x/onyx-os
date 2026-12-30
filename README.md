# BAREMETAL: ONYX

A small freestanding higher-half x86-64 kernel that boots under QEMU via Limine,
paired with a Python terminal debugger that speaks QEMU's built-in GDB Remote
Serial Protocol (RSP) directly. Every register, instruction, symbol, variable
and memory byte shown by the debugger is real target data or kernel ELF data —
nothing is simulated or invented.

[Architecture](#architecture) · [Quick start](#quick-start) · [Debugger](#debugger) · [Verification](#verification) · [Scope](#scope-and-limits) · [Development](DEVELOPMENT.md)

![BAREMETAL: ONYX debugger attached to a live QEMU target](docs/screenshots/onyx-debugger.png)

*Live `make debug` session: the QEMU guest is stopped in `test_function`, with
disassembly, control-flow graph, registers, DWARF variables, symbols and raw
memory all read from the running target. [Animated recording](docs/screenshots/onyx-debugger.gif).*

## Demos

### Boot in QEMU

`make clean && make iso`, then `make run-serial` under QEMU TCG. The serial log
shows Limine, paging, the 100 Hz timer IRQ, the read-only VFS, ring-3 init and
the workload loop.

![Recording of make clean && make iso, then make run-serial](docs/screenshots/onyx-boot.gif)

*[Static screenshot](docs/screenshots/onyx-boot.png).*

### Debug a live target

`make debug` starts QEMU with a loopback GDB stub, waits for `workload started`,
opens the Textual debugger and cleans up QEMU on exit. The recording shows a real
memory read, hardware watchpoint, single-steps, continue and pause.

![Recording of make debug, stepping and pausing the real target](docs/screenshots/onyx-debugger.gif)

*[Static screenshot](docs/screenshots/onyx-debugger.png).*

Both recordings are generated from real runs by the VHS tapes in
`docs/recordings/`. Regenerate them with [VHS](https://github.com/charmbracelet/vhs)
and Fira Code installed:

```fish
env -u NO_COLOR COLORTERM=truecolor vhs docs/recordings/boot.tape
env -u NO_COLOR COLORTERM=truecolor vhs docs/recordings/debugger.tape
```

## Video

A silent, 5:20 YouTube-style explainer renders from the Remotion project in
`video/`:

- [Explainer video](docs/video/onyx-explained.mp4) — 1920×1080, 30 fps, H.264,
  no audio track and no subtitle files; the lower ~14% is kept clear for
  captions added at upload time.
- [Production prompt](docs/video/PROMPT.md) — the full visual/accuracy brief.
- [Voiceover and on-screen copy](docs/video/SCRIPT.md) — scene timings and script.
- [Render and asset notes](docs/video/README.md) — reproducible render command
  and how the real terminal footage was captured.

## Architecture

```mermaid
flowchart LR
    subgraph Build["Build pipeline"]
        direction TB
        K["kernel/src/** + kernel/linker.ld"] --> KE["build/kernel.elf<br/>higher half at 0xffffffff80000000"]
        U["user/src/** + user/user.ld"] --> UE["build/user.elf<br/>ring 3 at 0x400000"]
        KE --> ISO["build/onyx.iso<br/>hybrid BIOS + UEFI"]
        UE --> ISO
        L["kernel/limine.conf<br/>third_party/limine/"] --> ISO
        ISO -->|make usb| USB["build/onyx-usb.img<br/>validated raw copy"]
    end

    subgraph Guest["QEMU guest — BAREMETAL: ONYX"]
        KERNEL["Higher-half kernel<br/>4-level paging + page allocator<br/>GDT/TSS/IDT, 8259 PIC, 100 Hz PIT<br/>COM1 serial, exception handlers"]
        USER["Ring-3 init<br/>int 0x80 syscalls + read-only VFS"]
        KERNEL --> USER
    end

    subgraph Host["Host debugger — Python + Textual"]
        TUI["Seven-panel TUI<br/>disassembly · CFG · registers · variables<br/>watchpoints · symbols · memory"]
    end

    ISO -->|"-cdrom, QEMU TCG by default"| KERNEL
    KERNEL -->|serial markers| LOG["build/logs/serial.log"]
    TUI <-->|"TCP 127.0.0.1:1234<br/>direct RSP, no GDB subprocess"| KERNEL
```

| Component | Responsibility |
|---|---|
| **Kernel** | Limine base revision 6 boot, higher-half entry, own GDT/TSS/IDT, 4-level paging with a physical page allocator, 8259 PIC + 100 Hz PIT, polled COM1 serial, exception diagnostics, klog ring buffer |
| **Userspace** | One ring-3 init ELF from Limine modules; int `0x80` `write`, `exit`, `ticks`, `yield`, `getpid`, `open`, `read`, `close`; module-backed VFS plus writable ramfs; per-process address spaces and fd tables |
| **Debugger** | Textual TUI over an async RSP controller: live disassembly, single-function CFG, registers, ELF function and object symbols, memory, DWARF variables and source mapping, stack unwinding, software breakpoints, `Z2`/`Z3`/`Z4` watchpoints, register/memory writes |
| **Targets & checks** | `build/onyx.iso` (BIOS + UEFI), `build/onyx-usb.img`, optional KVM/UEFI boots, exception selftests, unit and real-QEMU integration tests |

### Debugger data flow

```mermaid
flowchart LR
    UI["ui/<br/>Textual panels + theme"] --> CTRL["controller/<br/>async state machine"]
    CTRL --> TARGET["target<br/>memory · breakpoints · watchpoints"]
    ELF["build/kernel.elf"] --> ANALYSIS["symbols · dwarf · disasm · cfg"]
    ANALYSIS --> CTRL
    TARGET --> RSP["rsp/<br/>RSP codec + transport"]
    RSP <-->|"TCP 127.0.0.1:1234"| STUB["QEMU built-in GDB stub"]
    STUB <--> KERNEL["Running ONYX kernel"]
```

`debugger/baremetal_onyx/` package layout:

```text
rsp/        RSP codec, transport, remote session
registers   target.xml + xi:include parsing, g/G decode and writes
target      memory/breakpoints/watchpoints, stop classification
symbols     ELF .symtab function and object symbols
dwarf       bounded DWARF variable evaluation
source      DWARF line-table source mapping
unwind      frame-pointer and DWARF CFI stack unwinding
errors      typed debugger error hierarchy
disasm      Capstone disassembly
cfg         single-function intraprocedural CFG
controller  async state machine, writes, watchpoints
ui/         Textual TUI (panels) + theme
```

## Quick start

All shell examples are Fish-compatible and run from the repository root.

### Prerequisites

- `gcc`, GNU `binutils` (`as`/`ld`/`nm`/`readelf`/`objdump`), `make`
- `qemu-system-x86_64` (Arch package `qemu-system-x86` or `qemu-full`)
- `xorriso` (invoked with `-as mkisofs`), GNU coreutils `timeout`
- Python 3.12+ in a project-local `.venv`

`nasm` and `mkisofs` are **not** required. Limine's host tool is built from the
vendored `third_party/limine/` sources by `make iso`.

### Python environment

```fish
if not test -x .venv/bin/python
    python3 -m venv .venv
end
./.venv/bin/python -m pip install -r requirements-dev.txt
```

Always use `.venv/bin/python` (or `make` targets); do not install into the
system Python.

### Build and boot

```fish
make iso          # build/kernel.elf, build/user.elf, build/onyx.iso
make run-serial   # bounded QEMU boot check; log in build/logs/serial.log
```

`make run-serial` succeeds when `serial boot OK` appears in the log and exits 0
even though QEMU is stopped by `timeout` (the kernel loops forever by design).

Optional targets validate their prerequisites first and fail explicitly rather
than falling back:

```fish
make usb              # build/onyx-usb.img; validated copy, never writes a device
make run-serial-kvm   # requires /dev/kvm + vmx/svm
make run-serial-uefi  # requires OVMF firmware
make clean            # removes build/ only; keeps .venv/ and third_party/
```

### Run the debugger

```fish
make debug   # start QEMU, wait for workload started, open TUI, clean up on exit
```

For two terminals, or to choose your own port:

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

Add `--no-connect` to start disconnected and attach later with `F4`/`r`. Use
`make debug-kvm` for KVM after validation; TCG (`tcg,thread=single`) is the
default and recommended for deterministic breakpoints and stepping.

**Security:** the QEMU GDB stub is unauthenticated. The wrappers bind it to
loopback only; setting `ONYX_ALLOW_REMOTE_GDB=1` allows a non-loopback bind and
is unsafe outside a trusted isolated network. Override the port with
`env GDB_PORT=1235 make debug`.

## Debugger

Wide terminals show all seven panels: **DISASSEMBLY**, **CONTROL FLOW**,
**REGISTERS**, **VARIABLES**, **WATCHPOINTS**, **SYMBOLS** and **MEMORY**.
Narrow terminals show one active panel at a time (`1`–`7`/`Tab`). Full
specifications live in [`DEVELOPMENT.md`](DEVELOPMENT.md).

### Key bindings

| Key | Action |
|---|---|
| `F5` / `c` | Continue |
| `F6` / `p` | Pause a running target |
| `F10` / `s` | Single-step (when stopped) |
| `F2` / `b` | Toggle breakpoint at the disassembly cursor |
| `F4` / `r` | Reconnect / detach and reconnect |
| `m` | Open memory address or function-symbol input |
| `w` | Write memory: `<address-or-symbol> <hex bytes>` |
| `v` | Write register: `<register>=<value>` |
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
  switching and quit remain active. Disconnected panels show explicit "no data"
  placeholders, never old values as live.
- **Memory and registers:** memory is hex + ASCII at the real RSP by default;
  `m` reads an address or function symbol and `w` writes bounded RSP `M`
  packets. Register writes use RSP `P` and verify the value with a fresh `g`
  readback.
- **Breakpoints and watchpoints:** `Z0`/`z0` software breakpoints cache the
  original bytes so `0xCC` is never shown as code; `t` toggles an 8-byte write
  watchpoint; `Z2`/`Z3`/`Z4` cover write/read/access. Detach removes all active
  breakpoints and watchpoints. Hardware slots are target-limited.
- **DWARF variables:** resolved in lexical scope at the live RIP with bounded
  reads (64 KiB per variable, at most 256 array elements). Unsupported or
  unreadable values are reported explicitly, never invented.
- **Boundaries:** no decompilation or stack unwinding; disassembly is
  linear-sweep and anchored at a function symbol start or requested address;
  the CFG is single-function and intraprocedural.

## Verification

```fish
make test              # unit tests, no QEMU
make test-property     # deterministic Hypothesis property tests (max_examples=200)
make test-cov          # line+branch coverage gate (80% minimum, XML in build/)
make fuzz              # extended Hypothesis fuzz run (max_examples=10000, nightly)
make test-integration  # real-QEMU integration tests
make selftest          # #UD/#GP exception and >2 MiB multi-PT kernel selftests
make verify            # full clean-build and verification suite
```

`make verify` runs `scripts/verify.sh` and fails loudly on the first failure:

```mermaid
flowchart TB
    subgraph Build["Build"]
        A["preflight + scripts syntax"] --> B["make clean && make iso"]
    end
    subgraph Boot["Boot and image checks"]
        C["make run-serial<br/>required boot markers"] --> D["make usb<br/>byte-identical image check"]
        D --> E["optional KVM smoke"]
        E --> F["optional UEFI smoke"]
        F --> G["exception selftests<br/>#UD / #GP"]
    end
    subgraph Tests["Tests"]
        H["unit tests<br/>no QEMU"] --> I["real-QEMU integration tests"]
    end
    subgraph Hygiene["Hygiene"]
        J["tracked-file hygiene"] --> K["no lingering ONYX QEMU"]
    end
    B --> C
    G --> H
    I --> J
```

- Serial verification requires `serial boot OK`, `Paging enabled`,
  `timer IRQ ok`, `VFS files:`, `ring3: init complete, status=42` and
  `workload started` in `build/logs/serial.log`.
- Optional KVM and UEFI smoke checks are skipped only when unavailable, with
  the reason printed.
- Integration tests run against real QEMU only; missing QEMU, ISO or tools
  fail rather than skipping as a pass.
- Hygiene fails if `build/`, `.venv/`, caches, logs or built Limine files are
  tracked by git, or if a BAREMETAL: ONYX QEMU process is still running.
- CI (`.github/workflows/ci.yml`) runs `make verify` under TCG on Ubuntu with
  Python 3.12, then enforces `make test-property` and the 80% line+branch
  coverage gate with `make test-cov`. It uploads `build/coverage.xml`, plus
  `build/logs`, `build/test-logs`, `build/kernel.elf`, `build/kernel.map` and
  `.hypothesis/examples` on failure. `.github/workflows/nightly-fuzz.yml` runs
  the extended `make fuzz` suite on a schedule and uploads Hypothesis failures.

## Project layout

```text
Makefile                  # kernel/user build, ISO/USB, QEMU run, tests, verify
DEVELOPMENT.md            # plan, decisions, phase status, verification log
kernel/                   # linker script, limine.conf, headers, C and GNU asm
user/                     # ring-3 init, minimal libc, linker script, /hello.txt
scripts/                  # ISO/USB, serial/debug wrappers, KVM/OVMF checks, verify
debugger/                 # host Python package, unit tests, real-QEMU integration
docs/recordings/          # VHS tapes for the recordings above
docs/screenshots/         # real live-QEMU PNG/GIF captures used by this README
docs/video/               # silent explainer video, script, prompt, render notes
video/                    # Remotion source and real-footage assets for the video
third_party/limine/       # pinned Limine v12.12.0 files + provenance/license
.github/workflows/ci.yml  # CI: make verify under TCG on Ubuntu
```

## Scope and limits

- Single vCPU, one init process; no scheduler/preemptive multitasking, SMP,
  networking, graphics mode or interrupt-driven I/O. Writable ramfs and
  per-process address spaces/fd tables are implemented for the single process.
- Interrupts are enabled for the timer self-check and ring-3 `yield`, then
  disabled before the permanent workload loop so debugger tests stay
  deterministic. Exception handlers print diagnostics and halt; there is no
  exception resume.
- The HHDM uses 2 MiB pages over one page directory (up to 1 GiB RAM; larger
  RAM is rejected with an explicit error). KASLR is disabled, so linked ELF
  addresses match runtime addresses.
- User programs must be statically linked x86-64 `ET_EXEC` images. The VFS is
  read-only and serial output is polled.
- KVM, UEFI and the raw USB image are optional targets; physical-hardware boot
  has not been tested and `make usb` never writes a block device. KVM
  breakpoint/stepping behavior may differ from TCG.
- DWARF support covers common location expressions, bounded reads, source
  mapping and stack unwinding; jump-table recovery in the CFG remains
  unavailable.

## Troubleshooting

- **GDB port 1234 busy:** inspect with `ss -ltnp | grep 1234`, kill the stale
  process, or use `env GDB_PORT=1235 make debug` (and `--port 1235` for direct
  invocation).
- **Stale QEMU:** inspect with `pgrep -af qemu-system-x86_64` and kill the exact
  PID; avoid `pkill -f qemu-system-x86_64`. `make verify` reports lingering
  BAREMETAL: ONYX QEMU processes without killing them.
- **Serial boot fails:** inspect `build/logs/serial.log`. To watch firmware and
  serial directly:

  ```fish
  qemu-system-x86_64 -M q35 -m 128M -display none -monitor none -nic none -no-reboot -boot d -cdrom build/onyx.iso -accel tcg,thread=single -serial stdio
  ```

- **KVM or UEFI target fails:** KVM needs a read/write `/dev/kvm` and `vmx` or
  `svm` in `/proc/cpuinfo`. UEFI needs OVMF (`ovmf` package, or
  `ONYX_OVMF_FIRMWARE`, or `ONYX_OVMF_CODE` + `ONYX_OVMF_VARS`);
  `scripts/check_kvm.sh` and `scripts/find_ovmf.sh` print what they selected.
- **`make usb` fails:** it requires a valid MBR boot signature and nonempty
  partition table from `build/onyx.iso`; re-run `make iso`. Review the printed
  `dd` command before writing any physical device yourself.
- **Python import errors:** run through `make` or `./.venv/bin/python`, then
  reinstall with `./.venv/bin/python -m pip install -r requirements-dev.txt`.

## Development and license

- [`DEVELOPMENT.md`](DEVELOPMENT.md) is the authoritative plan, decision log,
  milestone/phase status and verification log.
- Vendored Limine v12.12.0 provenance and checksums are in
  `third_party/limine/PROVENANCE.md`.
- BAREMETAL: ONYX is MIT licensed (`LICENSE`); vendored Limine files retain
  their BSD-2-Clause license (`third_party/limine/LICENSE`).
- Kernel sources are freestanding C + GNU assembly; helper scripts under
  `scripts/` are POSIX `sh`; README examples are Fish-compatible.
