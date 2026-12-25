# BAREMETAL: ONYX — Development Plan and Status

**Plan revision:** 2 (2026-12-24)
**Status:** M0–M8 complete. Post-M8 production-readiness audit complete (see status log).

BAREMETAL: ONYX is a small freestanding x86-64 kernel that boots under QEMU via Limine, plus a
separate Linux host debugger with a radare2-visual-style terminal interface. The debugger
talks to QEMU's GDB stub directly and shows only data actually read from the target.

This revision replaces the first planner draft. The main corrections are listed in
"Changes from the first plan" below.

---

## 1. Scope and constraints

### Definition of done for the first usable release

From a clean checkout, the user can:

1. Build the kernel ISO and boot it in QEMU.
2. Launch the host debugger and connect to the running kernel.
3. See real x86-64 disassembly around the real RIP.
4. Inspect real CPU registers and real memory.
5. Set/remove a breakpoint, continue, and stop at it.
6. Single-step and see RIP and the disassembly move.
7. Detach, reconnect, and see a useful control-flow graph for the test workload.

### In scope

- Limine higher-half x86-64 kernel in C and GNU assembly.
- Polled COM1 serial output.
- Kernel-owned GDT, TSS and IDT; exception diagnostics; `#DF` on a dedicated IST stack.
- Limine boot information: bootloader version, memory map summary, HHDM offset.
- A small, permanently looping test workload with recognizable function symbols.
- Direct GDB Remote Serial Protocol client in Python (no GDB subprocess).
- Capstone x86-64 disassembly and a limited intraprocedural CFG.
- Textual TUI with disassembly, CFG, registers, symbols and memory panels.

### Explicitly out of scope

Paging setup, ring 3, syscalls, scheduling, timers, interrupt-driven I/O, SMP,
networking, disks/filesystems, libc, graphics mode. The debugger will not write CPU
registers or arbitrary memory (QEMU handles software-breakpoint writes internally),
nor implement watchpoints, DWARF variables, full stack unwinding, jump-table recovery,
or decompilation.

### Engineering rules

Work in milestone order; compile and test after every milestone; never fabricate
registers, memory, instructions or test results; keep kernel build dependencies separate
from host/Python dependencies; commit at meaningful milestones; never silently drop a
requirement. Shell examples in documentation must work in Fish; scripts are POSIX `sh`.

---

## 2. Changes from the first plan

1. **Register access uses the `g` packet, not per-register `p`/`P`.** The initial live
   probe showed that a per-register packet (`p0f`) returned the RIP value, while the
   register order in QEMU's target XML puts RIP at a different position. QEMU's `g`
   packet follows the order of the registers advertised by target XML. The debugger
   will fetch the XML (including its `xi:include` file), compute each register's offset,
   and decode the `g` blob using that layout. No register writes are needed. Live tests
   must confirm the decoded RIP by matching disassembly and memory bytes at that address.
2. **Less unnecessary kernel machinery.** Interrupts stay disabled throughout the
   kernel's life, so the legacy PIC is left masked and is not remapped. Exception
   handlers print a register/return-frame dump and halt; there is no exception-resume
   path. The TSS still exists because `#DF` uses IST1.
3. **Correct Limine v12 details.** Memory-map entries are reached through an array of
   pointers (`response->entries[i]`, each with `base`, `length`, `type`). Limine request
   markers and requests live in dedicated linker sections between the start/end markers.
   Entry zeroes `.bss`, then switches from Limine's boot stack to the kernel stack, then
   calls C. Limine's provided stack is never zeroed or used after the switch.
4. **QEMU workflow made explicit.** `run-debug` boots normally (no `-S`) with a GDB stub:
   QEMU stops the vCPU when the debugger attaches, so the workload is already running
   and real kernel addresses are visible immediately. TCG single-threaded is the
   default for deterministic debugging; KVM is optional. `-no-reboot` prevents
   triple-fault loops. `run-serial` is timeout-bounded and verifies its own log marker
   so it cannot hang forever.
