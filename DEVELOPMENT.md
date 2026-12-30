# BAREMETAL: ONYX — Development Plan and Status

**Plan revision:** 3 (2026-12-27)
**Status:** M0–M8 and expansion Phases 0–8 complete (see status log).

BAREMETAL: ONYX is a small freestanding x86-64 kernel that boots under QEMU via Limine, together
with a ring-3 init process and a separate Linux host debugger with a radare2-visual-style
terminal interface. The debugger talks to QEMU's GDB stub directly and shows only data actually
read from the target.

Revision 2 replaced the first planner draft with the M0–M8 baseline. Revision 3 preserves that
baseline and records the completed expansion phases that follow it. The main corrections and
extensions are listed in "Changes from the first plan" below.

---

## 1. Scope and constraints

### Definition of done for the first usable release (M0–M8)

From a clean checkout, the user can:

1. Build the kernel ISO and boot it in QEMU.
2. Launch the host debugger and connect to the running kernel.
3. See real x86-64 disassembly around the real RIP.
4. Inspect real CPU registers and real memory.
5. Set/remove a breakpoint, continue, and stop at it.
6. Single-step and see RIP and the disassembly move.
7. Detach, reconnect, and see a useful control-flow graph for the test workload.

### Extension definition of done (Phases 0–8)

1. Boot paging and allocate physical pages; boot log confirms paging is enabled.
2. Remap the PIC, run a 100 Hz PIT timer and pass a timer IRQ self-check.
3. Load and run a ring-3 init ELF from Limine modules, with int `0x80` syscalls, a
   read-only VFS and a minimal userspace libc; boot log reports init status 42.
4. From the debugger, write memory/registers, set hardware watchpoints and inspect
   DWARF variables at the live RIP without fabricating target data.
5. Provide optional KVM and UEFI boot checks, a validated raw hybrid USB image target,
   hardened `make verify`, and CI running `make verify` under TCG.
6. Documentation, tests and final verification all reflect the implemented state.

### In scope

- Limine higher-half x86-64 kernel in C and GNU assembly, with the original
  single-RWE-segment linker and request constraints.
- Polled COM1 serial output; kernel-owned GDT, TSS and IDT; exception diagnostics;
  `#DF` on a dedicated IST1 stack; Limine boot information.
- 4-level paging, kernel page tables, 2 MiB huge-page HHDM mapping and a physical
  page allocator; remapped 8259 PIC, PIT timer at 100 Hz and a syscall gate.
- Single ring-3 init ELF loaded from Limine modules, user page mappings and stack,
  int `0x80` syscalls, read-only module-backed VFS and minimal userspace libc.
- A small, permanently looping kernel test workload with recognizable function symbols.
- Direct GDB Remote Serial Protocol client in Python (no GDB subprocess), including
  target XML/register decode, memory/register writes, software breakpoints and
  hardware watchpoints.
- Capstone x86-64 disassembly, limited intraprocedural CFG and DWARF variable inspection.
- Textual TUI with disassembly, CFG, registers, symbols, memory, variables and
  watchpoints panels.
- Optional KVM acceleration, UEFI firmware boot, raw USB image generation, CI and
  comprehensive verification.

### Explicitly out of scope

SMP, preemptive scheduling, multitasking beyond the single init process, interrupt-driven
I/O, networking, graphics mode, physical-hardware validation, jump-table recovery and
decompilation. Writable ramfs, per-process address spaces/fd tables, DWARF source
mapping and stack unwinding are implemented. The debugger does not fabricate data for
unsupported DWARF expressions or unreadable target state.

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
   and decode the `g` blob using that layout. For the M0–M8 baseline no register
   writes were needed; Phase 5 later added `P`/`G` writes with `g` readback (item 14).
   Live tests must confirm the decoded RIP by matching disassembly and memory bytes at
   that address.
