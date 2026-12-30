"""Async debugger controller: serializes target operations and builds UI snapshots.

The controller is the only place that talks to :class:`target.Target`. Widgets
receive immutable :class:`view.UiSnapshot` values and call controller methods.
Every value placed into a snapshot is read from the live target or the kernel
ELF symbol table; nothing is synthesized.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

from .cfg import CFG, Edge, build_cfg_from_bytes
from .disasm import DisasmView as RawDisasmView
from .disasm import build_disasm_view
from .dwarf import DwarfError, DwarfInfo
from .errors import SourceError
from .registers import RegisterError, RegisterSet
from .remote import RemoteError
from .rsp import RSPError, StopReply
from .source import LineTable, SourceLoader
from .symbols import SymbolTable, SymbolTableError
from .target import (
    Target,
    TargetError,
    TargetState,
    normalize_watchpoint_kind,
)
from .unwind import CfiUnwinder, FramePointerUnwinder
from .view import (
    CfgBlockView,
    CfgEdgeView,
    CfgView,
    DebuggerState,
    DisasmLine,
    DisasmView,
    MemoryView,
    ObjectSymbol,
    RegisterRow,
    SnapshotListener,
    SourceLocation,
    StackFrame,
    SymbolRow,
    UiSnapshot,
    VariableRow,
    WatchpointRow,
)

# Memory panel: bytes read for the default stack view or a user request.
MEMORY_READ_BYTES = 256
# Disassembly without a containing symbol: bytes read at the requested address.
DISASM_FALLBACK_BYTES = 64
# Guard against absurd symbol sizes (never read unbounded target memory).
MAX_SYMBOL_DECODE_BYTES = 1 << 16
# Bound per-object global reads; oversized objects are truncated and reported.
MAX_OBJECT_READ_BYTES = 4096

# Registers shown in the registers panel, in this priority order. Only names
# present in the target's own register layout are displayed.
_DISPLAY_REGISTERS = (
    "rax",
    "rbx",
    "rcx",
    "rdx",
    "rsi",
    "rdi",
    "rbp",
    "rsp",
    "r8",
    "r9",
    "r10",
    "r11",
    "r12",
    "r13",
    "r14",
    "r15",
    "rip",
    "eflags",
    "rflags",
    "cs",
    "ss",
    "ds",
    "es",
    "fs",
    "gs",
    "fs_base",
    "gs_base",
    "k_gs_base",
    "cr0",
    "cr2",
    "cr3",
    "cr4",
    "efer",
)


class Controller:
    """Debugger state machine and snapshot builder implementing ControllerProtocol."""

    def __init__(
        self,
        kernel: str,
        host: str = "127.0.0.1",
        port: int = 1234,
        *,
        timeout: float = 3.0,
    ) -> None:
        self._kernel_path = str(kernel)
        self._host = host
        self._port = int(port)
        self._timeout = timeout

        self._listener: SnapshotListener | None = None
        self._snapshot = UiSnapshot(state=DebuggerState.DISCONNECTED, status="not connected")
        self._target: Target | None = None
        self._stop_reply: StopReply | None = None
        self._cursor: int | None = None
        self._memory_request: str | None = None
        self._initial_stop = False
        self._op_lock = asyncio.Lock()
        self._run_task: asyncio.Task[None] | None = None

        self._symbols: SymbolTable | None = None
        self._symbols_error: str | None = None
        try:
            self._symbols = SymbolTable.from_elf(self._kernel_path)
        except (OSError, SymbolTableError) as exc:
            self._symbols_error = f"cannot load kernel symbols from {self._kernel_path}: {exc}"

        self._dwarf: DwarfInfo | None = None
        self._dwarf_error: str | None = None
        try:
            self._dwarf = DwarfInfo.from_elf(self._kernel_path)
        except (OSError, DwarfError) as exc:
            self._dwarf_error = f"cannot load DWARF from {self._kernel_path}: {exc}"

        self._line_table: LineTable | None = None
        self._line_table_error: str | None = None
        try:
            self._line_table = LineTable.from_elf(self._kernel_path)
        except (OSError, SourceError) as exc:
            self._line_table_error = f"cannot load DWARF line table from {self._kernel_path}: {exc}"

        # Source files live alongside the kernel sources under the repo root
        # (the parent of the directory holding the kernel ELF). Absolute DWARF
        # paths resolve against this root via SourceLoader.
        self._source_loader: SourceLoader | None = None
        self._source_loader_error: str | None = None
        try:
            source_root = Path(self._kernel_path).resolve().parent.parent
            self._source_loader = SourceLoader(source_root)
        except (OSError, ValueError) as exc:
            self._source_loader_error = (
                f"cannot create source loader for {self._kernel_path}: {exc}"
            )

    # ------------------------------------------------------------------
    # Protocol surface
    # ------------------------------------------------------------------

    @property
    def snapshot(self) -> UiSnapshot:
        return self._snapshot

    def set_listener(self, listener: SnapshotListener | None) -> None:
        self._listener = listener

    async def connect(self) -> None:
        async with self._op_lock:
            await self._detach_locked()
            self._cursor = None
            self._memory_request = None
            self._stop_reply = None
            self._initial_stop = False

            if self._symbols is None:
                self._set_snapshot(
                    UiSnapshot(
                        state=DebuggerState.ERROR,
                        status="cannot connect",
                        error=self._symbols_error or "kernel symbols unavailable",
                    )
                )
            else:
                self._set_snapshot(
                    UiSnapshot(
                        state=DebuggerState.CONNECTING,
                        status=f"connecting to {self._host}:{self._port}",
                    )
                )
                try:
                    target = await Target.connect(self._host, self._port, timeout=self._timeout)
                except (TargetError, RemoteError, RSPError, OSError) as exc:
                    self._set_snapshot(
                        UiSnapshot(
                            state=DebuggerState.ERROR,
                            status="connection failed",
                            error=str(exc),
                        )
                    )
                else:
                    await self._adopt_target_locked(target)
        await self._reap_run_task()

    async def reconnect(self) -> None:
        await self.connect()

    async def disconnect(self) -> None:
        async with self._op_lock:
            await self._detach_locked()
        await self._reap_run_task()

    async def continue_(self) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        # Serialize the STOPPED -> RUNNING transition with step/breakpoint/
        # disconnect work. Without the lock, a continue requested while a step
        # is awaiting the target could start a second concurrent target
        # request and corrupt the state machine.
        async with self._op_lock:
            if self._snapshot.state is not DebuggerState.STOPPED:
                return
            if self._run_task is not None and not self._run_task.done():
                return
            target = self._target
            if target is None:
                return
            self._set_snapshot(
                replace(
                    self._snapshot,
                    state=DebuggerState.RUNNING,
                    status="running",
                    error=None,
                    stale=True,
                )
            )
            self._run_task = asyncio.create_task(self._run_continue(target))

    async def pause(self) -> None:
        task: asyncio.Task[None] | None = None
        async with self._op_lock:
            if self._snapshot.state is not DebuggerState.RUNNING:
                return
            target = self._target
            if target is None:
                return
            try:
                await target.pause()
            except (TargetError, RemoteError, RSPError) as exc:
                if self._target is target and self._snapshot.state is DebuggerState.RUNNING:
                    self._set_snapshot(
                        UiSnapshot(
                            state=DebuggerState.ERROR,
                            status="pause failed",
                            error=str(exc),
                        )
                    )
                return
            task = self._run_task
        # The run task acquires _op_lock to publish its stop snapshot, so it
        # must be reaped after releasing the lock.
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)

    async def step(self) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                reply = await target.step()
            except (TargetError, RemoteError, RSPError) as exc:
                self._set_snapshot(
                    UiSnapshot(
                        state=DebuggerState.ERROR,
                        status="step failed",
                        error=str(exc),
                    )
                )
                return
            await self._after_stop_locked(target, reply)

    async def toggle_breakpoint(self, address: int) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                if address in target.breakpoints:
                    await target.remove_breakpoint(address)
                else:
                    await target.add_breakpoint(address)
            except (TargetError, ValueError, RemoteError, RSPError, OSError) as exc:
                self._set_snapshot(_with_status(self._snapshot, f"breakpoint update failed: {exc}"))
                return
            await self._refresh_stopped_locked(target)

    async def select_address(self, address: int) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                parsed = _parse_address_value(address, "address")
            except ValueError as exc:
                self._set_snapshot(_with_status(self._snapshot, f"address selection failed: {exc}"))
                return
            self._cursor = parsed
            await self._refresh_stopped_locked(target)

    async def return_to_rip(self) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            self._cursor = None
            await self._refresh_stopped_locked(target)

    async def set_memory_address(self, text: str) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            self._memory_request = text
            await self._refresh_stopped_locked(target)

    async def write_memory(self, address: int | str, data: bytes | str) -> None:
        """Write bytes to target memory and surface success or a clear error."""
        async with self._op_lock:
            await self._write_memory_locked(address, data)

    async def _write_memory_locked(self, address: int | str, data: bytes | str) -> None:
        target = self._target
        if target is None or self._snapshot.state is not DebuggerState.STOPPED:
            return
        try:
            resolved = _resolve_write_address(address, self._symbols)
            payload = _parse_memory_data(data)
            if not hasattr(target, "write_memory"):
                raise TargetError("target does not support memory writes")
            await target.write_memory(resolved, payload)
        except (
            TargetError,
            ValueError,
            RegisterError,
            RemoteError,
            RSPError,
            OSError,
        ) as exc:
            self._set_snapshot(_with_status(self._snapshot, f"memory write failed: {exc}"))
            return
        self._memory_request = f"0x{resolved:x}"
        await self._refresh_stopped_locked(
            target,
            status=f"wrote {len(payload)} bytes at 0x{resolved:x}",
        )

    async def write_memory_text(self, text: str) -> None:
        """Parse ``<address-or-symbol> <hex bytes>`` from the UI."""
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                parts = str(text).strip().split(None, 1)
                if len(parts) != 2:
                    raise ValueError("memory write input must be: <address-or-symbol> <hex bytes>")
                address_text, data_text = parts
                resolved = _resolve_write_address(address_text, self._symbols)
                payload = _parse_memory_data(data_text)
            except ValueError as exc:
                self._set_snapshot(_with_status(self._snapshot, f"memory write failed: {exc}"))
                return
            await self._write_memory_locked(resolved, payload)

    async def write_register(self, name: str, value: int | str) -> None:
        """Write one target register and refresh from the target readback."""
        async with self._op_lock:
            await self._write_register_locked(name, value)

    async def _write_register_locked(self, name: str, value: int | str) -> None:
        target = self._target
        if target is None or self._snapshot.state is not DebuggerState.STOPPED:
            return
        try:
            if not isinstance(name, str) or not name:
                raise ValueError("register name must be a non-empty string")
            name = _resolve_register_name(target, name)
            parsed = _parse_register_value(value)
            if not hasattr(target, "write_register"):
                raise TargetError("target does not support register writes")
            await target.write_register(name, parsed)
        except (
            TargetError,
            ValueError,
            RegisterError,
            RemoteError,
            RSPError,
            OSError,
        ) as exc:
            self._set_snapshot(_with_status(self._snapshot, f"register write failed: {exc}"))
            return
        await self._refresh_stopped_locked(target, status=f"wrote register {name} = 0x{parsed:x}")

    async def write_register_text(self, text: str) -> None:
        """Parse ``<register>=<value>`` from the UI."""
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                cleaned = str(text).strip()
                if "=" in cleaned:
                    name, value_text = cleaned.split("=", 1)
                else:
                    parts = cleaned.split(None, 1)
                    if len(parts) != 2:
                        raise ValueError("register write input must be: <register>=<value>")
                    name, value_text = parts
                name = name.strip()
                value_text = value_text.strip()
                if not name or not value_text:
                    raise ValueError("register write input must include name and value")
                parsed = _parse_register_value(value_text)
            except ValueError as exc:
                self._set_snapshot(_with_status(self._snapshot, f"register write failed: {exc}"))
                return
            await self._write_register_locked(name, parsed)

    async def add_watchpoint(self, address: int, kind: str = "write", length: int = 8) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                address, normalized, length = _validate_watchpoint(address, kind, length)
                if not hasattr(target, "add_watchpoint"):
                    raise TargetError("target does not support watchpoints")
                await target.add_watchpoint(address, normalized, length)
            except (
                TargetError,
                ValueError,
                RegisterError,
                RemoteError,
                RSPError,
                OSError,
            ) as exc:
                self._set_snapshot(_with_status(self._snapshot, f"watchpoint update failed: {exc}"))
                return
            await self._refresh_stopped_locked(
                target,
                status=(f"watchpoint set: {normalized} at 0x{address:x} " f"({length} bytes)"),
            )

    async def remove_watchpoint(self, address: int, kind: str = "write") -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                address, normalized, _ = _validate_watchpoint(address, kind, length=None)
                if not hasattr(target, "remove_watchpoint"):
                    raise TargetError("target does not support watchpoints")
                await target.remove_watchpoint(address, normalized)
            except (
                TargetError,
                ValueError,
                RegisterError,
                RemoteError,
                RSPError,
                OSError,
            ) as exc:
                self._set_snapshot(_with_status(self._snapshot, f"watchpoint update failed: {exc}"))
                return
            await self._refresh_stopped_locked(
                target,
                status=f"watchpoint removed: {normalized} at 0x{address:x}",
            )

    async def toggle_watchpoint(self, address: int, kind: str = "write", length: int = 8) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            try:
                address, normalized, length = _validate_watchpoint(address, kind, length)
                existing = getattr(target, "watchpoints", ())
                active = any(wp.address == address and wp.kind == normalized for wp in existing)
                if active:
                    if not hasattr(target, "remove_watchpoint"):
                        raise TargetError("target does not support watchpoints")
                    await target.remove_watchpoint(address, normalized)
                    status = f"watchpoint removed: {normalized} at 0x{address:x}"
                else:
                    if not hasattr(target, "add_watchpoint"):
                        raise TargetError("target does not support watchpoints")
                    await target.add_watchpoint(address, normalized, length)
                    status = f"watchpoint set: {normalized} at 0x{address:x} " f"({length} bytes)"
            except (
                TargetError,
                ValueError,
                RegisterError,
                RemoteError,
                RSPError,
                OSError,
            ) as exc:
                self._set_snapshot(_with_status(self._snapshot, f"watchpoint update failed: {exc}"))
                return
            await self._refresh_stopped_locked(target, status=status)

    async def shutdown(self) -> None:
        await self.disconnect()
        self._listener = None

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _set_snapshot(self, snapshot: UiSnapshot) -> None:
        self._snapshot = snapshot
        listener = self._listener
        if listener is not None:
            listener(snapshot)

    async def _reap_run_task(self) -> None:
        task = self._run_task
        self._run_task = None
        if task is not None and not task.done():
            await asyncio.gather(task, return_exceptions=True)

    async def _adopt_target_locked(self, target: Target) -> None:
        self._target = target
        reply = target.stop_reply
        if target.state is TargetState.EXITED or (
            reply is not None and reply.reason in ("exited", "terminated")
        ):
            self._stop_reply = reply
            self._set_snapshot(
                UiSnapshot(
                    state=DebuggerState.ERROR,
                    status="target exited",
                    error=_stop_status(reply, None, initial=False),
                )
            )
            return
        self._stop_reply = reply
        self._initial_stop = True
        try:
            snapshot = await self._build_stopped_snapshot(target, reply, initial=True)
        except (TargetError, RegisterError, RemoteError, RSPError, OSError, ValueError) as exc:
            self._set_snapshot(
                UiSnapshot(
                    state=DebuggerState.ERROR,
                    status="snapshot refresh failed",
                    error=str(exc),
                    stale=True,
                )
            )
            return
        self._set_snapshot(snapshot)

    async def _detach_locked(self) -> None:
        target = self._target
        self._target = None
        if target is not None:
            try:
                await target.detach()
            except (TargetError, RemoteError, RSPError):
                # Cleanup must be safe after a dropped connection; the target is
                # already unreachable and the session is discarded below.
                pass
        self._cursor = None
        self._memory_request = None
        self._stop_reply = None
        self._initial_stop = False
        self._set_snapshot(UiSnapshot(state=DebuggerState.DISCONNECTED, status="disconnected"))

    async def _run_continue(self, target: Target) -> None:
        try:
            reply = await target.continue_()
        except (TargetError, RemoteError, RSPError, OSError) as exc:
            if self._target is target:
                self._set_snapshot(
                    UiSnapshot(
                        state=DebuggerState.ERROR,
                        status="continue failed",
                        error=str(exc),
                    )
                )
            return
        async with self._op_lock:
            if self._target is not target:
                return
            try:
                await self._after_stop_locked(target, reply)
            except (TargetError, RegisterError, RemoteError, RSPError, OSError, ValueError) as exc:
                if self._target is target:
                    self._set_snapshot(
                        UiSnapshot(
                            state=DebuggerState.ERROR,
                            status="snapshot refresh failed",
                            error=str(exc),
                            stale=True,
                        )
                    )

    async def _refresh_stopped_locked(self, target: Target, *, status: str | None = None) -> None:
        try:
            snapshot = await self._build_stopped_snapshot(
                target, self._stop_reply, initial=self._initial_stop
            )
        except (TargetError, RegisterError, RemoteError, RSPError, OSError, ValueError) as exc:
            self._set_snapshot(
                UiSnapshot(
                    state=DebuggerState.ERROR,
                    status="snapshot refresh failed",
                    error=str(exc),
                    stale=True,
                )
            )
            return
        if status is not None:
            snapshot = _with_status(snapshot, status)
        self._set_snapshot(snapshot)

    async def _after_stop_locked(self, target: Target, reply: StopReply) -> None:
        self._stop_reply = reply
        self._initial_stop = False
        if reply.reason in ("exited", "terminated") or target.state is TargetState.EXITED:
            self._set_snapshot(
                UiSnapshot(
                    state=DebuggerState.ERROR,
                    status="target exited",
                    error=_stop_status(reply, None, initial=False),
                )
            )
            return
        snapshot = await self._build_stopped_snapshot(target, reply, initial=False)
        self._set_snapshot(snapshot)

    async def _build_stopped_snapshot(
        self,
        target: Target,
        reply: StopReply | None,
        *,
        initial: bool,
    ) -> UiSnapshot:
        symbols = self._symbols

        register_rows: list[RegisterRow] = []
        registers_error: str | None = None
        rip: int | None = None
        rsp: int | None = None
        regs = target.registers
        if regs is None:
            try:
                regs = await target.refresh_registers()
            except (TargetError, RegisterError) as exc:
                registers_error = str(exc)
                regs = None
        if regs is not None:
            register_rows = [
                RegisterRow(name.upper(), regs[name])
                for name in _visible_register_names(target, regs)
            ]
            try:
                rip = regs.rip
            except RegisterError as exc:
                registers_error = str(exc)
            if "rsp" in regs:
                rsp = regs["rsp"]

        symbols_rows: tuple[SymbolRow, ...] = ()
        if symbols is not None:
            symbols_rows = tuple(SymbolRow(s.name, s.address, s.size) for s in symbols.symbols)

        object_symbol_rows: tuple[ObjectSymbol, ...] = ()
        object_symbols_error: str | None = None
        if symbols is not None:
            entries = list(symbols.object_symbols)
            if entries:
                try:
                    # Bound each object read and batch the requests so a stop
                    # does not issue one unbounded ``m`` packet per global.
                    # Oversized objects are truncated to the bound; a total
                    # read failure is surfaced via object_symbols_error.
                    ranges = [
                        (entry.address, min(entry.size or 8, MAX_OBJECT_READ_BYTES))
                        for entry in entries
                    ]
                    data_by_address = await target.read_memory_batched(ranges)
                    rows: list[ObjectSymbol] = []
                    for entry in entries:
                        data = data_by_address.get(entry.address)
                        if data is None:
                            rows.append(
                                ObjectSymbol(
                                    name=entry.name,
                                    address=entry.address,
                                    size=entry.size,
                                    value=None,
                                    error=f"cannot read {entry.name}: target did not return data",
                                )
                            )
                            continue
                        rows.append(
                            ObjectSymbol(
                                name=entry.name,
                                address=entry.address,
                                size=entry.size,
                                value=data.hex(" "),
                                error=None,
                            )
                        )
                    object_symbol_rows = tuple(rows)
                except (TargetError, RemoteError, ValueError, OSError) as exc:
                    object_symbols_error = f"cannot read object symbols: {exc}"

        cursor = self._cursor if self._cursor is not None else rip

        disasm_view: DisasmView | None = None
        if rip is not None and cursor is not None and symbols is not None:
            try:
                disasm_view = await _build_disasm_view(target, symbols, cursor, rip)
            except (TargetError, ValueError) as exc:
                disasm_view = DisasmView(
                    message=f"cannot read target memory at 0x{cursor:x}: {exc}",
                    cursor_address=cursor,
                    rip_address=rip,
                )

        cfg_view: CfgView | None = None
        if rip is not None and symbols is not None:
            cfg_view = await _build_cfg_view(target, symbols, rip)

        memory_view: MemoryView | None = None
        if symbols is not None:
            memory_view = await _build_memory_view(target, symbols, rsp, self._memory_request)

        watchpoint_rows: tuple[WatchpointRow, ...] = ()
        for watchpoint in getattr(target, "watchpoints", ()):
            try:
                watchpoint_rows += (
                    WatchpointRow(
                        address=int(watchpoint.address),
                        kind=str(watchpoint.kind),
                        length=int(watchpoint.length),
                    ),
                )
            except (AttributeError, TypeError, ValueError):
                continue

        variable_rows: tuple[VariableRow, ...] = ()
        variables_error: str | None = None
        dwarf = self._dwarf
        if dwarf is not None and rip is not None and regs is not None:
            try:
                evaluated = await dwarf.inspect_at(rip, regs, target.read_memory)
                variable_rows = tuple(
                    VariableRow(
                        name=item.name,
                        type_name=item.type_name,
                        scope=item.scope,
                        value=item.value,
                        address=item.address,
                        byte_size=item.byte_size,
                        error=item.error,
                    )
                    for item in evaluated
                )
            except (DwarfError, TargetError, ValueError, RemoteError, RSPError) as exc:
                variables_error = f"cannot inspect DWARF variables: {exc}"
        elif self._dwarf_error is not None:
            variables_error = self._dwarf_error

        backtrace: tuple[StackFrame, ...] = ()
        backtrace_error: str | None = None
        if regs is None:
            detail = (
                registers_error
                if registers_error is not None
                else "target registers are unavailable"
            )
            backtrace_error = f"cannot unwind stack: {detail}"
        else:
            try:
                cfi_unwinder = CfiUnwinder(self._dwarf, symbols)
                if cfi_unwinder.capability_probe():
                    unwind = await cfi_unwinder.unwind(regs, target.read_memory)
                    backtrace = unwind.frames
                    backtrace_error = unwind.error
                else:
                    unwind = await FramePointerUnwinder(symbols).unwind(regs, target.read_memory)
                    backtrace = unwind.frames
                    backtrace_error = unwind.error
            except (
                TargetError,
                RegisterError,
                ValueError,
                RemoteError,
                RSPError,
                OSError,
            ) as exc:
                backtrace_error = f"cannot unwind stack: {exc}"

        source: SourceLocation | None = None
        source_error: str | None = None
        if self._line_table is not None:
            if rip is not None:
                try:
                    source = self._line_table.lookup(rip)
                except SourceError as exc:
                    source_error = f"cannot resolve source location: {exc}"
                if source is not None and source.is_available and self._source_loader is not None:
                    try:
                        lines = self._source_loader.load(source.path)
                        source = replace(source, lines=lines)
                    except SourceError as exc:
                        # Contents unavailable is not fatal; keep path:line.
                        source_error = f"cannot read source {source.path}: {exc}"
        elif self._line_table_error is not None:
            source_error = self._line_table_error

        return UiSnapshot(
            state=DebuggerState.STOPPED,
            status=_stop_status(reply, rip, initial=initial),
            registers=tuple(register_rows),
            registers_error=registers_error,
            disasm=disasm_view,
            cfg=cfg_view,
            symbols=symbols_rows,
            memory=memory_view,
            watchpoints=watchpoint_rows,
            variables=variable_rows,
            variables_error=variables_error,
            backtrace=backtrace,
            backtrace_error=backtrace_error,
            source=source,
            source_error=source_error,
            object_symbols=object_symbol_rows,
            object_symbols_error=object_symbols_error,
            error=None,
            stale=False,
        )


def _with_status(snapshot: UiSnapshot, status: str) -> UiSnapshot:
    return replace(snapshot, status=status)


def _visible_register_names(target: Target, regs: RegisterSet) -> tuple[str, ...]:
    layout = target.layout
    source: Iterable[str] = layout.names if layout is not None else tuple(regs)
    wanted = set(_DISPLAY_REGISTERS)
    names = tuple(name for name in source if name in wanted and name in regs)
    if not names:
        names = tuple(regs)
    return names


def _stop_status(reply: StopReply | None, rip: int | None, *, initial: bool) -> str:
    where = f"0x{rip:x}" if rip is not None else "unknown address"
    if reply is None:
        return f"stopped at {where}"
    reason = reply.reason
    if reason == "breakpoint":
        return f"SIGTRAP breakpoint at {where}"
    if reason in ("watchpoint", "rwatchpoint", "awatchpoint"):
        field_name = {
            "watchpoint": "watch",
            "rwatchpoint": "rwatch",
            "awatchpoint": "awatch",
        }[reason]
        raw_address = reply.fields.get(field_name)
        watch_where = where
        if raw_address:
            try:
                watch_where = f"0x{int(raw_address, 16):x}"
            except ValueError:
                watch_where = where
        return f"SIGTRAP {reason} at {watch_where}"
    if reason == "paused":
        return f"paused (SIGINT) at {where}"
    if reason == "exited":
        code = f" code {reply.exit_code}" if reply.exit_code is not None else ""
        return f"target exited{code}"
    if reason == "terminated":
        return "target terminated"
    if reason == "signal":
        if reply.signal == 2:
            return f"paused (SIGINT) at {where}"
        if reply.signal == 5:
            if initial:
                return f"stopped at {where} (attach)"
            return f"SIGTRAP at {where}"
        return f"signal {reply.signal} at {where}"
    return f"{reason} at {where}"


def _originals_in_range(originals: dict[int, bytes], start: int, length: int) -> dict[int, bytes]:
    """Keep only breakpoint originals that lie inside the decoded byte range.

    A target can hold breakpoints in several functions at once; overlays for
    addresses outside the bytes being decoded must not fail the view.
    """
    end = start + length
    return {address: value for address, value in originals.items() if start <= address < end}


async def _build_disasm_view(
    target: Target,
    symbols: SymbolTable,
    cursor: int,
    rip: int,
) -> DisasmView:
    breakpoints = frozenset(target.breakpoints)
    originals = target.original_bytes
    anchor = symbols.containing(cursor)
    if anchor is not None and anchor.size > 0:
        size = min(anchor.size, MAX_SYMBOL_DECODE_BYTES)
        code = await target.read_memory(anchor.address, size)
        raw_view = build_disasm_view(
            code,
            anchor.address,
            cursor,
            symbols,
            originals=_originals_in_range(originals, anchor.address, len(code)),
            breakpoints=breakpoints,
        )
    else:
        code = await target.read_memory(cursor, DISASM_FALLBACK_BYTES)
        raw_view = build_disasm_view(
            code,
            cursor,
            cursor,
            symbols,
            originals=_originals_in_range(originals, cursor, len(code)),
            breakpoints=breakpoints,
        )
    return _to_disasm_view(raw_view, cursor, rip)


def _to_disasm_view(raw_view: RawDisasmView, cursor: int, rip: int) -> DisasmView:
    lines = tuple(
        DisasmLine(
            address=line.instruction.address,
            raw=line.instruction.raw,
            text=line.text,
            is_current=line.instruction.address == rip,
            is_cursor=line.instruction.address == cursor,
            is_breakpoint=line.breakpoint,
        )
        for line in raw_view.lines
    )
    if raw_view.symbol is not None:
        title = f"{raw_view.symbol.name}  0x{raw_view.symbol.address:x}"
    else:
        title = f"0x{cursor:x}"
    return DisasmView(
        lines=lines,
        title=title,
        message=raw_view.note,
        cursor_address=cursor,
        rip_address=rip,
    )


async def _build_cfg_view(target: Target, symbols: SymbolTable, rip: int) -> CfgView:
    symbol = symbols.containing(rip)
    if symbol is None:
        return CfgView(
            function_address=rip,
            message=f"no function symbol contains RIP 0x{rip:x}; CFG unavailable",
            complete=False,
        )
    try:
        size = min(symbol.size, MAX_SYMBOL_DECODE_BYTES)
        code = await target.read_memory(symbol.address, size)
        raw_cfg = build_cfg_from_bytes(
            code,
            symbol,
            originals=_originals_in_range(target.original_bytes, symbol.address, len(code)),
            symbols=symbols,
        )
    except (TargetError, ValueError) as exc:
        return CfgView(
            function_name=symbol.name,
            function_address=symbol.address,
            message=f"cannot read function bytes for {symbol.name}: {exc}",
            complete=False,
        )
    return _to_cfg_view(raw_cfg, rip, symbols)


def _to_cfg_view(raw: CFG, rip: int, symbols: SymbolTable) -> CfgView:
    if not raw.available:
        return CfgView(
            function_name=raw.function_name,
            function_address=raw.function_address,
            message=raw.reason or "CFG unavailable",
            complete=False,
        )
    blocks: list[CfgBlockView] = []
    for block in raw.blocks:
        lines = [ins.text for ins in block.instructions]
        for call in block.calls:
            lines.append(f"; {call.text}")
        terminator = block.terminator
        source = terminator.mnemonic if terminator is not None else None
        edges = tuple(
            CfgEdgeView(
                label=edge.label,
                target_text=_edge_target_text(edge, symbols),
                target_block=edge.target_block,
                kind=edge.kind,
                source=source if edge.kind in ("T", "F") else None,
            )
            for edge in block.edges
        )
        title = f"block {block.id}  0x{block.start:x}-0x{block.end:x}"
        if not block.reachable:
            title += "  (unreachable)"
        blocks.append(
            CfgBlockView(
                id=block.id,
                title=title,
                lines=tuple(lines),
                edges=edges,
                is_current=block.contains(rip),
            )
        )
    message = "; ".join(raw.notes) if raw.notes else None
    return CfgView(
        function_name=raw.function_name,
        function_address=raw.function_address,
        blocks=tuple(blocks),
        message=message,
        complete=raw.complete,
    )


def _edge_target_text(edge: Edge, symbols: SymbolTable) -> str:
    if edge.target_block is not None:
        text = f"block {edge.target_block}"
        if edge.target_address is not None:
            ref = symbols.resolve(edge.target_address)
            if ref is not None:
                text += f" ({ref.label})"
            text += f" @ 0x{edge.target_address:x}"
        return text
    if edge.target_address is not None:
        if edge.kind == "external":
            ref = symbols.resolve(edge.target_address)
            if ref is not None:
                return f"{ref.label} (0x{edge.target_address:x})"
        prefix = {
            "external": "external",
            "invalid": "invalid target",
            "unknown": "unknown",
        }.get(edge.kind, edge.kind)
        return f"{prefix} 0x{edge.target_address:x}"
    return edge.detail or edge.kind


def _resolve_register_name(target: Target, name: str) -> str:
    """Match a user-entered register name to the target's XML casing."""
    layout = getattr(target, "layout", None)
    names = getattr(layout, "names", None)
    if names is None:
        return name
    if name in names:
        return name
    matches = [candidate for candidate in names if candidate.casefold() == name.casefold()]
    if len(matches) == 1:
        return str(matches[0])
    return name