5. **Breakpoint stepping and detach are specified as testable rules.** Breakpoint
   bookkeeping caches original bytes, skips a breakpoint at the current RIP before any
   continue/step, and re-inserts it afterwards. Detach removes every breakpoint.
   Abrupt-disconnect cleanup by QEMU is verified, not assumed. If QEMU's `D` does not
   leave the guest running, the detach implementation is adjusted and documented after
   testing it.
6. **Honest disassembly/CFG boundaries.** Disassembly is anchored at a function-symbol
   start, a symbol/breakpoint boundary, or RIP when no such anchor exists. A RIP that
   is not on a decoded instruction boundary is reported as misaligned, never hidden by
   decoding backwards. The CFG is a linear-sweep, single-function CFG: calls fall
   through to the next instruction and are annotated; indirect jumps and out-of-function
   targets are shown as unknown/external; no jump tables or interprocedural edges are
   invented. Invalid or truncated decoding makes the CFG incomplete/unavailable.
7. **One layout, not two.** The existing empty directories are the layout:
   `debugger/baremetal_onyx/` for the Python package and
   `debugger/tests/{unit,integration}/` for tests. There is no duplicate root `tests/`
   or second package name.
8. **UI specifics that matter in a terminal.** Five panels (the four requested plus a
   memory panel). Wide terminals show all five; narrow terminals show one active panel
   at a time with numbered panel shortcuts. A disassembly cursor is distinct from the
   real-RIP highlight. Running state is visibly stale; disconnected state clears target
   data and never shows old values as live. Memory read failures are distinct from zero
   bytes. No animations.
9. **Exception self-test is isolated.** Normal and self-test kernels are separate build
   outputs from the same sources; the self-test is compiled in only for that image.
   Tests cover a fault with no error code (`#UD`) and one with an error code (`#GP`).
10. **Testing and supply-chain cleanup.** Unit tests may use fakes only at I/O
    boundaries; every target fact in integration tests comes from a real QEMU instance.
    The Limine host tool is built, not committed, and unused architecture files are
    removed only after confirming the x86-64 build still works. A provenance file
    records the Limine version and checksums.

**Git identity:** repository-local Git identity is configured as
`BAREMETAL: ONYX Agent <onyx@localhost>`. This keeps project commits clearly
identified without changing the user's global Git configuration.

---

## 3. Layout

```text
Makefile                  # POSIX sh recipes; venv, iso, run-serial, run-debug,
                          # debugger, selftest, test, test-integration, verify, clean
README.md                 # exact build/run instructions, keys, limitations
DEVELOPMENT.md            # this plan, living status, decisions, verification log
requirements.txt          # runtime: textual, capstone, pyelftools (pinned)
requirements-dev.txt      # -r requirements.txt + pytest (pinned)
.gitignore
scripts/                  # POSIX sh helpers: ISO build, serial checks, verify, debug session
third_party/limine/       # pinned Limine v12.12.0 files needed for x86-64 build/boot,
                          # LICENSE, PROVENANCE.md; host tool ignored under this dir
kernel/
  linker.ld               # higher-half ELF layout, request markers, BSS symbols
  limine.conf             # timeout 0, one BAREMETAL: ONYX entry, KASLR disabled
  include/limine.h        # copied from Limine v12.12.0
  include/onyx.h   # shared kernel types/macros
  include/cpu.h, serial.h, bootinfo.h, gdt.h, idt.h, workload.h
  src/entry.S             # _start/kernel_entry: bss zero, own stack, call kmain
  src/cpu.S               # GDT load, TSS load, exception stubs/common stub
  src/gdt.c, idt.c        # descriptors, TSS, vector table
  src/serial.c            # COM1 115200 8N1 polled I/O and hex/decimal helpers
  src/bootinfo.c          # Limine request validation, memmap/HHDM summary
  src/mem.c               # freestanding memcpy/memset/memmove/memcmp
  src/workload.c          # test_function, workload_loop, volatile counters
  src/kmain.c             # boot sequence and permanent workload loop
debugger/
  baremetal_onyx/
    __main__.py           # CLI args and app startup
    rsp.py                # pure RSP codec: checksum, escaping, packet/stop parsing
    remote.py             # async socket transport and raw RSP session
    registers.py          # target XML fetch/parse and g-packet decoding
    target.py             # high-level target ops, breakpoint bookkeeping, memory reads
    symbols.py            # ELF function symbols via pyelftools
    disasm.py             # Capstone decode, anchoring, symbol/original-byte overlay
    cfg.py                # basic blocks, edges, T/F/goto/unknown labels
    controller.py         # async state machine, snapshots, serialized target actions
    ui/
      app.py              # Textual App, bindings, resize/narrow handling
      panels.py           # panel widgets
      format.py           # pure Rich-text formatting (testable without a terminal)
      theme.tcss          # black compact theme and colors
  tests/
    unit/                 # pytest, no QEMU
    integration/          # pytest with real QEMU; qemu_harness.py
    fixtures/             # static XML/ELF/source fixtures where useful
```