2. **Baseline kernel machinery.** For M0–M8 interrupts stayed disabled and the PIC was
   left masked and not remapped; exception handlers printed a register/return-frame
   dump and halted, with no exception-resume path. Phase 1 later remaps the PIC and
   enables the PIT timer (items 11–13), while exception handling remains fatal-only.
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
8. **UI specifics that matter in a terminal.** The baseline had five panels (the four
   requested plus memory); Phase 5 extends this to seven by adding variables and
   watchpoints panels. Wide terminals show all panels; narrow terminals show one active
   panel at a time with numbered panel shortcuts. A disassembly cursor is distinct from
   the real-RIP highlight. Running state is visibly stale; disconnected state clears
   target data and never shows old values as live. Memory read failures are distinct
   from zero bytes. No animations.
9. **Exception self-test is isolated.** Normal and self-test kernels are separate build
   outputs from the same sources; the self-test is compiled in only for that image.
   Tests cover a fault with no error code (`#UD`) and one with an error code (`#GP`).
10. **Testing and supply-chain cleanup.** Unit tests may use fakes only at I/O
    boundaries; every target fact in integration tests comes from a real QEMU instance.
    The Limine host tool is built, not committed, and unused architecture files are
    removed only after confirming the x86-64 build still works. A provenance file
    records the Limine version and checksums.
11. **Phase 0 — paging and physical allocation.** `paging_init()` builds a 4-level
    page table from the Limine memory map and HHDM, maps the higher-half kernel image
    with 4 KiB pages across one PT per 2 MiB window (so images larger than 2 MiB
    span multiple PTs within the 1 GiB PD window), maps the HHDM with 2 MiB huge
    pages (up to the 1 GiB single-PD limit), allocates a 4-page kernel stack after
    the image, then switches CR3/stack in assembly.
    `page_alloc()`/`page_free()` use a bump allocator over usable Limine memory with a
    free list for recycling; page tables are modified through the HHDM window. The
    Per-process address spaces and fd tables are now implemented.
12. **Phase 1 — PIC, PIT and syscall gate.** The 8259 PIC is remapped to vectors
    32–47, PIT channel 0 runs at 100 Hz, the IDT has DPL0 gates for exceptions 0–31
    and IRQs 32–47, DPL3 `int 0x80` at vector 128 and IST1 for `#DF`. `pic_init()`
    explicitly disables the local APIC through `rdmsr`/`wrmsr` MSR `0x1B` (clearing
    bit 11); Limine/QEMU leaves LINT0 masked otherwise, which blocks PIC IRQ0 delivery.
    Interrupts are enabled only for the timer self-check and ring-3 `yield` wait, then
    disabled before the permanent workload loop so debugger tests remain deterministic.
13. **Phases 2–4 — ring 3, syscalls, VFS, libc.** Limine modules provide the initrd;
    the read-only VFS normalizes `boot():/path` to `/path`. `user.elf` is linked as
    x86-64 `ET_EXEC` at `0x400000`; the loader maps `PT_LOAD` pages with `PAGE_USER`,
    allocates a 4-page user stack at `0x7fc000..0x800000`, validates user buffers and
    enters ring 3 with user selectors `0x2b`/`0x33`. The int `0x80` ABI implements
    `write`, `exit`, `ticks`, `yield`, `getpid`, `open`, `read` and `close`. The demo
    init prints its VFS listing/content and exits with status 42.
14. **Phase 5 — debugger writes, watchpoints and DWARF.** Target/controller/UI support
    bounded `M` memory writes, `P`/`G` register writes verified by fresh `g` reads,
    hardware write/read/access watchpoints via `Z2`/`Z3`/`Z4` with stop-reply
    classification and detach cleanup, and a pure `dwarf.py` parser/evaluator built on
    pyelftools. DWARF variables are resolved in lexical scope at the live RIP, evaluated
    against real registers/memory with bounded reads (64 KiB/variable, 256 array
    elements), and report unsupported/malformed data as errors rather than invented
    values. UI keys `w`, `v`, `t` open/trigger these actions; `t` toggles an 8-byte
    write watchpoint at the cursor.
