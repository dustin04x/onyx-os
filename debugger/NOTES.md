# Debugger notes — user libc

- User libc symbols (`printf`, `malloc`, `free`, `strcmp`, `strlen`) live in
  `user/src/libc.c` and are linked into both `user.elf` and `shell.elf`.
- `malloc` uses a 64 KiB static bump arena; `free` is a no-op. Watchpoints on
  arena addresses remain stable across the single user process.
- Kernel switches CR3 only on process change; hardware watchpoints may become
  stale after a context switch (documented limitation).