---

## 4. Milestones

### M0 — Environment and plan (complete)

- Verified tools: GCC 16.2.1, GNU as/ld, make 4.4.1, QEMU 11.1.4, xorriso 1.5.8,
  GDB 18.1, git 2.56.1, Python 3.14.10. NASM and mkisofs are absent and not needed.
- Limine v12.12.0 release extracted to `third_party/limine/`; host tool builds;
  `kernel/include/limine.h` copied from the matching protocol headers.
- `.venv` created with Textual 8.2.8, Capstone 5.0.9, pyelftools 0.33, pytest 9.2.0.
- Live QEMU GDB-stub probe verified direct RSP: target XML, `g`, memory read, software
  breakpoints, single-step, Ctrl-C pause and detach are available.
- This revised plan written.
- **Remaining:** none; M0 environment and planning are complete.

### M1 — Build skeleton and bootable Limine ISO

**Deliverables**

- `.gitignore` (`build/`, `.venv/`, caches, logs, built Limine tool), pinned
  requirements files, Limine provenance/checksums.
- Remove unused non-x86-64 Limine release files after verifying the required set for
  `limine bios-install` and hybrid BIOS/UEFI ISO creation, then verify a clean rebuild.
- `kernel/linker.ld`, minimal `limine.conf`, minimal `entry.S` (halt loop), Makefile.
- `scripts/make_iso.sh`: stage ISO root with `limine.conf`, `limine-bios.sys`,
  `limine-bios-cd.bin`, `limine-uefi-cd.bin`, `EFI/BOOT/BOOTX64.EFI`, `kernel.elf`;
  run xorriso with the hybrid BIOS/UEFI options; run `limine bios-install`.
- `make iso` builds the host Limine tool (if needed), assembles/links the kernel ELF,
  and produces `build/onyx.iso`.

**Acceptance**

- `make iso` succeeds from a clean `build/`.
- `xorriso -indev build/onyx.iso -find / -type f -print` shows the required files.
- QEMU runs the ISO for a bounded time without missing-boot-image or firmware errors.
- Commit.

### M2 — First serial boot

**Deliverables**

- `entry.S`: clear flags, zero `.bss` using `__bss_start`/`__bss_end`, load kernel
  `rsp` from the BSS stack, call `kmain`; `.type`/`.size` annotations so symbols are
  exported.
- Limine base-revision 6 marker and required request structs; base-revision check.
- COM1 initialization and polled `serial_putc`/`serial_write`; banner with boot
  protocol and Limine version/base revision; then halt.
- `make run-serial`: run QEMU with a bounded timeout and serial file, print the log,
  fail unless the expected banner and success marker are present, and terminate QEMU.

**Acceptance**

- `make run-serial` exits 0 and leaves `build/logs/serial.log` containing the BAREMETAL: ONYX
  banner and success marker. No reset/reboot loop.
- `nm -n build/kernel.elf` shows high-half entry and serial symbols.
- Commit.

### M3 — Kernel architecture and workload

**Deliverables**

- Own GDT (null, kernel code 0x08, kernel data 0x10, 16-byte TSS descriptor 0x18),
  TSS with IST1 stack and IOPB offset, `lgdt`/segment reload/lretq reload of CS, `ltr`.