15. **Phase 6 — KVM, UEFI and USB.** TCG single-threaded remains the default.
    `QEMU_ACCEL` supports `tcg`, `tcg,thread=single`, `tcg,thread=multi` and explicit
    `kvm`; `scripts/check_kvm.sh` validates a readable/writable `/dev/kvm` character
    device and `vmx`/`svm` and there is no silent fallback. `scripts/find_ovmf.sh`
    locates OVMF (with `ONYX_OVMF_FIRMWARE` or `ONYX_OVMF_CODE`/`ONYX_OVMF_VARS`
    overrides) for `run-serial-uefi`. `scripts/make_usb.sh` validates the ISO's size,
    MBR boot signature and nonempty partition table, copies it atomically to
    `build/onyx-usb.img` and prints (but never executes) a `dd` command.
    Physical-hardware boot remains untested.
16. **Phase 7 — CI and hardened verification.** `.github/workflows/ci.yml` runs
    `make verify` on Ubuntu with Python 3.12 under TCG and uploads `build/logs` and
    `build/test-logs` on failure. `scripts/verify.sh` checks POSIX shell syntax,
    required targets, boot
    markers, the USB image against the ISO, optional KVM/UEFI smokes when available,
    selftests, unit/integration tests, tracked-file hygiene and lingering QEMU;
    skipped optional host capabilities are reported, while available checks must pass.
17. **Phase 8 — documentation and final verification.** Update README/DEVELOPMENT and
    the live screenshot, then run the complete `make verify` suite and commit with the
    repository-local identity.

**Git identity:** repository-local Git identity is configured as
`dustin04x <dustin04x@users.noreply.github.com>`. This keeps project commits
clearly identified without changing the user's global Git configuration.

---

## 3. Layout

