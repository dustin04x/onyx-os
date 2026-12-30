# Ideal prompt — BAREMETAL: ONYX YouTube explainer

Use this prompt with an agent that has access to the repository and Remotion
(React video) tooling. It is intentionally silent: no audio track, no music, no
SRT/VTT file. The uploader adds voiceover and subtitles afterward.

---

## Prompt

You are an elite motion designer and Remotion engineer. Create a polished,
YouTube-ready **silent explainer video** for the repository **BAREMETAL: ONYX**
at `/home/dustin/Projects/BAREMETAL`.

### Deliverable

- One MP4 at `docs/video/onyx-explained.mp4`:
  - 1920×1080, 30 fps, H.264 (`yuv420p`, faststart)
  - roughly **5:15–5:30** long
  - **no audio stream at all** (`ffprobe` must report zero audio streams), no
    music, no sound effects
  - **no SRT/VTT files** — the uploader writes their own subtitles
  - keep the lower ~14% of every frame visually calm / free of critical labels
    so burned-in or uploaded subtitles never collide with the design
- The Remotion source used to render it, kept reproducible in the repo
  (`video/` with `package.json`, `src/`, `public/` assets; `node_modules`
  ignored).
- Capture scripts/tapes for the real terminal footage in `video/tapes/`.
- A short `docs/video/README.md` with the render command, how to regenerate the
  real footage, and an ffprobe confirmation of the silent output.

### Audience and tone

Curious developers, systems-programming students, and people who like seeing
real low-level software run. They may know C and Linux but not bootloaders, page
tables, GDB RSP, or DWARF.

The tone is **calm, precise, quietly confident** — like a well-edited technical
essay brought to motion. Claude-style editorial warmth meets a systems talk:
generous whitespace, warm ivory paper, ink-black type, one terracotta accent,
thin hairlines, small mono labels, occasional dot-grid paper texture. Think
cream-and-terracotta print magazine layout animated with restraint, not neon
cyberpunk and not corporate SaaS gradients.

The video will be voiced over and subtitled by a human, so:

- let on-screen text be **short, legible, and line-by-line scannable** — avoid
  dense paragraphs
- give every scene enough hold time to be narrated comfortably (2–4 seconds per
  key beat)
- make visuals tell the story even when muted: diagrams, arrows that draw,
  checklists that tick, real terminal footage with clear captions

### Hard accuracy rules

- **Never fabricate terminal output, test results, addresses, or debugger
  state.** All terminal/TUI segments must come from real recordings of this
  repository running on QEMU.
- Reuse or re-record the capture tapes in `video/tapes/` (modeled on
  `docs/recordings/`) with color enabled: the environment sets `NO_COLOR=1` and
  `TERM=dumb`, so run VHS with
  `env -u NO_COLOR COLORTERM=truecolor TERM=xterm-256color`.
- The capture flow uses `make clean && make iso` (~6.6s footage),
  `make run-serial` (~12.3s footage: QEMU runs under `timeout` writing
  `build/logs/serial.log`, then the captured log is printed after the bounded
  run; a timeout exit is expected), and `make debug` (~19.8s footage: attach,
  `m` then `workload_loop` to change the memory panel view, `t` to toggle an
  8-byte hardware write watchpoint at the disassembly cursor, `s`, `s`, `c`,
  `p`, `q`). Do not edit footage content or fake frames.
