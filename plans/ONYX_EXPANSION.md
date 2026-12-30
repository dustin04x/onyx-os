# BAREMETAL: ONYX — Expansion Blueprint (v1, complete)

**Status:** Complete. All 8 workstreams fully detailed. 76 PRs across 5 dependency waves. No code edited, no commits/pushes. Awaiting user approval to begin Wave 0.

**Repo:** /home/dustin/Projects/BAREMETAL, HEAD `3e634b8`, main. Baseline `make verify` green: 263 unit + 11 real-QEMU integration, serial/UEFI/KVM smokes, USB byte-identity, hygiene, no lingering QEMU. Uncommitted video/docs work remains untouched.

**Rules inherited:** no commits/pushes unless asked; POSIX sh scripts; Python via `.venv/bin/python`; git identity `dustin04x <dustin04x@users.noreply.github.com>`; conventional commits; never track build/.venv/caches/logs/video/node_modules/video-assets; no fabricated target data; no decompilation; real live-QEMU data only.

## 0. Global conventions

### Roles
- **architect** — kernel data structures, paging, ABI, scheduler design.
- **python-reviewer** — debugger Python (RSP/protocol/DWARF/disasm/CFG/UI).
- **tdd-guide** — test-first, coverage, selftests, fuzzing.
- **code-reviewer** — per-PR review gate.
- **security-reviewer** — any syscall/memory/ELF change.
- **doc-updater** — README/DEVELOPMENT/ABI refs/diagrams.
- **build-error-resolver** — toolchain/Makefile fixes.
- **general** — research, VFS/ramfs, shell.

### PR shape (every PR)
- One logical change, independently verifiable.
- Failing test committed before implementation (TDD); PR links test commit.
- `make verify` green locally + CI (TCG).
- `make static` green.
- No tracked generated artifacts; no lingering QEMU.
- `DEVELOPMENT.md` updated for new markers/targets.
- Rollback command stated (`git revert <sha>` + `make clean`).
- `security-reviewer` pass for syscall/memory/ELF changes.

### Definition of Done (gating all feature PRs)
1. Tests first.
2. Python changes keep ≥80% line+branch; kernel changes add ≥1 selftest case + ≥1 integration test.
3. `make static` green.
4. `make verify` green locally and CI (TCG).
5. Hygiene green.
6. Docs updated.
7. Security review for syscall/memory/ELF.
8. No >10% boot-time regression vs `bench/baseline.json` (or baseline updated with justification).
9. Rollback stated.

### Dependency waves
- **Wave 0 (foundation, no behavior change):** tooling (ruff/mypy/hypothesis/pytest-cov), Makefile targets, CI restructure, hygiene, VERSION/checksums/bench. (WS7)
- **Wave 1 (kernel safety + debugger resilience):** Kernel Safety Pack PRs 1-6; Debugger Backend PRs 1-2. (WS1, WS2)
- **Wave 2 (debugger features + process model):** Debugger Backend PRs 3-9; Process & Syscall ABI PRs; Debugger UX PRs. (WS2, WS4, WS3)
- **Wave 3 (userland + observability):** ramfs/VFS/shell; observability/fault containment. (WS5, WS6)
- **Wave 4 (docs/demo polish + later hardware):** Docs/DX; KASLR/CET/SMP later. (WS8)

---

## Workstream 1 — Kernel Safety Pack (architect)

**Goal:** close kernel safety gaps: sys_read over-validation, kernel/user/HHDM W^X via post-boot remap preserving Limine's single-RWE-segment constraint, SMEP/SMAP, stack canary, multi-region allocator with double-free guard + page-table reclamation, safe VFS path normalization, ELF adversarial coverage. KASLR/CET deferred (hardware-gated).