```text
Makefile                  # POSIX sh recipes; venv, iso, usb, run-serial[-kvm|-uefi],
                          # run-debug[-kvm], debugger, debug[-kvm], selftest,
                          # test, test-property, fuzz, test-cov, test-integration,
                          # verify, clean
README.md                 # exact build/run instructions, keys, limitations
DEVELOPMENT.md            # this plan, living status, decisions, verification log
requirements.txt          # runtime: textual, capstone, pyelftools (pinned)
requirements-dev.txt      # -r requirements.txt + pytest, pytest-asyncio, pytest-cov,
                          # hypothesis, ruff, mypy (pinned)
pytest.ini                # pythonpath=debugger, testpaths=debugger/tests
.github/workflows/ci.yml  # Ubuntu/Python 3.12 TCG verify + property/coverage CI
.github/workflows/nightly-fuzz.yml # scheduled Hypothesis max_examples=10000
scripts/                  # POSIX sh helpers: make_iso/make_usb, verify_limine,
                          # run_serial/run_debug/run_qemu_debug, check_kvm,
                          # qemu_accel, find_ovmf, verify
third_party/limine/       # pinned Limine v12.12.0 files needed for x86-64 build/boot,
                          # LICENSE, PROVENANCE.md; host tool ignored under this dir
kernel/
  linker.ld               # higher-half ELF layout, single RWE segment, request markers
  limine.conf             # timeout 0, KASLR disabled, /init.elf and /hello.txt modules
  include/limine.h        # copied from Limine v12.12.0
  include/onyx.h, cpu.h, serial.h, bootinfo.h, gdt.h, idt.h, workload.h
  include/paging.h, irq.h, mem.h, user.h, vfs.h
  src/entry.S             # _start/kernel_entry: bss zero, own stack, call kmain
  src/cpu.S               # GDT/TSS load, exception/IRQ/syscall stubs, common stub
  src/paging.c, paging_switch.S     # 4-level page tables, allocator, CR3/stack switch
  src/irq.c               # PIC remap, PIT 100 Hz timer, LAPIC disable, IRQ dispatch
  src/gdt.c, idt.c        # descriptors, TSS, 256-entry vector table
  src/syscall.c           # int 0x80 dispatch, user validation, syscall ABI
  src/user.c, user_switch.S         # ring-3 ELF loader, user stack, entry/exit
  src/vfs.c               # read-only Limine-module initrd VFS
  src/serial.c            # COM1 115200 8N1 polled I/O and hex/decimal helpers
  src/bootinfo.c          # Limine request validation, memmap/HHDM/module summary
  src/mem.c               # freestanding memcpy/memset/memmove/memcmp
  src/workload.c          # test_function, workload_loop, volatile counters
  src/kmain.c             # boot sequence, paging/IRQ/self-test, ring-3 init, workload
user/
  include/onyx_user.h     # userland syscall wrappers and ABI constants
  src/start.S             # _start entry calling user main
  src/libc.c              # minimal write/exit/ticks/yield/getpid/open/read/close libc
  src/init.c              # demo init: VFS, ring-3 output, yield, exit 42
  user.ld                 # user ELF linked at 0x400000
  hello.txt               # module-backed file read by init
debugger/
  baremetal_onyx/
    __init__.py           # package marker
    __main__.py           # CLI args and app startup
    view.py               # shared debugger state/snapshot types
    rsp.py                # pure RSP codec: checksum, escaping, packet/stop parsing
    remote.py             # async socket transport and raw RSP session
    registers.py          # target XML fetch/parse, g-packet decode, P/G write encoding
    target.py             # target ops: memory/register reads+writes, breakpoints, watchpoints
    symbols.py            # ELF function symbols via pyelftools
    dwarf.py              # pure DWARF parser/expression evaluator (bounded, no fabrication)
    disasm.py             # Capstone decode, anchoring, symbol/original-byte overlay
    cfg.py                # basic blocks, edges, T/F/goto/unknown labels
    controller.py         # async state machine, snapshots, writes/watchpoints/DWARF actions
    ui/
      __init__.py         # UI package marker
      app.py              # Textual App, bindings, resize/narrow handling, input modals
      panels.py           # disassembly, CFG, registers, variables, watchpoints, symbols, memory
      format.py           # pure Rich-text formatting (testable without a terminal)
      theme.tcss          # black compact theme and colors
  tests/
    unit/                 # pytest, no QEMU; conftest.py real DWARF fixture helpers
    property/             # deterministic Hypothesis property/fuzz tests
    integration/          # pytest with real QEMU; qemu_harness.py
```

---

## 4. Milestones

### M0 — Environment and plan (complete)

- Verified tools: GCC 16.2.1, GNU as/ld, make 4.4.1, QEMU 11.1.4, xorriso 1.5.8,
  GDB 18.1, git 2.56.1, Python 3.14.10. NASM and mkisofs are absent and not needed.
- Limine v12.12.0 release extracted to `third_party/limine/`; host tool builds;
  `kernel/include/limine.h` copied from the matching protocol headers.
- `.venv` created with Textual 8.2.8, Capstone 5.0.9, pyelftools 0.33, pytest 9.2.0, pytest-asyncio 1.5.0.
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
  segment selector, hardware error code); `make selftest` (alias
  `make run-selftest`) builds/runs both with serial markers checked and a timeout.
  It also builds `ONYX_SELFTEST_BIG_KERNEL`, which pads `.bss` past 2 MiB so the
  multi-PT kernel mapping and W^X remap paths boot under QEMU to `workload started`.
  Normal images contain no deliberate traps and no padding.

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
  ERROR handling; serializes target operations; target-mutating controller operations
  are ignored unless STOPPED, while pause (and reconnect) are accepted during RUNNING
  and panel switching/quit remain available. No widget code calls the target directly.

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

### M6 — Textual visual debugger (original baseline; extended in Phase 5)

*The baseline below is preserved for history. Phase 5 adds the VARIABLES and
WATCHPOINTS panels, keys `1`–`7`, and writable memory/registers via `m`/`w`/`v`/`t`;
see §4A and item 14.*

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
  - RUNNING: register/memory/disasm content marked stale/dimmed; target-changing
    actions are disabled, while pause/reconnect, panel switching and quit remain active.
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