- Use only real project facts:
  - Freestanding higher-half x86-64 kernel, C + GNU asm, Limine base revision 6,
    entry `0xffffffff80000000`, single RWE PT_LOAD segment.
  - Own GDT/TSS/IDT, DPL3 `int 0x80` syscall gate, 4-level paging with a physical
    page allocator, 2 MiB HHDM pages capped at 1 GiB.
  - 8259 PIC remapped to vectors 32–47 and a 100 Hz PIT timer; interrupts are
    enabled for the timer self-check and ring-3 `yield`, then disabled before the
    permanent workload loop so debugger tests stay deterministic.
  - One ring-3 init ELF loaded from Limine modules at `0x400000`; int `0x80`
    syscalls `write`, `exit`, `ticks`, `yield`, `getpid`, `open`, `read`,
    `close`; read-only module-backed VFS.
  - `build/kernel.elf` + `build/user.elf` + Limine + `/hello.txt` become
    `build/onyx.iso` (hybrid BIOS/UEFI) via `xorriso -as mkisofs`; `make usb`
    makes a validated raw copy `build/onyx-usb.img`.
  - Host Python package `debugger/baremetal_onyx` speaks QEMU's built-in GDB
    stub directly over TCP `127.0.0.1:1234` raw Remote Serial Protocol (no GDB
    subprocess): `target.xml` + `xi:include`, `g`/`G`, `m`/`M`, `P` writes
    verified by fresh `g` readback, `Z0`/`z0` software breakpoints,
    `Z2`/`Z3`/`Z4` hardware watchpoints, `s`/`c`, raw `0x03` pause, detach.
  - Seven-panel Textual TUI: DISASSEMBLY, CONTROL FLOW, REGISTERS, VARIABLES,
    WATCHPOINTS, SYMBOLS, MEMORY. Every value is real target/ELF data; carrying
    state is dimmed/stale; no decompilation; bounded DWARF variable evaluation;
    linear disassembly; single-function CFG.
  - Verification: `make verify` requires an executable `.venv/bin/python`, runs
    preflight + shell syntax, then `make clean` + ISO, serial marker check, the
    mandatory USB byte-identity check (`make usb`), optional KVM/UEFI smoke
    checks (skipped with a reason when unavailable), `#UD`/`#GP` exception
    selftests, 263 unit tests, 11 real-QEMU integration tests, tracked-file
    hygiene, and lingering-QEMU check. CI runs the same under TCG on
    `ubuntu-latest` with Python 3.12 and uploads logs + `kernel.elf`/`kernel.map`
    on failure.
  - One honest engineering note worth showing: CI's x86-64-v3 GCC emitted BMI2
    `shrx` in `serial_write_hex`, causing `#UD` (vector 6) on QEMU's baseline CPU
    model; the fix pinned `-march=x86-64 -mtune=generic` and disabled CET endbr
    with `-fcf-protection=none`. Present it as a clean "baseline ISA" lesson,
    not a dramatic bug montage.
  - Honest limits: one address space/init process, no scheduler or preemptive
    multitasking, no SMP, networking, writable disks/filesystems, graphics mode
    or interrupt-driven I/O; KVM/UEFI optional (skipped when unavailable); the
    `make usb` byte-identity check is mandatory, but physical USB boot and
    physical hardware are untested; TCG is the default; GDB stub loopback-only
    by default.
- Repository URL: `https://github.com/dustin04x/onyx-os`. License: MIT; vendored
  Limine retains BSD-2-Clause.

### Visual system

- Palette: ivory `#F5F4EF` canvas, slightly lighter `#FAF9F5` cards, ink
  `#1F1E1D`, muted ink `#6B6862`, hairline `#D8D4CB`, terracotta `#D97757` as
  the single accent, plus tiny semantic greens/reds/sparingly for states. Dark
  terminal/editor panels use deep warm charcoal `#1A1918` / `#141413`.
- Typography: Inter or Inter Display for headlines and body; Noto Serif or a
  restrained serif for the hero title contrast if available; JetBrains Mono /
  Fira Code for code, addresses, labels, terminal. Use tabular numerals for
  addresses/counters. Generous type scale: hero 110–140px, section titles
  64–82px, body 28–34px, captions 18–22px.
- Layout grid: 12-column editorial grid, consistent 96px side margins, small
  mono kicker labels (`01 / BIG PICTURE`), thin top rule with the project wordmark
  `BAREMETAL: ONYX` on the left and a scene counter/timestamp-progress line on the
  right. Subtle dot grid or faint paper grain; never busy.
- Motion grammar: Remotion frame-driven animation only (`useCurrentFrame`,
  `interpolate`, `spring`, `Sequence`, `TransitionSeries`). No CSS transitions
  or keyframe animations. Use masked line reveals for headlines, short spring
  settles for cards, `pathLength` drawing for connectors/arrows, count-ups for
  numeric facts, packet pills that travel along wires for RSP, and gentle
  4–8% zooms/pan emphasis on real terminal footage. Scene transitions should be
  minimal: soft paper wipe/dip or a clean 12–18 frame fade/slide inside the same
  paper world; avoid flashy 3D, particles, glitch, or stock-photo filler.