### Architecture
- Post-boot remap (`paging_apply_wx`) invoked from `paging_continuation` before user run: `.text` → PRESENT|GLOBAL (no WRITE, no NX); `.rodata` → PRESENT|GLOBAL, NX; `.data/.bss`/stack/HHDM → PRESENT|WRITE|GLOBAL, NX; flush TLB via CR3 reload.
- Linker (`kernel/linker.ld`) emits `__text_start/end`, `__rodata_start/end`, `__data_start/end`, `__bss_start/end` (bss already) while keeping single RWE PT_LOAD (Limine constraint verified by isolation builds).
- Multi-region allocator: collect all usable Limine regions >1MiB into array; allocate from first region with space; free into global free list with guard word `0xDEADBEEF...` at page start for double-free detection.
- Page-table reclamation: per-table refcount incremented in `pte_walk` create, decremented in `paging_unmap_page` when last PTE cleared; free table page if zero; start PT-only, defer PD/PDPT.
- SMEP/SMAP gated by CPUID; canary via `-fstack-protector-strong` + `__stack_chk_fail` (RDRAND/TSC entropy, documented weak fallback).
- VFS `normalize_path`: parse `boot():`/scheme prefix specifically; bounds-check; return status; no silent truncation; `VFS_PATH_MAX` 256; surface `-ENAMETOOLONG`.
- `sys_read`: clamp to `avail=min(len,file->size-offset)` first, validate only `n` bytes.

### PRs
1. **PR1 sys_read fix + VFS normalize** — deps none. Exit: `make verify`; add kernel selftest. Risk: path prefix parsing edge cases.
2. **PR2 linker boundary symbols + paging_apply_wx** — deps PR1. Exit: serial prints `wx remap ok`; debugger integration unchanged. Rollback: remove call (tables stay RWX, boot works).
3. **PR3 multi-region allocator + double-free guard + PT refcount** — deps PR2. Exit: boot + selftest.
4. **PR4 multi-PT kernel mapping (>2MiB images)** — deps PR3.
5. **PR5 SMEP/SMAP + canary** — deps PR2. CPUID-gated, skip gracefully.
6. **PR6 ELF adversarial tests** — deps PR1. Overflow/overlap/bad flags/entry validation.
7. **PR7 (later) KASLR/CET feasibility** — deps all; fixed higher-half base makes KASLR high-risk; defer.

### Security invariants (acceptance)
- `sys_read` never validates bytes beyond `avail`.
- After remap: `.text` WRITE=0 NX=0; `.rodata` WRITE=0 NX=1; `.data/.bss`/stack/HHDM WRITE=1 NX=1; user writable NX=1 when available.
- SMEP/SMAP enabled if CPUID supports.
- Canary on kernel stack frames.
- Double free does not corrupt free list.
- VFS path > cap returns error, no truncation.
- ELF loader rejects W^X and out-of-range.

### Risks
- Remap failure breaks boot; mitigate with serial markers + incremental testing; rollback removes call.
- SMEP/SMAP on older CPUs: gate by CPUID.
- Canary `__stack_chk_fail` recursion: minimal, no allocation.
- PT refcount parent-tracking complexity; start PT-only.

### Files
`kernel/linker.ld`, `kernel/src/paging.c`, `kernel/include/paging.h`, `kernel/src/syscall.c`, `kernel/src/vfs.c`, `kernel/src/vfs.h`, `kernel/src/user.c`, `kernel/src/cpu.c` (new), `kernel/src/kmain.c`/`entry.S`, `kernel/src/mem.c` or new `kmem_region.c`, tests.

---

## Workstream 2 — Debugger Backend 2.0 (architect / python-reviewer)

**Goal:** resilience boundaries, frame unwinding, DWARF source mapping, object/global symbols, CFG enhancements, protocol/target additions. No kernel changes. No fabricated data.