- IDT with 256 entries, present gates for vectors 0–31, `#DF` using IST1; assembly stubs
  push vector plus dummy error code where the CPU supplies none; common stub saves
  general registers, passes a `trap_frame` pointer to C, and the C dispatcher prints
  vector, error code, RIP, CS, RFLAGS, RSP, CR2 (for page faults) and GPRs, then halts.
- Interrupts remain disabled; PIC remains masked.
- Freestanding `memcpy`, `memset`, `memmove`, `memcmp`; no external runtime calls
  (`nm -u` empty).
- Boot info: verify Limine responses (bootloader info, memmap, HHDM, executable
  address), print a concise memory-map summary (usable total and region count, reserved
  regions, HHDM offset). No allocator is needed.
- Workload: `test_function` with multiple conditional branches and returns;
  `workload_loop` calling it forever with volatile counter/sink; entry prints a
  "workload started" line before entering the loop. Functions are `noinline` and
  exported; disassembly is checked to confirm real branches remain after optimization.
- Exception self-test: separate kernel/ISO outputs built with `ONYX_SELFTEST_UD`
  (`ud2`, no hardware error code) and `ONYX_SELFTEST_GP` (load an invalid data
  segment selector, hardware error code); `make run-selftest` builds/runs both with
  serial markers checked and a timeout. Normal images contain no deliberate traps.

**Acceptance**

- Normal boot log reports GDT/IDT loaded, HHDM, memory totals, workload start; contains
  no exception output.
- `make run-selftest` exits 0 only after both fault variants print the expected vector
  and return frame and halt; no reboot loop.
- `nm -u build/kernel.elf` has no undefined symbols; `readelf -s` shows
  `kernel_entry`, `kmain`, `serial_write`, `test_function`, `workload_loop` (and other
  functions) with sensible addresses/sizes.
- Object disassembly shows no unexpected SSE/libgcc helper calls.
- Commit.

### M4 — RSP backend and real target operations

**Deliverables**

- `rsp.py`: checksum, packet encode/decode with RSP escaping, stop-reply parsing,
  hex helpers, clear malformed-packet errors.
- `remote.py`: async socket transport with reader/writer tasks, ACK handling,
  fragmented reads, timeout, disconnect propagation, raw Ctrl-C interrupt; no blind
  retries.
- `registers.py`: fetch `target.xml`, recurse into `xi:include` files with a bounded
  total size, parse register names/bitsizes in XML order, decode the `g` hex blob into
  a `RegisterSet`; handle missing/invalid XML explicitly.
- `target.py`:
  - Connect sequence: TCP connect → `?` → `qSupported` (parse `PacketSize`, feature
    support) → target XML → `g`. Initial state is STOPPED after connect (QEMU stops the
    vCPU when the debugger attaches, verified live).
  - Memory reads in bounded chunks derived from `PacketSize`; any error from a chunk
    is surfaced (no zero-fill).
  - Software breakpoints via `Z0`/`z0`, caching original bytes at insertion. No direct
    register/memory writes.
  - `continue()` and `step()` return a structured stop reason: breakpoint (with RIP
    match / `swbreak`), paused (SIGINT from 0x03), signal, or exited. `continue()` has
    no short command timeout because it waits for a stop; `pause()` sends 0x03 and
    resolves the same wait.
  - At a stop whose RIP is an active breakpoint: `z0` → `s` → wait → `Z0`; then for
    `continue()`, keep going unless the step stopped for a signal/another breakpoint;
    for `step()`, return the post-step stop. Original-byte cache ensures disassembly
    never shows the 0xCC stub.
  - `detach()`: remove all active breakpoints, then `D`; close socket. If live testing
    shows `D` leaves the guest stopped, make detach explicitly leave the target running
    and document the observed behavior. Cleanup must also be safe after a dropped
    connection; QEMU's behavior on abrupt disconnect is verified by test.
