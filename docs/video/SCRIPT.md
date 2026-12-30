# BAREMETAL: ONYX — Voiceover & On-Screen Copy Guide

Timings below correspond to the silent render at
`docs/video/onyx-explained.mp4` (1920×1080, 30 fps, 9600 frames = 5:20). The
video carries no audio track and no subtitle files; record the voiceover and
add subtitles separately, keeping captions clear of the lower ~14% of the
frame. Real footage lengths: build ~6.6s, boot ~12.3s, debugger ~19.8s.

Pacing: natural, calm, precise narration at roughly 130–150 words per minute.
On-screen copy is intentionally short — treat it as the visual anchor, not a
transcript of the voiceover.

---

## Scene 1 — Cold Open / Title
**0:00–0:14** (14s · frames 0–420)

**On-screen copy**
- Hero: `BAREMETAL: ONYX`
- Subtitle: `A tiny x86-64 kernel. A debugger that tells the truth.`
- Three touchpoints: `kernel` · `QEMU` · `debugger`

**Voiceover**
This is BAREMETAL: ONYX — a small freestanding x86-64 kernel that boots under
QEMU, paired with a terminal debugger that speaks directly to the running
machine. Every register, instruction, symbol and memory byte you'll see is real
target data. Nothing is simulated, and nothing is invented.

---

## Scene 2 — The Big Picture
**0:14–0:44** (30s · frames 420–1320)

**On-screen copy**
- Left card: `QEMU guest` — `Limine` · `higher-half kernel` · `ring-3 init` · `read-only VFS`
- Right card: `Host debugger` — `Python + Textual`
- Wire label: `127.0.0.1:1234 · raw RSP`
- Packets: `g` `m` `P` `Z2` `s` `c`
- Callout: `No GDB subprocess — the Python client speaks RSP directly.`

**Voiceover**
On the left is the guest: Limine boots the higher-half kernel, which runs a
ring-3 init process over a read-only virtual filesystem. On the right is the
host debugger, written in Python with a Textual interface. They talk over a
loopback wire on port 1234, exchanging raw GDB Remote Serial Protocol packets —
requests like read registers, read memory, write a register, set a watchpoint,
step, and continue. There is no GDB subprocess in the middle; the Python client
speaks the protocol itself, directly to QEMU's built-in GDB stub.

---

## Scene 3 — Inside the Guest
**0:44–1:24** (40s · frames 1320–2520)

**On-screen copy**
- Layer labels (one at a time):
  - `Limine — base revision 6`
  - `Entry 0xffffffff80000000`
  - `Own GDT / TSS / IDT`
  - `4-level paging + page allocator`
  - `2 MiB HHDM pages, capped at 1 GiB`
  - `8259 PIC → vectors 32–47 · 100 Hz PIT`
  - `Ring-3 init at 0x400000 · int 0x80 syscalls`
  - `Read-only VFS: hello.txt`
- Syscalls strip: `write exit ticks yield getpid open read close`
- Footer: `single vCPU · one init process · polled serial · deterministic workload loop`

**Voiceover**
Let's walk down the stack. Limine, base revision six, loads the kernel at its
higher-half entry address, with the image linked into a single read-write-execute
segment. The kernel installs its own GDT, TSS and IDT, then builds four-level page
tables with a simple physical page allocator; the direct map uses two-megabyte
pages and is capped at one gigabyte. An 8259 PIC is remapped to vectors 32
through 47, with a 100 hertz PIT timer. A single ring-3 init ELF loads at
0x400000 and reaches the kernel through an `int 0x80` gate, with eight syscalls
backed by a read-only VFS. Interrupts stay on for the timer self-check and ring-3
`yield`, then go quiet before the permanent workload loop so debugging stays
deterministic.

---

## Scene 4 — Build Pipeline
**1:24–2:04** (40s · frames 2520–3720)

**On-screen copy**
- `kernel/src + kernel/linker.ld → build/kernel.elf`
- `user/src + user/user.ld → build/user.elf`
- `Limine + hello.txt → xorriso → build/onyx.iso`
- `make usb → build/onyx-usb.img (byte-identical validated copy)`
- Terminal caption: `make clean && make iso` (real footage, ~6.6s)
- Tag: `hybrid BIOS + UEFI ISO`