def _parse_register_value(value: int | str) -> int:
    if isinstance(value, bool):
        raise ValueError("register value must be an integer")
    if isinstance(value, int):
        return value
    if not isinstance(value, str):
        raise ValueError("register value must be an integer or numeric text")
    cleaned = value.strip().replace("_", "")
    if not cleaned:
        raise ValueError("register value is empty")
    try:
        if cleaned.lower().startswith(("0x", "+0x", "-0x")):
            return int(cleaned, 16)
        if re.fullmatch(r"[+-]?[0-9]+", cleaned):
            return int(cleaned, 10)
        return int(cleaned, 16)
    except ValueError:
        raise ValueError(f"cannot parse register value: {value!r}") from None


def _parse_memory_data(data: bytes | str) -> bytes:
    if isinstance(data, bytes | bytearray | memoryview):
        payload = bytes(data)
        if not payload:
            raise ValueError("memory data must be non-empty")
        return payload
    if not isinstance(data, str):
        raise ValueError("memory data must be bytes or hexadecimal text")
    tokens = [token for token in re.split(r"[\s,]+", data.strip()) if token]
    if not tokens:
        raise ValueError("memory data must be non-empty")
    cleaned_parts: list[str] = []
    for token in tokens:
        if token.lower().startswith("0x"):
            token = token[2:]
        token = token.replace("_", "")
        if not token or not re.fullmatch(r"[0-9a-fA-F]+", token):
            raise ValueError(f"invalid hexadecimal memory data: {data!r}")
        cleaned_parts.append(token)
    cleaned = "".join(cleaned_parts)
    if len(cleaned) % 2:
        raise ValueError("memory data must contain an even number of hex digits")
    if not cleaned:
        raise ValueError("memory data must be non-empty")
    return bytes.fromhex(cleaned)


