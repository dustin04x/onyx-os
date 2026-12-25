# BAREMETAL: ONYX

BAREMETAL: ONYX is a small freestanding higher-half x86-64 kernel that boots under QEMU
via Limine, paired with a Linux host debugger that talks to QEMU's GDB stub
directly over the GDB Remote Serial Protocol (RSP). The debugger has a compact,
radare2-visual-style terminal interface (Textual) with live disassembly, a
single-function control-flow graph, registers, ELF symbols and memory. Every
value shown in the interface comes from the running target or the kernel ELF —
there are no simulated or invented registers, instructions or memory.

## Current status

`DEVELOPMENT.md` is the authoritative living plan, decisions log and status
record. At the time of writing:

All milestones M0–M8 are implemented: Limine ISO build, serial boot, kernel
GDT/IDT/workload, RSP backend, live disassembly, Textual debugger, honest CFG,
and verification. `sh scripts/verify.sh` (or `make verify`) runs the full
clean-build, serial, selftest, unit, real-QEMU integration and hygiene suite.

## Architecture

```text
kernel/src/*.S, *.c + kernel/linker.ld
        │  gcc / GNU as / ld (freestanding, no libc/runtime/SSE)
        ▼
build/kernel.elf ─────────────┐
kernel/limine.conf            │  scripts/make_iso.sh:
third_party/limine/*          ├─ xorriso hybrid BIOS/UEFI ISO + limine bios-install
                              ▼
                    build/onyx.iso
                              │
                              │  qemu-system-x86_64 (TCG, -no-reboot,
                              │  serial → build/logs/serial.log)
                              ▼
              ┌────────────────────────────────────────┐
              │ QEMU guest: BAREMETAL: ONYX kernel     │
              │ higher-half x86-64, polled COM1        │
              │ QEMU built-in GDB stub                 │
              └────────────────────────────────────────┘
                              ▲
                              │  TCP 127.0.0.1:1234, direct RSP
                              │  (no GDB subprocess; target.xml + g packet,
                              │   Z0/z0 software breakpoints, s/c, 0x03 pause)
                              │
              ┌─────────────────────────────────┐
              │ Python debugger (host, .venv)   │
              │ rsp/remote/registers/target     │
              │ ELF symbols (pyelftools)        │
              │ Capstone disassembly + CFG      │
              │ Textual TUI (five panels)       │
              └─────────────────────────────────┘
```

## Debugger screenshot

![BAREMETAL: ONYX live debugger — real QEMU capture](docs/screenshots/onyx-debugger.svg)

Live capture from the running QEMU target (no mock data). Five Textual panels — disassembly, control-flow graph, registers, ELF symbols and memory — showing a real stop at kernel RIP `0xffffffff80000dcc` inside `workload_loop`. Captured headlessly with Textual Pilot against the live QEMU GDB stub.

### Directory layout

```text
Makefile                  # kernel build, ISO, QEMU run, tests, verification
README.md                 # this file
DEVELOPMENT.md            # plan, decisions, milestone status, verification log
requirements.txt          # runtime Python deps (textual, capstone, pyelftools)
requirements-dev.txt      # -r requirements.txt + pytest + pytest-asyncio
pytest.ini                # pythonpath=debugger, testpaths=debugger/tests
kernel/                   # linker script, limine.conf, headers, C and GNU asm sources
scripts/                  # make_iso.sh, run_serial.sh, verify.sh, debug helpers
third_party/limine/       # pinned Limine v12.12.0 boot files + provenance/license
debugger/baremetal_onyx/  # host Python package (RSP, target, symbols, disasm, cfg, controller, ui)
debugger/tests/unit/         # pytest, no QEMU
debugger/tests/integration/  # pytest with real QEMU (qemu_harness.py)
docs/                     # additional project notes, if any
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
  pyelftools 0.33, pytest 9.2.0).
- Do **not** install these into the system Python. Always use `.venv/bin/python`
  or activate the venv.

QEMU runs with TCG single-threaded by default (`-accel tcg,thread=single`),
which is deterministic and reliable for GDB-stub debugging. KVM is not required;
if you experiment with KVM, expect breakpoint/stepping behavior to be less
predictable and verify it yourself.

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

Build the kernel ELF and hybrid BIOS/UEFI ISO (`build/kernel.elf`,
`build/onyx.iso`):

```fish
make iso
```

`make clean` removes `build/` (kernel objects, ELF, ISO, staged ISO directory,
logs, kernel map). It does **not** remove `.venv/` or `third_party/`.

## Running the kernel

Serial boot check — bounded QEMU run, serial log to `build/logs/serial.log`,
printed to the terminal; succeeds only when the expected boot marker is present:

```fish
make run-serial
```

Run under QEMU with the GDB stub enabled (`-gdb tcp:$GDB_HOST:$GDB_PORT`, no
`-S`; the kernel boots immediately and QEMU stops the vCPU when a debugger
attaches). Serial output is visible on the console:

```fish
make run-debug
```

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
- **Panels:** five panels — **DISASSEMBLY** (dominant width), **CONTROL FLOW**,
  **REGISTERS**, **SYMBOLS**, **MEMORY**. Wide terminals show all five; narrow
  terminals show one active panel at a time and use `1`–`5`/Tab to switch.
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
| `Esc` | Leave the memory input (return focus) |
| `1`–`5` / `Tab` | Focus/select a panel (narrow layout switches active panel) |
| `Up` / `Down` | Move the disassembly cursor (or symbol selection) |
| `Home` | Return the disassembly cursor to the real RIP |
| `Enter` | On a symbol: show it in the disassembly view |
| `q` | Quit |

### Important semantics

- **Cursor vs RIP:** the cursor is where breakpoint toggling and navigation act;
  the real RIP is a separate highlight and only moves when the target stops at a
  new address.
- **Running state is stale:** while the target runs, register, memory and
  disassembly content is marked stale/dimmed rather than presented as live.
  Only pause (and quit) are active.
- **Disconnected/connecting:** no target snapshot is kept; panels show explicit
  placeholders ("no data"), never old values as if live.
- **Memory:** read-only hex + ASCII. The default view is raw stack memory at the
  real RSP. Qwords that exactly equal known symbol addresses are annotated as
  "symbol match"; this is **not** a backtrace. Read failures display an explicit
  unreadable message, distinct from zero bytes.
- **Breakpoints:** software breakpoints via `Z0`/`z0`; the debugger caches the
  original bytes and overlays them in disassembly so `0xCC` is never displayed as
  code. Detach removes all active breakpoints.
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
  process group. Test facts come only from the real target. Missing QEMU, ISO or
  tools fail; tests never skip as a pass.
- **Exception selftests** (`make selftest`, also `make run-selftest`): builds and runs separate self-test images for `#UD` (no
  hardware error code) and `#GP` (with error code), checks serial markers and
  timeout, and confirms each prints the expected vector and return frame then
  halts. Normal images contain no deliberate traps.