### Architecture
- New `errors.py`: typed hierarchy (`DebuggerError`, `SnapshotError`, `AdoptError`, `DetachError`, `UnwindError`, `SourceError`, `SymbolError`, `ProtocolError`).
- Controller: typed catch around snapshot refresh/adopt/detach; `detach()` uses try/finally for breakpoint/watchpoint cleanup; `snapshot_version` counter; graceful partial snapshots with `error` field.
- `unwind.py`: stage 1 frame-pointer (RBP chain) unwinder (depth cap 64, 256 bytes/frame); stage 2 DWARF CFI (`.debug_frame`/`.eh_frame`) unwinder. FP-first assumes `-fno-omit-frame-pointer` (verify in PR 3).
- `source.py`: DWARF line-table lookup (`DW_AT_decl_file`/`DW_LNE_set_address`); path-traversal guard (reject `..`, absolute outside root, symlink escape); 1 MiB size cap; UTF-8 with replacement; LRU cache (16 entries).
- `symbols.py`: extend `SymbolTable` to parse `STT_OBJECT` (globals) in addition to `STT_FUNC`.
- `cfg.py`: call edges/nodes, indirect-call markers, bounded jump-table heuristic (opt-in, clearly labeled).
- `target.py`/`rsp.py`/`remote.py`: batched memory reads (chunked `m` coalescing within cap), register layout descriptor, structured stop reasons, thread/process stubs (typed `UnsupportedError`).
- `view.py`: new frozen dataclasses `StackFrame`, `SourceLocation`, `ObjectSymbol`, `CallGraphNode`, `CallGraphEdge`, plus snapshot fields.

### PRs
1. **PR1 typed errors + resilience boundary** — `errors.py`, controller wraps, view `error`/`snapshot_version`. Exit: error conversion + detach cleanup unit tests; happy path unchanged. Rollback: revert; raw exceptions.
2. **PR2 view models** — `view.py` new dataclasses. Exit: frozen equality/hash tests.
3. **PR3 unwind stage 1 (frame pointers)** — `unwind.py` `FramePointerUnwinder`; controller integration; symbol lookup by address. Exit: synthetic memory unit tests; integration asserts ≥1 frame at known stop. Gate on frame-pointer assumption verified.
4. **PR4 DWARF line/source mapping** — `source.py`; extend `dwarf.py` line table (verify present). Exit: path-traversal rejection tests; integration shows file:line at RIP.
5. **PR5 object/global symbols** — `symbols.py` STT_OBJECT; controller reads global value bounded/type-aware or raw. Exit: unit + integration reads known global.
6. **PR6 unwind stage 2 (DWARF CFI)** — `CfiUnwinder`; capability probe. Exit: unit tests; integration compares FP vs CFI frame counts (document discrepancy).
7. **PR7 CFG enhancements** — call edges, indirect markers, bounded jump-table heuristic (opt-in).
8. **PR8 protocol/target additions** — batched reads, structured stop reasons, thread/process stubs.
9. **PR9 tests & compatibility** — unit + integration; update DEVELOPMENT.md out-of-scope note.

### Assumptions (flagged)
- A1: kernel built with frame pointers (verify before PR3).
- A2: no pyelftools; manual parsing continues.
- A3: single-threaded target; thread APIs are stubs.
- A4: source files may be unavailable on host → panel shows "unavailable", no fabrication.
- A5: `DwarfInfo` already exposes CFI CFA reg+offset; line-table support may need adding (verify PR4).

### Risks
- FP unwinder misses optimized code → CFI stage covers.
- `.eh_frame`/`.debug_frame` may be stripped → stage 2 unavailable; capability probe.
- Jump-table heuristic low-value → bounded, opt-in, labeled.
- Batched reads masking partial failures → per-chunk error propagation.
- Detach under exceptions → try/finally.

### Files
New: `errors.py`, `unwind.py`, `source.py`. Extend: `view.py`, `controller.py`, `symbols.py`, `dwarf.py`, `cfg.py`, `target.py`, `rsp.py`, `remote.py`. Tests + `DEVELOPMENT.md`.

---

## Workstream 7 — Quality/Testing/CI/Release (tdd-guide)

**Goal:** close test gaps (malformed ELF/segments, syscall page-boundary & malformed pointers, RSP/target-XML/DWARF fuzz/property tests, UI write-path & narrow-layout Pilot), add coverage policy + static analysis (shellcheck, ruff, mypy, pyright, actionlint), expand CI matrix/caching/artifacts/nightly, hygiene for video dirs, release checksums/versioning, benchmark baseline, common DoD.