### M8 — Verification, documentation, release polish (original baseline; extended in Phase 7)

*The baseline below is preserved for history. The expanded verification gates
that also check shell syntax, USB, optional KVM/UEFI and lingering QEMU are
recorded in §4A and §5.*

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

## 4A. Expansion phases (Phases 0–8 complete)

- **Phase 0 — paging and physical allocator (complete, commit `b03d3e8`):** build
  PML4/PDPT/PD/PT tables from Limine memory map/HHDM, map the kernel at 4 KiB and
  the HHDM at 2 MiB, allocate a kernel stack, switch CR3/stack, and provide bump +
  free-list physical pages with `kmalloc`/`kfree`. Acceptance: serial log reports
  `Paging enabled`; normal boot, selftests and debugger integration still pass.
- **Phase 1 — interrupts, timer and syscall gate (complete, commit `e91c58c`):**
  remap PIC to vectors 32–47, program PIT at 100 Hz, disable local APIC in
  `pic_init()`, install exception/IRQ/syscall IDT gates and verify timer ticks.
  Acceptance: serial log reports `timer IRQ ok` (ticks observed at 100 Hz); debugger
  tests remain deterministic because interrupts are off before the workload loop.
- **Phases 2–4 — ring 3, syscalls, VFS and libc (complete, commit `d8fef43`):**
  load `/init.elf` from Limine modules, map user pages/stack, run at CPL3, implement
  int `0x80` syscalls and read-only VFS, build userland libc and demo init.
  Acceptance: serial log reports `VFS files:`, `/hello.txt` content and
  `ring3: init complete, status=42`; debugger integration still works.
- **Phase 5 — debugger writes, watchpoints and DWARF (complete):** target/controller/UI support memory and register writes,
  hardware watchpoints and DWARF variable evaluation, with real-QEMU integration
  tests that restore modified state. Acceptance: 263 unit tests and 11 real-QEMU
  integration tests pass; no fabricated values; detach removes breakpoints and
  watchpoints.
- **Phase 6 — KVM, UEFI and raw USB image (complete):** validated optional KVM
  acceleration, OVMF/UEFI serial boot, raw hybrid image target and helper scripts.
  Acceptance: `make run-serial` (TCG), `make run-serial-kvm` (when KVM usable) and
  `make run-serial-uefi` (when OVMF present) all pass on the development host;
  `make usb` produces a byte-identical validated image.
- **Phase 7 — CI and hardened verification (complete):** GitHub Actions workflow and
  expanded `scripts/verify.sh` with syntax/target preflight, marker/USB/optional
  KVM/UEFI checks, selftests, tests, hygiene and lingering-QEMU detection.
  Acceptance: local `make verify` passes; CI workflow runs the same target under TCG.
- **Phase 8 — docs and final verification (complete):** README, DEVELOPMENT and
  the live screenshot were refreshed, the combined `make verify` passed (TCG
  serial boot, USB image, KVM and UEFI smokes, `#UD`/`#GP` selftests, 263 unit
  tests, 11 real-QEMU integration tests, tracked-file hygiene and no lingering
  QEMU), and the work was committed.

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
- Memory/register write encoding, bounds/error handling and readback verification;
  hardware watchpoint add/remove/stop classification (`Z2`/`Z3`/`Z4`) and detach cleanup.
- DWARF parsing/evaluation against a real GCC-built DWARF fixture: lexical-scope
  lookup, common location expressions, bounded reads/array caps, malformed/unsupported
  debug info errors and no fabricated values.
- Build/run scripts and CI wiring: KVM checks, acceleration allowlist/no-fallback,
  OVMF discovery, USB image validation, UEFI/run-script behavior, `sh -n` syntax.
- Formatting/rendering helpers and Textual Pilot layout/key/state tests with a test
  controller. These fakes are test-only; production entry points never select a demo or
  fake backend.

### Property/fuzz tests (`make test-property`, `make fuzz`)