- **Serial boot check** (`make run-serial`): bounded QEMU run; passes only when
  the expected serial marker appears in `build/logs/serial.log`.

### `make verify`

`make verify` invokes `scripts/verify.sh` (a POSIX `/bin/sh` script that can be run from anywhere; it `cd`s to the repository
root). It performs, and fails loudly on the first failure:

1. Preflight check that the Makefile has the required targets (`clean`, `iso`,
   `run-serial`, `test`, `test-integration`, and `selftest` or `run-selftest`).
2. `make clean` (removes only `build/`).
3. `make iso` and checks `build/onyx.iso` exists.
4. `make run-serial` and checks `build/logs/serial.log` exists.
5. Exception selftests via the detected target.
6. Unit tests via `make test`.
7. Real-QEMU integration tests via `make test-integration`.
8. Git hygiene: fails if generated/cache paths (`build/`, `.venv/`,
   `__pycache__`, `.pytest_cache`, `htmlcov`, `.coverage`, `*.pyc`/`*.pyo`,
   `*.log`, or the built `third_party/limine/limine`) are tracked by git. It
   does not fail on legitimate untracked source files.
9. Checks that no QEMU process using `onyx.iso` is still running. It does
   **not** kill processes automatically (to avoid touching unrelated QEMU
   instances); it reports them and fails.

A missing dependency, failed test, skipped required target or leaked BAREMETAL: ONYX
QEMU process means verification fails. The script prints a concise PASS summary
only after every step succeeds.

## Limitations and model boundaries

Kernel / system scope (deliberate, see `DEVELOPMENT.md`):

- No paging setup, virtual memory management or allocator; no ring 3, syscalls,
  scheduling, timers, interrupt-driven I/O, SMP, networking, disks/filesystems,
  libc or graphics mode.
- Interrupts stay disabled; the legacy PIC is left masked and not remapped.
  Exception handlers print diagnostics and halt; there is no exception resume.
- Single vCPU under QEMU; TCG is the default and tested configuration.
- KASLR is disabled in `limine.conf`; debugger symbols assume linked ELF
  addresses match runtime addresses (tests verify live bytes against the ELF).

Debugger boundaries:

- No writes to CPU registers or arbitrary memory. Software-breakpoint writes are
  performed by QEMU's GDB stub (`Z0`/`z0`), not the debugger.
- No watchpoints, no DWARF variable inspection, no decompilation.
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
  plus its `xi:include` files; the debugger does not use per-register `p`/`P`
  packets.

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

  `run-serial` exiting via `timeout` (status 124) is expected — the kernel is
  designed to loop forever after booting.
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
- **KVM:** not needed and not the default. Stick to TCG for deterministic GDB
  stub behavior and breakpoint stepping.
- **`make verify` fails at "no rule to make target":** the lead has not wired
  that target yet, or the selftest target has a different name; align it in the
  Makefile and `scripts/verify.sh` accepts `selftest` or `run-selftest`.

## Development notes

- Read `DEVELOPMENT.md` for milestones, detailed design decisions, test plan
  and the live status/verification log. Do not duplicate its status table here.
- Vendored Limine v12.12.0 files, checksums and upstream license are documented
  in `third_party/limine/PROVENANCE.md` and `third_party/limine/LICENSE`.
- No project-level license file is included in this repository; nothing here
  grants a license beyond the upstream Limine files' own BSD-2-Clause license.
- Kernel sources are freestanding C + GNU assembly (`gcc`, `as`, `ld`); the
  host debugger is Python in `.venv`; both build dependencies and Python
  dependencies are kept separate.
- Shell examples in this README are Fish-compatible; helper scripts in
  `scripts/` are POSIX `sh`.