- `controller.py` state machine: DISCONNECTED → CONNECTING → STOPPED ↔ RUNNING, with
  ERROR handling; serializes target operations; only pause/interrupt is allowed while
  RUNNING. No widget code calls the target directly.

**Acceptance (real QEMU integration tests, no mocks)**

- Attach to an already-booted QEMU target and stop at a real kernel RIP; decoded
  registers include RIP/RSP/RFLAGS; memory at RIP equals the ELF bytes and Capstone
  decodes valid code there.
- Read memory at a symbol from live target and compare byte-for-byte with the ELF.
- Set a breakpoint at `test_function`, continue, hit it (RIP matches, original bytes
  cached), step, verify RIP becomes the next instruction address; continue hits the
  breakpoint again; remove it and confirm no hit.
- Pause a running target with 0x03 and receive a SIGINT stop.
- Detach from stopped/running states, reconnect, observe real target progress and no
  stale breakpoints. Also drop a socket abruptly and verify reconnect works.
- Commit.

### M5 — Live disassembly

**Deliverables**

- `symbols.py`: parse ELF `.symtab` function symbols (name, address, size), skip
  undefined symbols, provide sorted lookup and containing-symbol/nearest-symbol queries.
  Verify linked addresses match runtime (KASLR disabled; live bytes checked against the
  ELF in tests).
- `disasm.py`: Capstone x86-64 decoder (`detail=True`), instruction model with address,
  bytes, mnemonic, operands, branch classification (`cond`, `jmp`, `call`, `ret`,
  trap/`hlt`, normal) and direct-target extraction.
- Anchoring rules:
  - Function symbols with size > 0 define `[start, start+size)`.
  - Decode forward from the containing symbol start over live bytes (chunked reads,
    original bytes overlaid for active breakpoints).
  - The current instruction is the decoded instruction whose address equals the RIP
    (or cursor) exactly. If the address is inside another instruction, render a
    clearly labeled unaligned decode starting at that address and do not present prior
    bytes as instructions.
  - Without a containing symbol, start at the requested address; cannot show verified
    earlier instructions.
- Readable/decodable-byte errors are explicit; never pad missing bytes.
- A disassembly view includes instructions around the current address, symbol labels
  (including calls/jumps resolving to known symbols), breakpoint markers, and separate
  current-RIP and cursor selection metadata.

**Acceptance**

- Unit tests with known machine-code fixtures cover decode/format, branch
  classification, symbol anchoring, mid-instruction addresses, missing symbols,
  invalid/truncated bytes, and breakpoint original-byte overlay.
- Live test: disassemble at real RIP inside a symbol; bytes match target memory and ELF;
  at a hit breakpoint the view still shows the real instruction, not `int3`/`0xCC`.
- Commit.

### M6 — Textual visual debugger

**Deliverables**

- Theme: black background, compact monospace layout, distinct styles for address,
  mnemonic, registers, values/operands, symbol labels, current RIP, cursor selection,
  breakpoints, true/false edges, errors, and stale/disconnected state. No animation or
  decorative clutter.
- Five panels: DISASSEMBLY, CONTROL FLOW, REGISTERS, SYMBOLS, MEMORY; header shows
  title/protocol/state/stop reason; footer shows context-appropriate keys.
- Responsive behavior: wide layout shows disassembly (dominant width), CFG and
  registers/symbols/memory alongside; narrow layout hides inactive panels and uses
  number keys/Tab to switch. Test at wide, medium, and narrow terminal sizes.
- Disassembly: cursor distinct from real-RIP highlight; up/down move cursor; breakpoint
  toggle acts at cursor; `Home` returns cursor to RIP; selecting a symbol moves the
  disassembly view there (real target bytes only).
- Symbols panel: real ELF functions, address + name, navigation and Enter to view;
  no invented symbols.
- Registers panel: real GPRs and key control/flag registers decoded from the `g` blob;
  names and values colored separately.
- Memory panel: read-only hex + ASCII; address/symbol input; default/follow-RSP raw
  stack view. Label stack as raw memory at real RSP, and only annotate qwords that
  exactly equal known symbol addresses as "symbol match" (not a claimed backtrace).
  Read failure shows an explicit unreadable message, distinct from zero-filled data.