- Hypothesis targets RSP packet encoding/decoding and stop replies, target.xml
  includes/DTD/entity handling, DWARF expression evaluation, and ELF header
  validation via `SymbolTable.from_elf`.
- `conftest.py` registers a deterministic profile (`max_examples=200`,
  `derandomize=True`, fixed seed derived from the `0xBAREMETAL` literal) for
  CI-blocking `make test-property`. `make fuzz` uses `max_examples=10000` and
  runs on the nightly schedule; failing examples are stored in
  `.hypothesis/examples/` and uploaded by CI.

Coverage target: 80% line+branch for `debugger/baremetal_onyx/` via
`make test-cov` (`--cov-branch`, XML at `build/coverage.xml`). Measured baseline
is 86.25%, so no staged milestone reduction was needed. UI glue and
QEMU-dependent adapters are exercised by Pilot and live integration tests rather
than chased for line coverage.

### Integration tests (`make test-integration`, real QEMU only)

`qemu_harness.py` starts a fresh QEMU instance for each test (or test module where
isolation permits), chooses a free loopback port, boots `build/onyx.iso` with TCG,
serial to a log file, and waits for the workload-started marker with a deadline. It
captures QEMU output, always kills the process group, and never reports a skip as a
pass. If QEMU, the ISO, or a required tool is missing, tests fail with an explicit
message.

Coverage: attach/registers/memory-vs-ELF, live breakpoint hit, step and continue
re-hit, disassembly at RIP and at breakpoint, pause, detach/reconnect, abrupt
disconnect/reconnect, CFG for live workload, live memory and register writes
(modified state restored), hardware watchpoint behavior, live DWARF variable
evaluation, and a live Textual Pilot workflow. Test facts come only from the real
target. The boot/selftest checks use real QEMU and the real serial log.

### Verification gates

- `make test` → unit tests only.
- `make test-integration` (depends on ISO) → live QEMU tests.
- `make iso` → kernel ELF, ring-3 init ELF, hybrid BIOS/UEFI ISO.
- `make usb` → validated raw hybrid image `build/onyx-usb.img`.
- `make run-serial-kvm` / `make run-serial-uefi` → optional KVM/UEFI boot checks.
- `make verify` → preflight/shell syntax, clean build, ISO, serial markers, USB,
  optional KVM/UEFI smokes when available, selftests, unit + integration tests,
  tracked-file hygiene and lingering-QEMU check.

---