- Keep every frame readable like a thumbnail: one dominant idea per scene, big
  headings, strong contrast, nothing cramped.

### Scene plan (exactly 9600 frames / 5:20 at 30 fps; adapt pacing inside each scene)

Frame ranges: 0–420, 420–1320, 1320–2520, 2520–3720, 3720–4860, 4860–5820,
5820–7440, 7440–8400, 8400–8940, 8940–9600.

1. **Cold open / title (0:00–0:14 · frames 0–420)** — Warm ivory screen. `BAREMETAL: ONYX`
   assembles with restrained letter/line reveal; small mono subtitle:
   "A tiny x86-64 kernel. A debugger that tells the truth." Faint animated
   address/register digits drift in the margin and settle into a hairline rule.
   Quick hint of the three pillars: `kernel`, `QEMU`, `debugger`.

2. **The big picture (0:14–0:44 · frames 420–1320)** — Two-column system map: dark QEMU guest
   card (higher-half kernel + ring-3 init + read-only VFS, Limine boot) on the
   left, host Textual debugger card on the right, joined by a hairline loopback
   wire labelled `127.0.0.1:1234 · raw RSP`. Animate the wire drawing, then
   animate tiny packets (`g`, `m`, `P`, `Z2`, `s`, `c`) travelling both ways.
   Callout: "no GDB subprocess — the Python client speaks RSP directly."

3. **Inside the guest (0:44–1:24 · frames 1320–2520)** — Animated layered stack diagram: Limine →
   higher-half entry `0xffffffff80000000` → GDT/TSS/IDT → 4-level paging + page
   allocator → 8259 PIC / 100 Hz PIT → ring-3 init at `0x400000` with int `0x80`
   syscalls → read-only VFS. Use clean stacked cards/rings; highlight one layer
   at a time as short captions appear. Include an honest footer:
   "single vCPU · one init process · polled serial · deterministic workload loop."

4. **Build pipeline with real footage (1:24–2:04 · frames 2520–3720)** — Left: animated pipeline
   diagram (`kernel/src + linker` → `build/kernel.elf`; `user/src + user.ld` →
   `build/user.elf`; plus Limine + `/hello.txt` → `xorriso` → `build/onyx.iso`);
   Right or below: real VHS MP4 clip (~6.6s) of `make clean && make iso` running in a
   styled terminal window, gently zoomed/panned with callouts pointing at build
   lines. Show `make usb` as a small validated byte-identical-copy branch; its
   byte-identity check is mandatory in `make verify`, but physical USB boot is
   untested.

5. **Booting the real kernel (2:04–2:42 · frames 3720–4860)** — Real VHS footage
   (~12.3s) of `make run-serial`: QEMU runs under `timeout`, writing
   `build/logs/serial.log`, and the captured log is printed after the bounded
   run (it is not a live stream). Overlay an animated checklist that ticks in
   sync with the real markers as the printed log appears: `serial boot OK`,
   `Paging enabled`, `timer IRQ ok`, `VFS files`,
   `ring3: init complete, status=42`, `workload started`. Keep the terminal
   highly legible; highlight lines as they print. Short caption: "The kernel
   loops forever — the bounded run times out, and timeout is expected."

6. **How the debugger talks (2:42–3:14 · frames 4860–5820)** — Focused data-flow diagram:
   Textual panels → controller → target → RSP codec ⇒ TCP loopback ⇒ QEMU GDB
   stub ⇒ running kernel, with ELF symbols/DWARF/Capstone feeding analysis. A
   travelling packet inspector card shows a few real protocol examples
   (`qSupported`, `g`, `m`, `P`, `Z2`, `s`, `c`, `0x03`) and the verification
   rule: "`P` register writes are read back with a fresh `g`; unsigned values are
   never invented."