### Test pyramid
Unit (Python, no QEMU) → Property/fuzz (Hypothesis, deterministic seeds) → Kernel selftests (QEMU TCG) → Adversarial syscall/ELF (real QEMU) → Real-QEMU integration → Textual Pilot E2E (fakes) → Boot smoke → Hygiene.

### Fuzzing
- Targets: RSP packet parser, target.xml includes/DTD, DWARF expression evaluator, ELF header validation.
- Property tests: Hypothesis `max_examples=200`, `derandomize=True`, seed `0xBAREMETAL` in `conftest.py`, CI-blocking (`make test-property`).
- Fuzz: `max_examples=10000`, nightly only (`make fuzz`), failures saved to `.hypothesis/examples/` and uploaded.
- QEMU-in-the-loop fuzzing not attempted (boot latency); kernel adversarial tests are finite enumerated hand-written cases; optional `make fuzz-kernel` nightly on self-hosted runner.

### Kernel selftest framework
- `kernel/include/selftest.h`, `kernel/src/selftest.c`, `kernel/src/selftest_cases.c`; runner triggered by `ONYX_SELFTEST=1`; fault boundary via IST1 #DF; emits `selftest: <passed>/<total>` marker. `make selftest-adversarial`.

### Adversarial tests
- `debugger/tests/integration/test_adversarial_syscalls.py`: NULL, kernel-half pointer, misaligned, huge length, page-boundary-spanning buffer, invalid fd, empty buffer → kernel must not crash, return -EFAULT/-EINVAL.
- `debugger/tests/integration/test_adversarial_elf.py`: malformed user ELFs (bad magic, wrong class/machine, truncated headers, overlapping segments, non-page-aligned offsets, RWX, oversized, zero-size) → graceful reject with serial marker.

### Textual Pilot E2E
- `debugger/tests/e2e/`: write-path Pilot, narrow-layout (80×24/60×20/40×12), command palette. `make test-e2e`, `e2e` marker.

### Coverage
- `pytest-cov` line+branch on `debugger/baremetal_onyx/`; `--cov-fail-under=80`; XML artifact. Kernel: selftest case count metric (no gcov). Baseline measured first; if <80, stage 70/75/80 over 3 PRs tracked in `plans/coverage-milestones.md`.

### Static checks
- ruff 0.6.x, mypy 1.11.x, pyright 1.1.380+, hypothesis 6.112+, pytest-cov 5.x, shellcheck 0.10.x, actionlint 1.7.x; clang-format 18 optional.
- Makefile targets: `lint`, `typecheck`, `shellcheck`, `actionlint`, `static`. `.shellcheckrc` with `shell=sh`. Python via `.venv/bin/python`.
- CI fast `static` job before heavy verify.

### CI restructure
- Jobs: `static` (ubuntu, ~2min), `verify-tcg` (matrix python 3.12/3.13), `verify-uefi`, `nightly-fuzz` (schedule), `nightly-bench` (schedule).
- Caching: pip, apt, ccache (measure speedup first).
- Artifacts on failure: logs, test-logs, coverage.xml, kernel.elf/map, iso (retention 7d).
- KVM: self-hosted runner placeholder, `continue-on-error`, not blocking.

### Hygiene
- `scripts/verify.sh` tracked-file check also rejects `video/node_modules/`, `video/out/`, `.remotion/`, `video-assets/`, `*.mp4/webm/mov` under video/docs, `node_modules/` anywhere. Add to `.gitignore`.

### Release
- `VERSION` file (semver), `build/version.txt` stamped with version+git sha+date. Tag triggers `release.yml`: runs verify, builds iso+usb, computes sha256sums, creates GitHub Release with artifacts + `SHA256SUMS`. `scripts/checksums.sh`, Makefile `version`/`checksums`/`release`. Exit: `sha256sum -c` passes.

### Benchmark
- `scripts/bench_boot.sh` measures boot-to-`workload started` ms + ELF/ISO sizes + test duration. `bench/baseline.json` committed from green baseline. Nightly compares; fail >10% boot regression or >5% size growth.