## 6. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Limine request/linker misplacement causes boot failure | Request markers in dedicated KEEP sections; verify base revision at runtime; M1/M2 boot before adding complexity. |
| Compiler emits runtime/SSE/FP helpers | Freestanding flags, own mem* routines, `nm -u` empty check, objdump inspection. |
| Exception stub frame/stack misalignment | Dedicated common stub, IST1 for `#DF`, fatal-only handler, isolated `#UD` and `#GP` self-test images; QEMU `-no-reboot`. |
| QEMU RSP quirks (register numbering, stop semantics, detach) | Use `g` + XML layout; verify with real QEMU tests; no reliance on per-register packets; test `D` and abrupt-disconnect behavior before documenting it. |
| Breakpoint `0xCC` shown as code or left behind | Original-byte cache; deterministic skip/reinsert; cleanup on detach; reconnect tests; disassembly overlay unit tests. |
| Debugger UI blocks or races with target I/O | Single asyncio event loop, serialized controller operations, running state disables target-mutating actions while pause/reconnect and panel switching remain available, no target calls from widgets. |
| CFG overclaims / misdecodes data | Single-function linear sweep only; explicit incomplete/unavailable/unknown/external/invalid labels; documented limitation; no jump tables. |
| Live tests flaky or QEMU processes leak | Free-port selection, deadlines, serial markers, process-group termination, fresh target per test/module, TCG single-thread default. |
| Supply chain / tracked artifacts | Pinned versions, provenance checksums, generated tools/build/venv ignored, final status check. |
| Paging/HHDM misconfiguration or allocator corruption | Build tables from Limine memmap, map HHDM with 2 MiB pages up to the single-PD limit, zero allocated pages, verify serial `Paging enabled` and live tests. |
| PIC IRQ0 not delivered under Limine/QEMU | Explicitly disable the local APIC via MSR 0x1B in `pic_init()`; bounded PIT self-check asserts `timer IRQ ok` before boot is accepted. |
| Ring-3 ELF/buffer validation bugs | Validate ELF magic/type/machine/segment bounds, map with `PAGE_USER`, check every user range against mapped pages before copy/write, keep one process and reset syscall state on exit. |
| Bad debugger writes or watchpoint slots exhaust | Writes only while stopped, chunked packet bounds, fresh `g` readback verification, hardware request errors surfaced, detach removes breakpoints/watchpoints, integration tests restore target state. |
| DWARF evaluator fabricating or over-reading | Pure pyelftools parser, bounded reads (64 KiB/variable), capped arrays, explicit errors for malformed/unsupported locations, real GCC fixture and live-QEMU tests. |
| KVM/UEFI optional paths masking failures | TCG remains default; explicit `kvm` is validated up front with no silent fallback; optional verify smokes must pass whenever the host capability exists, otherwise the skip reason is printed. |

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
| Phase 0 Paging/allocator | Complete | Commit `b03d3e8`; serial boot reports `Paging enabled`; 4-level page tables, 4 KiB kernel pages, 2 MiB HHDM huge pages, 4-page kernel stack and bump/free-list allocator; boot, selftests, unit and real-QEMU debugger tests pass. |
| Phase 1 PIC/PIT/syscall gate | Complete | Commit `e91c58c`; serial log reports `timer IRQ ok` at 100 Hz after PIC remap to vectors 32–47; local APIC disabled in `pic_init()` via MSR 0x1B; IDT includes DPL3 int 0x80 gate and IST1 `#DF`; all checks pass. |
| Phases 2–4 ring 3/VFS/syscalls/libc | Complete | Commit `d8fef43`; boot log lists `/init.elf` and `/hello.txt`, runs ring-3 init, prints `/hello.txt` and exits status 42; user ELF at 0x400000, stack 0x7fc000..0x800000, syscalls write/exit/ticks/yield/getpid/open/read/close; all checks pass. |
| Phase 5 debugger writes/watchpoints/DWARF | Complete | Target/controller/UI support M memory writes, P/G register writes with g readback, Z2/Z3/Z4 watchpoints, and pure bounded DWARF evaluation; 263 unit tests and 11 real-QEMU integration tests pass with modified target state restored. |
| Phase 6 KVM/UEFI/USB | Complete | Optional validated KVM, OVMF UEFI boot, raw hybrid USB image and new scripts/targets implemented; `make run-serial-kvm` and `make run-serial-uefi` passed on this host, `make usb` produces validated `build/onyx-usb.img`; physical-hardware boot not tested. |
| Phase 7 CI/verification hardening | Complete | `.github/workflows/ci.yml` runs `make verify` on Ubuntu/Python 3.12 under TCG; `scripts/verify.sh` checks syntax/targets/boot markers/USB/optional KVM+UEFI/selftests/tests/hygiene/lingering QEMU; build-script unit tests expanded. |
| Phase 8 docs/final verification | Complete | README/DEVELOPMENT updated for implemented Phases 0–8 and live 7-panel QEMU screenshot refreshed. Combined `make verify` PASS: TCG serial boot markers, validated USB image, KVM smoke, UEFI smoke, `#UD`/`#GP` selftests, 263 unit tests, 11 real-QEMU integration tests, tracked-file hygiene, no lingering QEMU. Work committed with repo-local identity. |
| WS2 debugger backend PR1–9 | Complete | Typed errors/resilience, view models, frame-pointer and DWARF CFI unwinding, source/DWARF line mapping, object/global symbols, CFG enhancements, protocol/target additions, and compatibility tests; DEVELOPMENT.md updated. |