- Breakpoints: inline markers and a toggle action; the controller owns target updates.
  After each stop, refresh registers/disassembly/CFG/memory from the target.
- State presentation:
  - CONNECTING/DISCONNECTED: no target snapshot; panel placeholders say no data;
    old values are cleared, not left looking live.
  - RUNNING: register/memory/disasm content marked stale/dimmed; only pause (and quit)
    target actions are active.
  - STOPPED: real snapshot with stop reason and RIP highlight.
  - Errors: status text explains the failure; no fabricated fallback content.
- Keys (global function keys take priority; letter aliases work when focus is not in a
  text input): F5/`c` continue, F6/`p` pause, F10/`s` step, F2/`b` toggle breakpoint at
  cursor, F4/`r` reconnect; `1`–`5`/Tab focus or select panels; `q` quit; memory input
  on `m`, Escape returns focus; symbols list Enter jumps to symbol. Footer reflects
  available actions for the current state.
- CLI: `python -m baremetal_onyx --kernel build/kernel.elf --host 127.0.0.1 --port
  <port>`; attempts auto-connect and F4/`r` reconnects. Optional `make debug` wrapper
  starts QEMU and the TUI together and cleans up QEMU on exit; `make run-debug` +
  `make debugger` remain available for two terminals.

**Acceptance**

- Textual Pilot unit tests (fake controller at the boundary only) cover wide/narrow
  layout, panel switching, key dispatch for every action, stale and disconnected
  presentation, zero-vs-unreadable memory, breakpoint markers and cursor vs RIP.
- Live Pilot test with real QEMU: connect, see real disassembly/registers, set a
  breakpoint, continue to it, step, and observe RIP/disassembly updates.
- Commit.

### M7 — Honest control-flow graph

**Deliverables**

- `cfg.py`: build blocks from a decoded function range.
  - Leaders: function entry; direct branch targets (for jump and conditional jump)
    that are decoded instruction boundaries; the instruction after a conditional jump
    or terminator; and the target of a direct jump. Calls do not split a block;
    execution falls through and the call target is shown as an annotation/external
    reference.
  - Block-ending instructions: conditional jump, direct/indirect `jmp`, `ret`,
    `int3`/`ud2`/`hlt` and similar traps. A block may also end at the function end.
  - Successor labels: conditional taken = `T`, conditional fallthrough = `F`; direct
    `jmp` = `goto`; call fallthrough remains in-block. Direct targets outside the
    function are `external`; indirect jumps are `unknown`; a direct target that is not
    an instruction boundary is flagged `invalid target`. No guessed targets.
  - If Capstone cannot decode the full symbol range or the containing symbol has no
    size, mark the CFG incomplete/unavailable and show the reason rather than a
    partial graph that looks complete.
  - Loops and back edges are normal edges.
- CFG view anchored to the function containing the real RIP; current basic block is
  highlighted. Rendering lists blocks in address order with box-style headers and
  labeled outgoing edges (T/F/goto/unknown/external) so cycles, unknown edges and
  narrow terminals remain readable. Show function name/address and a compact "model:
  intraprocedural linear sweep" note in a help/limitations line.

**Acceptance**

- Unit tests cover if/else diamonds, loops, multiple returns, call fallthrough,
  indirect jump unknown edge, external target, mid-instruction target, invalid bytes,
  and missing symbol size; verify T/F labels and no speculative edges.
- Live test: CFG for `test_function` and `workload_loop` from real target bytes has the
  expected conditional and loop edges; current block follows RIP across stepping.
- Commit.

### M8 — Verification, documentation, release polish

**Deliverables**

- `scripts/verify.sh` / `make verify`: clean build output, build ISO, run unit tests,
  run real-QEMU integration tests, run normal serial boot check, run both exception
  self-tests, and guarantee QEMU processes are cleaned up. Any missing dependency or
  skipped live test fails verification.