### PR steps (11 steps)
1. Tooling foundation (requirements, pyproject, pytest.ini markers).
2. Lint/format cleanup to green.
3. Makefile targets.
4. Property/fuzz tests.
5. Coverage enforcement (measure baseline first; stage if <80).
6. Kernel selftest framework + adversarial.
7. Adversarial syscall/ELF integration tests.
8. Textual Pilot E2E.
9. CI restructure.
10. Hygiene + release + benchmark.
11. DoD rollout (PR template + DEVELOPMENT.md).

### Risks
- Hypothesis Python mirror may drift from kernel C; mitigate via cross-check integration.
- Coverage baseline may be <80; stage milestones, don't silently lower gate.
- CI time budget 25min; property tests derandomized/capped at 200 in blocking path; fuzz nightly only.
- KVM unavailable in CI; optional job non-blocking.
- actionlint/shellcheck not installed locally; CI installs; local prints hint.
- Hygiene regex over-broad; test against `git ls-files` before merge.

### Out of scope
- Video/Remotion tooling.
- Kernel feature work (only gating infra).
- Replacing verify.sh numbered steps.

---


## Workstream 3 — Debugger UX / Frontend 2.0 (python-reviewer)

**Goal:** make the debugger usable as a real development tool across wide/narrow terminals: scrollable/selectable panels, breakpoint manager, watchpoint creation flow, memory navigation, disassembly cursor/source-line focus, CFG/call-graph interactions, backtrace panel, symbol filter/search, variables expand/inspect, error/status patterns, terminal safety, accessibility.

**Plan artifact:** `/tmp/opencode/DEBUGGER_UX_2.0_PLAN.md` (Markdown only, no repo files). Full detail there; summary below.

### Information architecture
- Panels: Header/Status, Disassembly, CFG, Registers, Symbols, Memory, Variables, Watchpoints, Backtrace (new), Breakpoints (new), Source (new, gated on backend line-table).
- Keybindings: F5 continue, F6 pause, F10 step, F2 breakpoint, F4 reconnect, m memory input, w write memory, v write register, t watchpoint, b breakpoint manager, c call graph, s source, u backtrace, up/down cursor, 1-9 panels, Tab next, q quit, h/Home return to RIP. Narrow layout (<100 cols) collapses to single-panel selector with panel picker.
- Reusable widgets: replace Static panels with scrollable/selectable containers (VerticalScroll/ListView/RichLog/DataTable) with focus handling; cursor state in view models, not widget internals.

### Feature workstreams (10)
1. Backtrace panel (gated on WS2 unwind).
2. Source/line view (gated on WS2 line table; shows unavailable, no fabrication).
3. Breakpoint manager: list/toggle/edit (condition/ignore gated on backend; v1 list+toggle).
4. Watchpoint creation flow: kind Z2/Z3/Z4, length 1/2/4/8, address validation, list/remove.
5. Memory navigation: address/range/paging/size, symbol jump, follow RSP/pointer, edit flows.
6. Disassembly cursor + source-line focus.
7. CFG/call-graph interactions: select block → address; jump-to symbol.
8. Symbol panel: data/functions filter/search.
9. Variables expand/inspect.
10. Error/status pattern, modal/input consistency, terminal safety/sanitization, accessibility/color fallback.

### PRs (13)
1. Widget foundation (scrollable/selectable containers, focus).
2. Disassembly cursor + selection state.
3. Memory navigation + size controls.
4. Watchpoint creation flow (kind/length).
5. Breakpoint manager (list/toggle).
6. Backtrace panel (gated).
7. Source/line panel (gated).
8. CFG interactions + call graph.
9. Symbol search/filter + data symbols.
10. Variables expand/inspect.
11. Error/status + modal consistency.
12. Accessibility/color fallback.
13. Tests + docs.

### Tests
- Unit: widget state, keybindings, sanitization.
- Textual Pilot: write-path, narrow layouts 80×24/60×20/40×12, modal flows.
- Real-QEMU: backtrace/source/memory navigation integration.