7. **Live debugging, for real (3:14–4:08 · frames 5820–7440)** — Real VHS MP4
   (~19.8s) of `make debug` in the dark seven-panel TUI, framed inside a clean
   ivory editorial layout with callouts and subtle zoom emphasis. Show the real
   actions in sequence as captured: the TUI attaches and stops at the current
   RIP in the workload loop (commonly `test_function` or `workload_loop`; do
   not guarantee which); `m` then `workload_loop` changes only the memory panel
   view (not the disassembly cursor); `t` toggles an 8-byte hardware write
   watchpoint at the disassembly cursor (the footage shows it armed, never a hit);
   single-step twice (`s`, `s`); continue (`c`); pause (`p`); quit (`q`), after
   which `run_debug.sh`'s trap kills QEMU. Callouts name the panels and the real
   keys: `m`, `t`, `s`, `c`, `p`, `q`; if panel number keys are shown, use the
   real mapping: `1` disassembly, `2` CFG, `3` registers, `4` symbols,
   `5` memory, `6` variables, `7` watchpoints. Include a small legend that
   stale/running data is dimmed and labelled STALE — "the UI never pretends old
   values are live."

8. **Verification and CI (4:08–4:40 · frames 7440–8400)** — Animated horizontal
   pipeline of `make verify` (which requires `.venv/bin/python` and starts its
   build from `make clean`): preflight → clean build (`make clean`) → serial
   markers → mandatory USB byte-match → optional KVM/UEFI (skipped with reason
   when unavailable) → `#UD`/`#GP` selftests → 263 unit → 11 real-QEMU
   integration → git hygiene → no lingering QEMU → PASS. Show a small "CI under
   TCG · ubuntu-latest · Python 3.12 · logs on failure" badge. A compact side
   card tells the baseline-ISA story: CI's x86-64-v3 GCC emitted BMI2 `shrx` →
   `#UD` vector 6 on QEMU TCG → fixed by `-march=x86-64 -mtune=generic` and
   `-fcf-protection=none`.

9. **Scope and honesty (4:40–4:58 · frames 8400–8940)** — Calm two-column "What this is / What it
   is not" card. Left: real paging, ring-3, syscalls, VFS, RSP debugger, real
   QEMU tests. Right: one address space, no scheduler/preemption/SMP,
   networking, writable disks, graphics, interrupt-driven I/O; physical USB boot
   and physical hardware untested; KVM/UEFI optional in `make verify`; USB
   byte-identity check mandatory. A thin line: "Everything shown is measured, not
   mocked."

10. **Outro / run it yourself (4:58–5:20 · frames 8940–9600)** — Ivory end card with the real
    command strip: `make iso`, `make run-serial`, `make debug`, `make verify`.
    Repository URL, MIT license, Limine attribution nod, and a quiet
    `BAREMETAL: ONYX` sign-off. Fade the dot grid to clean ivory.

### Production approach

- Use **parallel subagents** where useful: one for final scene copy/storyboard,
  one for factual audit against the repo, one for independent QA of rendered
  stills/timing. Do not let subagents fake footage or leave stray QEMU processes.
- Capture real footage first (VHS → MP4 in `video-assets/`, copied to
  `video/public/assets/`), then build the Remotion composition from reusable
  scene components and a shared design-token/theme module. Document the
  regenerate/copy commands in `docs/video/README.md`.
- Use local fonts (Inter, Noto Serif, Fira Code/JetBrains Mono) with
  `@remotion/fonts` or `staticFile`, not remote network fonts at render time.
- Render stills at representative frames for every scene before the full render
  and inspect them for overflow, contrast, and legibility. Re-render after fixes.
- Confirm with `ffprobe`:
  - 1920×1080, 30 fps, H.264, yuv420p
  - duration ~5:15–5:30
  - **no audio streams**
- Ensure the final render has no lingering `qemu-system-x86_64` process.

### Quality bar

It should feel like a crafted mini-documentary you would be proud to publish on
YouTube: every scene readable at a glance, animations purposeful and smooth,
diagrams accurate, real footage crisp and colorful, typography beautiful, motion
consistent from first frame to last. No filler, no fabricated data, no sloppy
text overflow, no busy transitions, no audio, no SRT.
