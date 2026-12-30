"""View models shared between the debugger controller and the Textual UI.

The controller builds immutable snapshots from real target reads. The UI only
renders snapshots and calls controller methods; it never talks to the target.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable


class DebuggerState(str, Enum):
    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    ERROR = "ERROR"


@dataclass(frozen=True)
class RegisterRow:
    name: str
    value: int


@dataclass(frozen=True)
class DisasmLine:
    address: int
    raw: bytes
    text: str
    is_current: bool = False
    is_cursor: bool = False
    is_breakpoint: bool = False


@dataclass(frozen=True)
class DisasmView:
    lines: tuple[DisasmLine, ...] = ()
    title: str = ""
    message: str | None = None
    cursor_address: int | None = None
    rip_address: int | None = None


@dataclass(frozen=True)
class CfgEdgeView:
    label: str
    target_text: str
    target_block: int | None = None
    # One of: taken, fallthrough, jump, unknown, external, invalid.
    kind: str = "jump"
    source: str | None = None  # optional condition text, e.g. "jne"


@dataclass(frozen=True)
class CfgBlockView:
    id: int
    title: str
    lines: tuple[str, ...]
    edges: tuple[CfgEdgeView, ...] = ()
    is_current: bool = False


@dataclass(frozen=True)
class CfgView:
    function_name: str | None = None
    function_address: int | None = None
    blocks: tuple[CfgBlockView, ...] = ()
    message: str | None = None
    complete: bool = True


@dataclass(frozen=True)
class SymbolRow:
    name: str
    address: int
    size: int


@dataclass(frozen=True)
class MemoryView:
    base: int
    source: str
    data: bytes | None = None
    error: str | None = None
    # (absolute address, symbol name) for stack words that exactly match a
    # known symbol address. These are candidate return addresses, not unwind info.
    annotations: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class WatchpointRow:
    address: int
    kind: str = "write"
    length: int = 8


@dataclass(frozen=True)
class VariableRow:
    name: str
    type_name: str
    scope: str
    value: str | None = None
    address: int | None = None
    byte_size: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class SourceLocation:
    """A source file location from DWARF line-table information.

    ``line`` is 1-based; ``line == 0`` means the location is unknown.
    ``column`` is optional (1-based when present).
    ``lines`` holds the file contents (bounded) when the controller has loaded
    them through :class:`~baremetal_onyx.source.SourceLoader`; otherwise None.
    """

    path: str = ""
    line: int = 0
    column: int | None = None
    lines: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if self.line < 0:
            raise ValueError(f"line must be >= 0, got {self.line}")
        if self.column is not None and self.column < 0:
            raise ValueError(f"column must be >= 0, got {self.column}")

    @property
    def is_available(self) -> bool:
        return bool(self.path) and self.line > 0

    @property
    def has_content(self) -> bool:
        return self.lines is not None and len(self.lines) > 0


@dataclass(frozen=True)
class StackFrame:
    """One unwound stack frame; ``index == 0`` is the innermost frame."""

    index: int = 0
    # Frame PC/return address as read from the target.
    address: int = 0
    function_name: str | None = None
    function_address: int | None = None
    source: SourceLocation | None = None
    # How this frame was recovered: "fp", "cfi", or "unknown".
    unwind_method: str = "unknown"

    def __post_init__(self) -> None:
        if self.index < 0:
            raise ValueError(f"index must be >= 0, got {self.index}")

    @property
    def is_current(self) -> bool:
        return self.index == 0


@dataclass(frozen=True)
class ObjectSymbol:
    """A global/static data object symbol (ELF ``STT_OBJECT``)."""

    name: str
    address: int = 0
    size: int = 0
    type_name: str | None = None
    value: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class CallGraphNode:
    """A function node in the call graph.

    ``id`` is the stable node identifier referenced by
    :class:`CallGraphEdge`. ``external`` marks a callee outside the analyzed
    symbol set (for example an unresolved indirect target).
    """

    id: int = 0
    name: str = ""
    address: int | None = None
    size: int = 0
    external: bool = False


@dataclass(frozen=True)
class CallGraphEdge:
    """A caller -> callee edge between two :class:`CallGraphNode` ids."""

    source: int = 0
    target: int = 0
    call_site: int | None = None
    indirect: bool = False
    label: str = ""


@dataclass(frozen=True)
class UiSnapshot:
    state: DebuggerState = DebuggerState.DISCONNECTED
    status: str = "not connected"
    registers: tuple[RegisterRow, ...] = ()
    registers_error: str | None = None
    disasm: DisasmView | None = None
    cfg: CfgView | None = None
    symbols: tuple[SymbolRow, ...] = ()
    memory: MemoryView | None = None
    watchpoints: tuple[WatchpointRow, ...] = ()
    variables: tuple[VariableRow, ...] = ()
    variables_error: str | None = None
    error: str | None = None
    stale: bool = False
    backtrace: tuple[StackFrame, ...] = ()
    backtrace_error: str | None = None
    source: SourceLocation | None = None
    source_error: str | None = None
    object_symbols: tuple[ObjectSymbol, ...] = ()
    object_symbols_error: str | None = None
    callgraph_nodes: tuple[CallGraphNode, ...] = ()
    callgraph_edges: tuple[CallGraphEdge, ...] = ()
    callgraph_error: str | None = None

    @property
    def has_target_data(self) -> bool:
        return self.state is DebuggerState.STOPPED


SnapshotListener = Callable[[UiSnapshot], None]


@runtime_checkable
class ControllerProtocol(Protocol):
    """Async debugger controller interface consumed by the Textual app.

    Methods absorb target/protocol errors into snapshots (state/ERROR/status)
    where practical. Notifications are delivered through the listener.
    """

    @property
    def snapshot(self) -> UiSnapshot: ...

    def set_listener(self, listener: SnapshotListener | None) -> None: ...

    async def connect(self) -> None: ...

    async def reconnect(self) -> None: ...

    async def disconnect(self) -> None: ...

    async def continue_(self) -> None: ...

    async def pause(self) -> None: ...

    async def step(self) -> None: ...

    async def toggle_breakpoint(self, address: int) -> None: ...

    async def select_address(self, address: int) -> None: ...

    async def return_to_rip(self) -> None: ...

    async def set_memory_address(self, text: str) -> None: ...

    async def write_memory(self, address: int | str, data: bytes | str) -> None: ...

    async def write_memory_text(self, text: str) -> None: ...

    async def write_register(self, name: str, value: int | str) -> None: ...

    async def write_register_text(self, text: str) -> None: ...

    async def add_watchpoint(self, address: int, kind: str = "write", length: int = 8) -> None: ...

    async def remove_watchpoint(self, address: int, kind: str = "write") -> None: ...

    async def toggle_watchpoint(
        self, address: int, kind: str = "write", length: int = 8
    ) -> None: ...

    async def shutdown(self) -> None: ...