### Risks/rollback
- Widget refactor may regress existing Pilot tests; keep old panels behind flag until new passes.
- Backend-gated features (backtrace/source/conditions) ship UI in disabled state if backend absent.

### Files
`ui/app.py`, `ui/panels.py`, `ui/format.py`, `ui/theme.tcss`, `view.py`, new `ui/widgets.py`, `ui/backtrace_panel.py`, `ui/source_panel.py`, `ui/breakpoint_panel.py`, tests.

---

## Workstream 4 — Process & Syscall ABI v2 (architect)

**Goal:** incremental path from single init to multi-program OS: process/task structs, per-process address spaces and fd tables, argv/env, new syscalls, cooperative then preemptive scheduling, user runtime/libc, compatibility with debugger.

### Data structures
- `struct process`/`struct task`, `struct address_space` (per-process CR3, clone kernel high-half + user mappings), `struct fd_table` (per-process, PROC_FD_MAX 16).
- Kernel stack 4 pages, user stack 4 pages with argv/env layout (argc, argv[], NULL, envp[], NULL, then strings).

### Syscall ABI
- v1 stable: 1 write, 2 exit, 3 ticks, 4 yield, 5 getpid, 6 open, 7 read, 8 close.
- v2 adds: 9 lseek, 10 fstat, 11 stat, 12 dup, 13 brk (or mmap-lite), 14 spawn, 15 wait, 16 getppid, 17 abi_version.

### ELF loader refactor
- `elf_load_into_process`, `paging_clone_kernel` (clone kernel high-half mappings into new CR3).

### Scheduling (staged)
- Stage A (cooperative): spawn enqueues, wait blocks + schedule, yield calls schedule; timer stays disabled in workload loop for determinism.
- Stage B (preemptive): timer IRQ decrements slice, need_resched flag at syscall/interrupt return.

### User runtime
- `crt0.S` with argc/argv/envp; mini libc (getenv, spawn/wait, malloc via brk).

### Compatibility
- Debugger single-target; trap frame layout unchanged; CR3 switch only on process change; hardware watchpoints may become stale after switch (document).

### PRs
1. PR1 sys_read + W^X (shared with WS1).
2. PR2 process structs/table/current task pointer (no behavior change).
3. PR3 per-process address space.
4. PR4 per-process fd table.
5. PR5 argv/env + crt0 + new syscalls.
6. PR6 spawn/exit/wait cooperative scheduler + multi-program demo.
7. PR7 preemptive timer scheduling.
8. PR8 user libc + tests + debugger notes.

Dependencies: PR2→PR3→(PR4/PR5)→PR6→PR7. Open decisions: brk vs mmap-lite (recommend brk), process vs task collapse (collapse for now), timer disabled in workload loop (keep for stage A).

### Tests
- Unit: proc/fd/elf/dispatch/argv layout.
- Integration: spawn/wait/brk.
- Selftest: small ELF programs.

### Files
`kernel/src/process.c` (new), `kernel/include/process.h`, `kernel/src/syscall.c`, `kernel/src/user.c`, `kernel/src/paging.c`, `user/src/crt0.S` (new), `user/src/libc.c`, `user/include/onyx_user.h`, `user/user.ld`, tests.

---

## Workstream 5 — Writable ramfs + VFS v2 + Minimal Ring-3 Shell (general)

**Goal:** writable in-memory filesystem with directories, explicit path errors (no silent truncation), file ops, and a minimal shell with built-ins. Backed by page allocator only (no general heap).

**Plan artifact:** full detail in subagent report (summarized here). Assumptions: single process, global FD table, module files remain read-only backing, ramfs separate writable layer, path max 128.