def _parse_address_value(value: object, what: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{what} must be a 64-bit address")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError(f"{what} is empty")
        try:
            parsed = int(cleaned, 16)
        except ValueError:
            raise ValueError(f"cannot parse {what}: {cleaned!r}") from None
    else:
        raise ValueError(f"{what} must be a 64-bit address")
    if not (0 <= parsed < (1 << 64)):
        raise ValueError(f"{what} out of 64-bit range")
    return parsed


def _validate_watchpoint(
    address: object, kind: object, length: object | None
) -> tuple[int, str, int]:
    normalized = normalize_watchpoint_kind(kind)  # type: ignore[arg-type]
    if (
        not isinstance(address, int)
        or isinstance(address, bool)
        or address < 0
        or address >= (1 << 64)
    ):
        raise ValueError("invalid watchpoint address")
    if length is None:
        return address, normalized, 0
    if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
        raise ValueError("invalid watchpoint range")
    if address + length > (1 << 64):
        raise ValueError("invalid watchpoint range")
    return address, normalized, length


def _resolve_write_address(address: int | str, symbols: SymbolTable | None) -> int:
    if isinstance(address, bool):
        raise ValueError("memory address must be an integer or address text")
    if isinstance(address, int):
        if address < 0 or address >= (1 << 64):
            raise ValueError("memory address out of 64-bit range")
        return address
    if not isinstance(address, str):
        raise ValueError("memory address must be an integer or address text")
    cleaned = address.strip()
    if not cleaned:
        raise ValueError("memory address is empty")
    if symbols is not None:
        symbol = symbols.lookup_name(cleaned)
        if symbol is not None:
            return symbol.address
    try:
        resolved = int(cleaned, 16)
    except ValueError:
        raise ValueError(f"cannot resolve memory address or symbol: {cleaned!r}") from None
    if not (0 <= resolved < (1 << 64)):
        raise ValueError(f"address out of 64-bit range: {cleaned!r}")
    return resolved


def _resolve_memory_request(text: str, symbols: SymbolTable) -> tuple[int, str]:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("memory address input is empty")
    symbol = symbols.lookup_name(cleaned)
    if symbol is not None:
        return symbol.address, f"memory at symbol {symbol.name}"
    try:
        address = int(cleaned, 16)
    except ValueError:
        raise ValueError(f"cannot resolve memory address or symbol: {cleaned!r}") from None
    if not (0 <= address < (1 << 64)):
        raise ValueError(f"address out of 64-bit range: {cleaned!r}")
    return address, f"memory at 0x{address:x}"


async def _build_memory_view(
    target: Target,
    symbols: SymbolTable,
    rsp: int | None,
    request: str | None,
) -> MemoryView:
    if request is not None:
        try:
            base, source = _resolve_memory_request(request, symbols)
        except ValueError as exc:
            return MemoryView(base=0, source=request, data=None, error=str(exc))
    elif rsp is not None:
        base, source = rsp, "raw stack memory at RSP"
    else:
        return MemoryView(
            base=0,
            source="memory",
            data=None,
            error="RSP unavailable; cannot show stack memory",
        )

    try:
        data = await target.read_memory(base, MEMORY_READ_BYTES)
    except (TargetError, ValueError) as exc:
        return MemoryView(
            base=base,
            source=source,
            data=None,
            error=f"unreadable memory at 0x{base:x}: {exc}",
        )

    annotations: list[tuple[int, str]] = []
    for offset in range(0, len(data) - 7, 8):
        value = int.from_bytes(data[offset : offset + 8], "little")
        symbol = symbols.exact(value)
        if symbol is not None:
            annotations.append((base + offset, symbol.name))
    return MemoryView(
        base=base,
        source=source,
        data=data,
        annotations=tuple(annotations),
    )
