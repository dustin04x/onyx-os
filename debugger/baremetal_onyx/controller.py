"""Async debugger controller: serializes target operations and builds UI snapshots.

The controller is the only place that talks to :class:`target.Target`. Widgets
receive immutable :class:`view.UiSnapshot` values and call controller methods.
Every value placed into a snapshot is read from the live target or the kernel
ELF symbol table; nothing is synthesized.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from .cfg import CFG, Edge, build_cfg_from_bytes
from .disasm import DisasmView as RawDisasmView
from .disasm import build_disasm_view
from .registers import RegisterError, RegisterSet
from .remote import RemoteError
from .rsp import RSPError, StopReply
from .symbols import Symbol, SymbolTable, SymbolTableError
from .target import Target, TargetError, TargetState
from .view import (
    CfgBlockView,
    CfgEdgeView,
    CfgView,
    DebuggerState,
    DisasmLine,
    DisasmView,
    MemoryView,
    RegisterRow,
    SnapshotListener,
    SymbolRow,
    UiSnapshot,
)

# Memory panel: bytes read for the default stack view or a user request.
MEMORY_READ_BYTES = 256
# Disassembly without a containing symbol: bytes read at the requested address.
DISASM_FALLBACK_BYTES = 64
# Guard against absurd symbol sizes (never read unbounded target memory).
MAX_SYMBOL_DECODE_BYTES = 1 << 16

# Registers shown in the registers panel, in this priority order. Only names
# present in the target's own register layout are displayed.
_DISPLAY_REGISTERS = (
    "rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp",
    "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15",
    "rip", "eflags", "rflags",
    "cs", "ss", "ds", "es", "fs", "gs",
    "fs_base", "gs_base", "k_gs_base",
    "cr0", "cr2", "cr3", "cr4", "efer",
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
        self._snapshot = UiSnapshot(
            state=DebuggerState.DISCONNECTED, status="not connected"
        )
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
                    target = await Target.connect(
                        self._host, self._port, timeout=self._timeout
                    )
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
                UiSnapshot(
                    state=DebuggerState.RUNNING,
                    status="running",
                    registers=self._snapshot.registers,
                    registers_error=self._snapshot.registers_error,
                    disasm=self._snapshot.disasm,
                    cfg=self._snapshot.cfg,
                    symbols=self._snapshot.symbols,
                    memory=self._snapshot.memory,
                    stale=True,
                )
            )
            self._run_task = asyncio.create_task(self._run_continue(target))

    async def pause(self) -> None:
        if self._snapshot.state is not DebuggerState.RUNNING:
            return
        target = self._target
        if target is None:
            return
        try:
            await target.pause()
        except (TargetError, RemoteError, RSPError) as exc:
            self._set_snapshot(
                UiSnapshot(
                    state=DebuggerState.ERROR,
                    status="pause failed",
                    error=str(exc),
                )
            )
            return
        task = self._run_task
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
            except (TargetError, ValueError) as exc:
                self._set_snapshot(
                    _with_status(
                        self._snapshot, f"breakpoint update failed: {exc}"
                    )
                )
                return
            await self._refresh_stopped_locked(target)

    async def select_address(self, address: int) -> None:
        if self._snapshot.state is not DebuggerState.STOPPED:
            return
        async with self._op_lock:
            target = self._target
            if target is None or self._snapshot.state is not DebuggerState.STOPPED:
                return
            self._cursor = int(address)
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
        snapshot = await self._build_stopped_snapshot(target, reply, initial=True)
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
        self._set_snapshot(
            UiSnapshot(state=DebuggerState.DISCONNECTED, status="disconnected")
        )

    async def _run_continue(self, target: Target) -> None:
        try:
            reply = await target.continue_()
        except (TargetError, RemoteError, RSPError) as exc:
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
            await self._after_stop_locked(target, reply)

    async def _refresh_stopped_locked(self, target: Target) -> None:
        snapshot = await self._build_stopped_snapshot(
            target, self._stop_reply, initial=self._initial_stop
        )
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
            symbols_rows = tuple(
                SymbolRow(s.name, s.address, s.size) for s in symbols.symbols
            )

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
            memory_view = await _build_memory_view(
                target, symbols, rsp, self._memory_request
            )

        return UiSnapshot(
            state=DebuggerState.STOPPED,
            status=_stop_status(reply, rip, initial=initial),
            registers=tuple(register_rows),
            registers_error=registers_error,
            disasm=disasm_view,
            cfg=cfg_view,
            symbols=symbols_rows,
            memory=memory_view,
            error=None,
            stale=False,
        )


def _with_status(snapshot: UiSnapshot, status: str) -> UiSnapshot:
    return UiSnapshot(
        state=snapshot.state,
        status=status,
        registers=snapshot.registers,
        registers_error=snapshot.registers_error,
        disasm=snapshot.disasm,
        cfg=snapshot.cfg,
        symbols=snapshot.symbols,
        memory=snapshot.memory,
        error=snapshot.error,
        stale=snapshot.stale,
    )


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


def _originals_in_range(
    originals: dict[int, bytes], start: int, length: int
) -> dict[int, bytes]:
    """Keep only breakpoint originals that lie inside the decoded byte range.

    A target can hold breakpoints in several functions at once; overlays for
    addresses outside the bytes being decoded must not fail the view.
    """
    end = start + length
    return {
        address: value
        for address, value in originals.items()
        if start <= address < end
    }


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


async def _build_cfg_view(
    target: Target, symbols: SymbolTable, rip: int
) -> CfgView:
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
            originals=_originals_in_range(
                target.original_bytes, symbol.address, len(code)
            ),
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


def _resolve_memory_request(
    text: str, symbols: SymbolTable
) -> tuple[int, str]:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("memory address input is empty")
    symbol = symbols.lookup_name(cleaned)
    if symbol is not None:
        return symbol.address, f"memory at symbol {symbol.name}"
    try:
        address = int(cleaned, 16)
    except ValueError:
        raise ValueError(
            f"cannot resolve memory address or symbol: {cleaned!r}"
        ) from None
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