**Voiceover**
The build is deliberately plain. Kernel sources and a linker script become
`kernel.elf`, linked for the higher half. The ring-3 init program and its linker
script become `user.elf`, sitting at 0x400000. Those two ELFs, the Limine files
and `hello.txt` are packaged by `xorriso` into a single hybrid BIOS and UEFI ISO
that boots either way. `make usb` is a separate validated target that produces
a byte-identical raw copy and never writes to a device; its byte-identity check
is mandatory in `make verify`, though physical USB boot is untested. No NASM, no
external bootloader install, and no libc inside the kernel.

---

## Scene 5 — Booting the Real Kernel
**2:04–2:42** (38s · frames 3720–4860)

**On-screen copy**
- Terminal caption: `make run-serial` (real footage, ~12.3s)
- Caption: `QEMU runs under timeout → build/logs/serial.log → log printed after the bounded run`
- Checklist (ticks as the printed log appears):
  - `serial boot OK`
  - `Paging enabled`
  - `timer IRQ ok`
  - `VFS files`
  - `ring3: init complete, status=42`
  - `workload started`
- Note: `The kernel loops forever — timeout is expected.`

**Voiceover**
This is the real serial log from QEMU. `make run-serial` runs QEMU under a
bounded timeout, writing serial output to `build/logs/serial.log`, then prints
the captured log after the run ends; it is not a live stream. In that log,
Limine hands control to the kernel and prints `serial boot OK`. Paging comes up,
the 100 hertz timer fires, and the VFS lists its files. Ring-3 init runs,
finishes, and exits with status 42. Finally, the kernel enters `workload_loop`.
That loop never ends by design, so the run is bounded by a timeout rather than
a shutdown — the timeout is the expected outcome, not an error.

---

## Scene 6 — How the Debugger Talks
**2:42–3:14** (32s · frames 4860–5820)

**On-screen copy**
- Flow labels: `Textual panels → controller → target → RSP codec ⇄ TCP loopback ⇄ QEMU GDB stub ⇄ kernel`
- Analysis inputs: `ELF symbols · DWARF · Capstone`
- Packet inspector: `qSupported g m P Z2 s c 0x03`
- Rule: `P register writes are verified with a fresh g readback.`
- Rule: `Unsigned values are never invented.`

**Voiceover**
Inside the debugger, seven Textual panels feed a controller, which talks to a
target layer — memory, breakpoints, watchpoints — and then to an RSP codec that
speaks over TCP to QEMU's built-in GDB stub. Kernel symbols, DWARF variable data
and Capstone disassembly come from the real ELF and the live target. The
protocol is plain text: query supported features, read registers, read memory,
write a register, set a watchpoint, step, continue, or send a raw interrupt byte
to pause. Register writes are never trusted blindly — after a `P` write, the
debugger reads registers back with a fresh `g` and shows the verified value.

---

## Scene 7 — Live Debugging, For Real
**3:14–4:08** (54s · frames 5820–7440)

**On-screen copy**
- Terminal caption: `make debug` (real footage, ~19.8s)
- Panel list: `DISASSEMBLY · CONTROL FLOW · REGISTERS · VARIABLES · WATCHPOINTS · SYMBOLS · MEMORY`
- Key hints: `m` memory view · `t` 8-byte write watchpoint at cursor · `s` step · `c` continue · `p` pause · `q` quit
- Callout: `m workload_loop changes the memory panel view only; the disassembly cursor stays put.`
- Callout: `t toggles an 8-byte hardware write watchpoint at the disassembly cursor (shown armed, not hit).`
- Legend: `Dimmed / STALE = not live data`
- Callout: `The UI never pretends old values are live.`
- Callout: `q exits the debugger; run_debug.sh's trap kills QEMU.`

**Voiceover**
Now the real thing: `make debug` boots QEMU, waits for `workload started`, and
opens the seven-panel Textual interface. The debugger attaches and stops at the
current RIP in the workload loop — commonly `test_function` or `workload_loop` —
with disassembly, control-flow graph, registers, DWARF variables, watchpoints,
symbols and memory all read from the target. Pressing `m` and entering
`workload_loop` changes only the memory panel view; the disassembly cursor
stays where it was. Pressing `t` toggles an eight-byte hardware write watchpoint
at the disassembly cursor — the footage shows it armed, not triggered. Two `s`
presses single-step, `c` continues, and `p` pauses. While the target runs, data
is dimmed and explicitly marked stale, so the interface never pretends old
values are live. Finally `q` exits the debugger, and the `run_debug.sh` trap
kills QEMU.

---

## Scene 8 — Verification and CI
**4:08–4:40** (32s · frames 7440–8400)