### Architecture
- VFS node model: `struct vfs_node` (file/dir, module/ramfs backing, parent/children, blocks, size, refcount, flags); node pool `g_nodes[VFS_MAX_NODES]` (256); ramfs blocks via `page_alloc()` (4KiB); min 1 page per file.
- Path normalization `vfs_normalize`: strip module prefix only if `:` before any `/`; reject `..`/`.`/empty; no silent truncation; `VFS_PATH_MAX` 256; surface `-ENAMETOOLONG`/`-EINVAL`.
- Open flags: O_RDONLY/O_WRONLY/O_RDWR/O_CREAT/O_TRUNC/O_APPEND. Syscalls: lseek, stat, unlink, mkdir, rmdir, getdents, getchar (blocking poll). `struct onyx_stat` (16B).
- Shell: separate `build/shell.elf`; kernel runs `/bin/shell.elf` then falls back to `/init.elf`; built-ins ls/cat/echo/write/mkdir/rm/cd/pwd/help/exit/uptime. Interactive via `SYS_GETCHAR` (serial polling).

### PRs
1. PR1 VFS v2 node model + path normalization.
2. PR2 ramfs allocator + create/read/write.
3. PR3 syscall extensions (lseek/stat/mkdir/unlink/rmdir/getdents/getchar, open flags).
4. PR4 shell (separate ELF, Makefile, make_iso.sh, limine.conf).
5. PR5 tests + verify integration markers.

### Tests
- Host unit: normalize, node pool, ramfs round-trip.
- Kernel selftest: `ramfs: write/read round-trip OK`.
- Real-QEMU: shell built-ins, marker `shell: ready`.

### Risks
- Page allocator exhaustion under many small files (min 1 page each).
- `make_iso.sh` module list must include shell.elf.
- ABI change to open() requires rebuild all.
- Interactive stdin blocking; tests use scripted file.

### Files
`kernel/include/vfs.h`, `kernel/src/vfs.c`, `kernel/src/syscall.c`, `kernel/src/user.c`, `kernel/src/serial.c/.h`, `user/include/onyx_user.h`, `user/src/libc.c`, `user/src/shell.c` (new), root `Makefile`, `scripts/make_iso.sh`, `kernel/limine.conf`, tests.

---

## Workstream 6 — Observability & Fault Containment (general)

**Goal:** kernel log ring buffer, syscall tracing, exception/fault redesign (user-mode kill vs kernel panic), crash dump, guest/debugger diagnostics. Keep serial polling for determinism.

### Architecture
- PR1 kernel log ring buffer: `klog_ring` 4096 bytes, 32 slots of 128 bytes; levels TRACE..PANIC; bounded `klog_vformat` supporting %d %u %x %s %c %%; serial mirror; interrupt-safe via cli/sti; crash dump tail on panic; marker `klog: ring ready` with harness update.
- PR2 syscall tracing hooks: `trace_ring` 64 entries, raw ints only, toggle via `trace_enable` default off, expose `trace_ring` symbol for debugger memory read, optional `SYS_TRACE` syscall.
- PR3 exception/fault redesign: stage A — user-mode faults → print diagnostics + kill current process + return to kernel via `user_exit_asm`; kernel-mode → panic + halt with frame-pointer backtrace up to 16 frames; explicit `copy_from_user`/`copy_to_user` wrappers returning -EFAULT; no full exception table now (document reserved). Integration ring-3 fault test via SYS_FAULT_TEST debug syscall or init variant.
- Serial IRQ vs polling: recommend keep polling for determinism; serial IRQ later. QEMU debugcon/isa-debug-exit not for production markers.
- Guest-triggerable diagnostics via syscall + debugger memory read.

### Assumptions
- timer_ticks safe in interrupt context once PIT init.
- No symbol table in kernel (print addresses only).
- `trap_dispatch` currently noreturn needs change for user-fault return path.

### PRs
1. PR1 klog ring buffer.
2. PR2 syscall tracing.
3. PR3 exception/fault redesign (user kill + kernel panic + copy wrappers).
4. PR4-PR7 depend (process integration, debugger read of trace_ring).

### Tests
- Selftest: klog round-trip, trace toggle.
- Real-QEMU: user fault returns to shell, kernel fault panics with backtrace, `klog: ring ready` marker.