- `README.md`: overview, architecture, tool prerequisites, exact Fish-compatible
  commands, workflows (`run-serial`, `run-debug` + `debugger`, `make debug`), key
  bindings, screenshots/text layout description if useful, testing, troubleshooting,
  and limitations.
- `DEVELOPMENT.md`: update status, decisions, test evidence and remaining work.
- Final review (code-review/security-review where applicable), `.gitignore` check that
  no generated files are tracked, final commit.

**Acceptance**

- `make verify` passes from a clean build state on this machine, including live QEMU
  tests and both self-tests.
- A manual smoke test follows the README from a fresh shell and completes the full
  definition-of-done flow.
- `git status` is clean and no build artifacts/venv files are tracked.
- Commit.

---

## 5. Test strategy

### Unit tests (`make test`, `debugger/tests/unit`, no QEMU)

- RSP codec: checksums, escaping round-trip, malformed packets, stop-reply parsing.
- Async transport/session state machine against a local test RSP server at the socket
  boundary: ACK, fragmented packets, async stop reply, Ctrl-C, EOF/disconnect, timeout.
- Register XML parsing and `g` blob decoding using a real QEMU XML fixture; missing
  include/invalid data errors.
- Breakpoint bookkeeping and skip protocol against a test transport (assert exact
  z0/s/Z0/c ordering), memory chunking/error propagation.
- ELF symbol extraction (small test ELF built in the test or fixture).
- Disassembly anchoring/classification and breakpoint overlay.
- CFG blocks/edges/labels for every control-flow case listed in M7.
- Formatting/rendering helpers and Textual Pilot layout/key/state tests with a test
  controller. These fakes are test-only; production entry points never select a demo or
  fake backend.

Coverage target: 80% for pure Python modules (protocol, registers, symbols, disasm,
cfg, format, controller state logic). UI glue and QEMU-dependent adapters are exercised
by Pilot and live integration tests rather than chased for line coverage.

### Integration tests (`make test-integration`, real QEMU only)

`qemu_harness.py` starts a fresh QEMU instance for each test (or test module where
isolation permits), chooses a free loopback port, boots `build/onyx.iso` with TCG,
serial to a log file, and waits for the workload-started marker with a deadline. It
captures QEMU output, always kills the process group, and never reports a skip as a
pass. If QEMU, the ISO, or a required tool is missing, tests fail with an explicit
message.

Coverage: attach/registers/memory-vs-ELF, live breakpoint hit, step and continue
re-hit, disassembly at RIP and at breakpoint, pause, detach/reconnect, abrupt
disconnect/reconnect, CFG for live workload, and a live Textual Pilot workflow.
Test facts come only from the real target. The boot/selftest checks use real QEMU and
the real serial log.

### Verification gates

- `make test` → unit tests only.
- `make test-integration` (depends on ISO) → live QEMU tests.
- `make verify` → clean build + serial boot + selftests + unit + integration.

---

## 6. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Limine request/linker misplacement causes boot failure | Request markers in dedicated KEEP sections; verify base revision at runtime; M1/M2 boot before adding complexity. |
| Compiler emits runtime/SSE/FP helpers | Freestanding flags, own mem* routines, `nm -u` empty check, objdump inspection. |
| Exception stub frame/stack misalignment | Dedicated common stub, IST1 for `#DF`, fatal-only handler, isolated `#UD` and `#GP` self-test images; QEMU `-no-reboot`. |
| QEMU RSP quirks (register numbering, stop semantics, detach) | Use `g` + XML layout; verify with real QEMU tests; no reliance on per-register packets; test `D` and abrupt-disconnect behavior before documenting it. |
| Breakpoint `0xCC` shown as code or left behind | Original-byte cache; deterministic skip/reinsert; cleanup on detach; reconnect tests; disassembly overlay unit tests. |
| Debugger UI blocks or races with target I/O | Single asyncio event loop, serialized controller operations, running state permits only pause/quit target action, no target calls from widgets. |
| CFG overclaims / misdecodes data | Single-function linear sweep only; explicit incomplete/unavailable/unknown/external/invalid labels; documented limitation; no jump tables. |
| Live tests flaky or QEMU processes leak | Free-port selection, deadlines, serial markers, process-group termination, fresh target per test/module, TCG single-thread default. |
| Supply chain / tracked artifacts | Pinned versions, provenance checksums, generated tools/build/venv ignored, final status check. |