**On-screen copy**
- Note: `make verify requires .venv/bin/python and starts from make clean`
- Pipeline: `preflight → make clean → clean build → serial markers → mandatory USB byte-match → optional KVM/UEFI → #UD/#GP selftests → 263 unit → 11 real-QEMU integration → git hygiene → no lingering QEMU → PASS`
- Badge: `CI under TCG · ubuntu-latest · Python 3.12 · logs on failure`
- Side card: `Baseline ISA lesson`
  - `CI's x86-64-v3 GCC emitted BMI2 shrx`
  - `→ #UD, vector 6, on QEMU TCG`
  - `Fix: -march=x86-64 -mtune=generic`
  - `+ -fcf-protection=none`

**Voiceover**
`make verify` requires `.venv/bin/python`, starts its build from `make clean`,
and runs the whole chain: preflight checks, a clean build, serial markers, the
mandatory USB byte-identity check, optional KVM and UEFI smoke runs — skipped
with a reason when unavailable — `#UD` and `#GP` exception selftests, 263 unit
tests, and 11 real-QEMU integration tests, then verifies repository hygiene and
that no QEMU process is left behind. CI runs the same suite under TCG on
`ubuntu-latest` with Python 3.12. One honest lesson from the build: CI's
x86-64-v3 GCC emitted a BMI2 `shrx` instruction on QEMU's baseline CPU, raising
`#UD`. Pinning the baseline ISA and disabling CET fixed it cleanly.

---

## Scene 9 — Scope and Honesty
**4:40–4:58** (18s · frames 8400–8940)

**On-screen copy**
- Left: `What this is` — `real paging · ring-3 · int 0x80 syscalls · read-only VFS · direct RSP debugger · real-QEMU tests`
- Right: `What it is not` — `no scheduler/preemption · no SMP · no networking · no writable disks · no graphics or interrupt-driven I/O · KVM/UEFI optional · physical USB boot/hardware untested`
- Line: `Everything shown is measured, not mocked.`

**Voiceover**
It's worth being clear about scope. This is one vCPU, one address space, and one
init process. There is no scheduler or preemption, no SMP, no networking, no
writable filesystem, no graphics mode, and no interrupt-driven I/O. KVM and UEFI
are optional in `make verify`, the USB byte-identity check is mandatory, and
physical USB boot and hardware are untested. Everything you saw was measured on
a real target, not mocked.

---

## Scene 10 — Outro / Run It Yourself
**4:58–5:20** (22s · frames 8940–9600)

**On-screen copy**
- Commands:
  - `make iso`
  - `make run-serial`
  - `make debug`
  - `make verify`
- `github.com/dustin04x/onyx-os`
- `MIT license · Limine retains BSD-2-Clause`
- Sign-off: `BAREMETAL: ONYX`

**Voiceover**
If you want to try it, the whole project is four commands: `make iso` builds the
image, `make run-serial` runs QEMU under a timeout and checks the captured log,
`make debug` launches the TUI, and `make verify` runs the full suite. The source
is on GitHub at dustin04x slash onyx-os, MIT licensed, with vendored Limine
under its original BSD-2-Clause license. Thanks for watching.

---

### Production notes

- Total runtime: 5:20 (9600 frames at 30 fps). Scene durations match the
  10-scene planned composition in `PROMPT.md`: frames 0–420, 420–1320,
  1320–2520, 2520–3720, 3720–4860, 4860–5820, 5820–7440, 7440–8400, 8400–8940,
  8940–9600.
- Real footage lengths: build ~6.6s (`make clean && make iso`), boot ~12.3s
  (`make run-serial` showing the log printed after the bounded timeout run),
  debugger ~19.8s (`make debug`, attach, `m` + `workload_loop`, `t`, `s`, `s`,
  `c`, `p`, `q`).
- Voiceover length is a guide (~130–150 wpm); pause where the visuals need a
  beat, especially on the checklist ticks in Scene 5 and the key presses in
  Scene 7.
- TUI panel number keys (if mentioned anywhere): `1` disassembly, `2` CFG,
  `3` registers, `4` symbols, `5` memory, `6` variables, `7` watchpoints. The
  recorded footage itself uses `m`, `t`, `s`, `c`, `p`, `q`.
- Verified against the repo at time of writing: 263 unit tests and 11
  integration tests collected; Limine base revision 6; entry address;
  syscall list; PIC vectors; 100 Hz PIT; `127.0.0.1:1234` raw RSP; build flags
  `-march=x86-64 -mtune=generic` and `-fcf-protection=none`; `make verify`
  requires `.venv/bin/python`, starts with `make clean`, runs the mandatory USB
  byte-identity check, and treats KVM/UEFI as optional.