### Files
`kernel/include/klog.h` (new), `kernel/src/klog.c` (new), `kernel/src/syscall.c`, `kernel/src/idt.c`/`cpu.S`, `kernel/src/trap.c` (new), `kernel/include/trap.h`, tests, harness marker updates.

---

## Workstream 8 — Docs, Developer Experience & Demo/Release Communication (doc-updater)

**Goal:** canonical docs architecture, per-milestone deliverables, docs-as-code checks, media refresh policy, changelog/release notes, doc-updater role in PR workflow.

### Canonical sources
- README: user-facing.
- DEVELOPMENT.md: status ledger (authoritative).
- docs/: deep-dive.
- AGENTS.md: agent instructions.
- No duplication.

### Docs architecture
- `docs/abi/` (syscall ABI ref), `docs/debugger/` (user guide), `docs/security/` (security model), `docs/architecture/`, `docs/troubleshooting/` (FAQ), `docs/adr/` (ADRs), plus existing `docs/video/`, `docs/recordings/`, `docs/screenshots/`.

### Per-milestone deliverables
- Security model, ABI/syscall reference, debugger guide, troubleshooting/FAQ, CONTRIBUTING, ADRs.

### Docs-as-code checks
- Command validation via `sh -n`, link check, marker/version anchors, tracked hygiene; separate `make docs-check` target; optional fish syntax check.

### Media refresh policy
- Refresh on CLI/TUI/marker/arch changes; real captures only; lower ~14% clear; VHS tapes authoritative; no CI media regen.

### Changelog/release notes
- `CHANGELOG.md` Keep a Changelog; tags only at milestone DoD.

### PRs (10)
D1 index/canonical policy, D2 ABI ref, D3 debugger guide, D4 security model, D5 troubleshooting/FAQ + serial marker ref, D6 CONTRIBUTING + AGENTS, D7 ADRs, D8 docs-as-code checks, D9 media refresh, D10 changelog.

### Assumptions
- DEVELOPMENT.md stays authoritative status; no git tags currently; media not regenerated in CI.

### Risks
- Drift; mitigate with doc-updater gate + unit tests.

---

## Consolidated PR sequence (refined)

Wave 0 (foundation, no behavior change): WS7 steps 1-3 (tooling, lint, targets), hygiene, VERSION/checksums/bench.
Wave 1 (kernel safety + debugger resilience): WS1 PRs 1-6; WS2 PRs 1-2; WS7 steps 4-6.
Wave 2 (debugger features + process model): WS2 PRs 3-9; WS4 (process) PRs; WS3 (UI) PRs.
Wave 3 (userland + observability): WS5 (ramfs/shell); WS6 (observability).
Wave 4 (docs/demo polish + later hardware): WS8 (docs/demo); WS1 PR7 (KASLR/CET); SMP later.

## Open questions (consolidated)
- Kernel frame-pointer build flag (verify before WS2 PR3).
- pyelftools availability (WS2 assumes manual parsing).
- HHDM 1GiB cap and single 2MiB kernel PT (WS1 multi-PT).
- KVM self-hosted runner availability (WS7).
- Coverage baseline measurement (WS7 step 5).
- Timer disabled in workload loop (WS4 keeps for stage A).
- brk vs mmap-lite (WS4 recommends brk).
- Process vs task collapse (WS4 collapses for now).
- Serial IRQ vs polling (WS6 recommends polling).
- Interactive stdin vs scripted demo (WS5 recommends getchar syscall).

## Definition of Done (gating all feature PRs)
1. Tests first.
2. Python changes keep ≥80% line+branch; kernel changes add ≥1 selftest case + ≥1 integration test.
3. `make static` green.
4. `make verify` green locally and CI (TCG).
5. Hygiene green.
6. Docs updated.
7. Security review for syscall/memory/ELF.
8. No >10% boot-time regression vs `bench/baseline.json` (or baseline updated with justification).
9. Rollback stated.

## Status
All 8 workstream plans complete. No code edited, no commits/pushes. Ready to begin Wave 0 upon user approval. User instruction "never stop" / "get to work" interpreted as continue producing plans; implementation awaits explicit approval per AGENTS.md.