---

## 7. Status log

| Milestone | Status | Evidence |
|---|---|---|
| M0 Environment/plan | Complete | Tool versions verified; Limine staged and host tool built; venv imports checked; live RSP probe passed; this plan. |
| M1 Build/ISO | Complete | `make iso` built x86-64 ELF + hybrid ISO (xorriso + `limine bios-install`); XORRISO listing and ELF segments checked; QEMU monitor showed `RIP=ffffffff80000002 HLT=1` inside `kernel_entry`. |
| M2 Serial boot | Complete | `make clean && make iso && make run-serial` passes; `build/logs/serial.log` contains `BAREMETAL: ONYX version 1.0.0 serial boot`, `Limine base revision supported: 6`, `Limine bootloader: Limine 12.12.0`, `BAREMETAL: ONYX serial boot OK`, and `workload started`. |
| M3 Kernel architecture | Complete | `make selftest` PASS for `#UD` vector 6 (no error code) and `#GP` vector 13 (`error=0x1234`); both logs end `exception handler halted`. `nm -u build/kernel.elf` is empty; normal image has no `ud2`, SSE, or libgcc helpers; `test_function` and `workload_loop` symbols present. |
| M4 RSP/target | Complete | 32 controller unit tests + transport/register/target unit tests pass; real-QEMU integration verifies XML `xi:include` decoding, `g` blob layout, live memory matching ELF bytes, breakpoint set/hit/remove, single-step, pause (raw `0x03`), detach/reconnect, and abrupt socket drop recovery. |
| M5 Disassembly | Complete | Real-QEMU tests decode live `test_function` and `workload_loop` bytes with Capstone at RIP; ELF-backed byte checks; unaligned/mid-instruction and invalid-byte unit coverage. |
| M6 Textual UI | Complete | 7 Textual Pilot unit tests cover panels, stale/running/disconnected states, cursor navigation, symbol Enter jump, memory input submit/Escape and key gating; live QEMU Pilot flow sets a breakpoint, continues, steps and verifies rendered dialog/header/registers/disassembly. |
| M7 CFG | Complete | Unit tests cover diamonds, loops, multiple returns, call fallthrough, indirect jumps, external targets, mid-instruction targets, invalid bytes, missing sizes; live QEMU test verifies `test_function` T/F edges and `workload_loop` goto/call edges, with the highlighted block following RIP across steps. |
| M8 Verification/docs | Complete | `sh scripts/verify.sh` PASS: clean build, ISO, serial boot, both selftests, 171 unit tests, 9 real-QEMU integration tests, tracked-file hygiene, no lingering BAREMETAL: ONYX QEMU. README updated to implemented commands and `--no-connect`. |
| Post-M8 production audit | Complete | Fixed multi-function breakpoint overlays, CFG block splitting, RSP session reuse/deadline/size bounds, target-derived Rich markup, deep XML nesting, shell paths and GDB binding, Limine pre-build integrity ordering, and continue/step state race. Added regression coverage; 171 unit tests and 9 real-QEMU integrations pass. Missing-aware stdlib `trace` run: `.venv/bin/python -m trace --count --summary --missing --coverdir=/tmp/opencode/onyx-trace-final --ignore-dir="$PWD/.venv:/usr/local/lib/python3.14:/usr/lib/python3.14" --module pytest debugger/tests/unit`; weighted project coverage was calculated from the 12 `baremetal_onyx` files (`cfg`, `controller`, `disasm`, `registers`, `remote`, `rsp`, `symbols`, `target`, `ui.app`, `ui.format`, `ui.panels`, `view`), counting numeric prefixes as covered and `>>>>>>` as missed executable statements: 2689/2989 = 89.963% (90.0%), each module ≥83.22% (lowest: `disasm`). Test and third-party files are excluded from this package-only aggregate. `make verify` PASS. |
