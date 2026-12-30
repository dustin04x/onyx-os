"""Textual panels used by the BAREMETAL: ONYX debugger."""

from __future__ import annotations

from rich.text import Text
from textual.binding import Binding
from textual.message import Message
from textual.widgets import Input, Static

from ..view import DebuggerState, SymbolRow, UiSnapshot
from .format import (
    format_address,
    format_memory,
    format_register,
    format_variable,
    format_watchpoint,
    rich_style,
    sanitize_text,
)


def _is_stale(snapshot: UiSnapshot) -> bool:
    return snapshot.stale or snapshot.state is DebuggerState.RUNNING


def _finish_panel(lines: list[Text], snapshot: UiSnapshot) -> Text:
    """Join rendered lines; while running/stale, dim everything and say so."""
    body = Text("\n").join(lines)
    if _is_stale(snapshot):
        banner = Text("STALE — last known target data\n", style=rich_style("stale"))
        body = banner + body
        body.stylize("dim")
    return body


def _no_data_message(snapshot: UiSnapshot, what: str) -> str:
    if _is_stale(snapshot):
        return f"STALE — no {what}"
    return f"No {what} data"


class HeaderPanel(Static):
    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        stale = " STALE" if snapshot.stale else ""
        # status can include target-derived text (for example a rejected RSP
        # reply); sanitize so it cannot emit terminal control sequences.
        status = sanitize_text(snapshot.status)
        text = f"BAREMETAL: ONYX  |  RSP  |  {snapshot.state.value}{stale}  |  {status}"
        self.update(Text(text, style=rich_style("status")))


class StatusPanel(Static):
    pass


class DisassemblyPanel(Static):
    """Render the target disassembly with cursor/RIP/breakpoint markers."""

    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        if snapshot.disasm is None:
            self.update(_no_data_message(snapshot, "disassembly"))
            return

        lines = [
            Text(sanitize_text(snapshot.disasm.title or "DISASSEMBLY"), style=rich_style("symbol"))
        ]
        if snapshot.disasm.message:
            lines.append(Text(sanitize_text(snapshot.disasm.message), style=rich_style("error")))
        for row in snapshot.disasm.lines:
            # Cursor and current RIP are tracked independently so a moved
            # cursor does not hide the real instruction pointer.
            if row.is_cursor:
                marker = ">"
            elif row.is_current:
                marker = "*"
            else:
                marker = " "
            bp = "B" if row.is_breakpoint else " "
            if row.is_current:
                style = "current-rip"
            elif row.is_cursor:
                style = "cursor"
            else:
                style = "address"
            line = Text(
                f"{marker}{bp} {format_address(row.address)}  {sanitize_text(row.text)}",
                style=rich_style(style),
            )
            if row.is_breakpoint:
                line.stylize("bold", 1, 2)
            lines.append(line)
        self.update(_finish_panel(lines, snapshot))


class CfgPanel(Static):
    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        if snapshot.cfg is None:
            self.update(_no_data_message(snapshot, "CFG"))
            return
        if snapshot.cfg.message and not snapshot.cfg.blocks:
            self.update(
                _finish_panel(
                    [
                        Text(
                            sanitize_text(snapshot.cfg.message),
                            style=rich_style("error"),
                        )
                    ],
                    snapshot,
                )
            )
            return
        title = sanitize_text(snapshot.cfg.function_name or "CONTROL FLOW")
        blocks: list[Text] = [Text(title, style=rich_style("symbol"))]
        if snapshot.cfg.message:
            blocks.append(Text(sanitize_text(snapshot.cfg.message), style=rich_style("error")))
        for block in snapshot.cfg.blocks:
            style = "current-rip" if block.is_current else "address"
            blocks.append(Text(sanitize_text(block.title), style=rich_style(style)))
            blocks.extend(Text(sanitize_text(line)) for line in block.lines)
            for edge in block.edges:
                blocks.append(
                    Text(f"  {sanitize_text(edge.label)}: {sanitize_text(edge.target_text)}")
                )
        self.update(_finish_panel(blocks, snapshot))


class RegistersPanel(Static):
    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        if snapshot.registers_error:
            self.update(
                _finish_panel(
                    [
                        Text(
                            sanitize_text(snapshot.registers_error),
                            style=rich_style("error"),
                        )
                    ],
                    snapshot,
                )
            )
            return
        if not snapshot.registers:
            self.update(_no_data_message(snapshot, "registers"))
            return
        lines = [Text("REGISTER  VALUE", style="dim")]
        lines.extend(format_register(row.name, row.value) for row in snapshot.registers)
        self.update(_finish_panel(lines, snapshot))


class SymbolsPanel(Static):
    """Real ELF function list; Up/Down choose a row, Enter jumps to it."""

    can_focus = True
    BINDINGS = [
        Binding("up", "move_selection(-1)", "Up", show=False),
        Binding("down", "move_selection(1)", "Down", show=False),
        Binding("enter", "activate_selection", "View", show=False),
    ]

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._symbols: tuple[SymbolRow, ...] = ()
        self._selected = 0
        self._snapshot: UiSnapshot | None = None

    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        self._snapshot = snapshot
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self._symbols = ()
            self._selected = 0
            self.update("No target data")
            return
        if not snapshot.symbols:
            self._symbols = ()
            self._selected = 0
            self.update(_no_data_message(snapshot, "symbols"))
            return
        self._symbols = snapshot.symbols
        if self._selected >= len(self._symbols):
            self._selected = len(self._symbols) - 1
        self._render_symbols()

    def _render_symbols(self) -> None:
        snapshot = self._snapshot
        if snapshot is None or not self._symbols:
            return
        lines: list[Text] = []
        for index, row in enumerate(self._symbols):
            marker = ">" if index == self._selected else " "
            style = "cursor" if index == self._selected else "symbol"
            lines.append(
                Text(
                    f"{marker} {format_address(row.address)}  {sanitize_text(row.name)}",
                    style=rich_style(style),
                )
            )
        self.update(_finish_panel(lines, snapshot))

    def action_move_selection(self, delta: int) -> None:
        if not self._symbols:
            return
        self._selected = max(0, min(len(self._symbols) - 1, self._selected + delta))
        self._render_symbols()

    async def action_activate_selection(self) -> None:
        if not self._symbols:
            return
        controller = getattr(self.app, "controller", None)
        if controller is None:
            return
        await controller.select_address(self._symbols[self._selected].address)


class MemoryPanel(Static):
    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        memory = snapshot.memory
        if memory is None:
            self.update(_no_data_message(snapshot, "memory"))
            return
        if memory.error:
            self.update(
                _finish_panel(
                    [
                        Text(
                            sanitize_text(memory.error),
                            style=rich_style("error"),
                        )
                    ],
                    snapshot,
                )
            )
            return
        if memory.data is None:
            self.update(_no_data_message(snapshot, "memory"))
            return
        lines = [
            Text(
                f"{sanitize_text(memory.source)}  @  {format_address(memory.base)}  ({len(memory.data)} bytes)",
                style=rich_style("symbol"),
            )
        ]
        dump = format_memory(memory.base, memory.data)
        lines.extend(Text(line) for line in dump.splitlines())
        if memory.annotations:
            for address, name in memory.annotations:
                lines.append(
                    Text(
                        f"{format_address(address)}  -> {sanitize_text(name)}",
                        style=rich_style("symbol"),
                    )
                )
        self.update(_finish_panel(lines, snapshot))


class VariablesPanel(Static):
    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        if snapshot.variables_error:
            self.update(
                _finish_panel(
                    [
                        Text(
                            sanitize_text(snapshot.variables_error),
                            style=rich_style("error"),
                        )
                    ],
                    snapshot,
                )
            )
            return
        if not snapshot.variables:
            self.update(_no_data_message(snapshot, "variables"))
            return
        lines = [format_variable(row) for row in snapshot.variables]
        self.update(_finish_panel(lines, snapshot))


class WatchpointsPanel(Static):
    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        if not snapshot.watchpoints:
            self.update(_no_data_message(snapshot, "watchpoints"))
            return
        lines = [format_watchpoint(row) for row in snapshot.watchpoints]
        self.update(_finish_panel(lines, snapshot))


class SourcePanel(Static):
    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        if snapshot.source_error:
            self.update(
                _finish_panel(
                    [
                        Text(
                            sanitize_text(snapshot.source_error),
                            style=rich_style("error"),
                        )
                    ],
                    snapshot,
                )
            )
            return
        source = snapshot.source
        if source is None or not source.is_available:
            self.update(_no_data_message(snapshot, "source"))
            return
        location = source.path
        if source.line > 0:
            location += f":{source.line}"
            if source.column is not None and source.column > 0:
                location += f":{source.column}"
        lines: list[Text] = [Text(sanitize_text(location), style=rich_style("symbol"))]
        content = source.lines
        if content is not None and len(content) > 0:
            # Render a bounded window of source lines centered on the current line.
            total = len(content)
            current = max(1, min(source.line, total))
            half = 12
            start = max(1, current - half)
            end = min(total, current + half)
            if start > 1:
                lines.append(Text(f"  ... ({start - 1} lines above) ..."))
            for i in range(start, end + 1):
                marker = ">" if i == current else " "
                style = rich_style("current-rip") if i == current else "dim"
                lines.append(
                    Text(
                        f"{marker}{i:4d}  {sanitize_text(content[i - 1])}",
                        style=style,
                    )
                )
            if end < total:
                lines.append(Text(f"  ... ({total - end} lines below) ..."))
        self.update(
            _finish_panel(
                lines,
                snapshot,
            )
        )


class MemoryInput(Input):
    """Single-line command entry; Escape closes it without changing the target."""

    class Cancelled(Message):
        """Posted when the user presses Escape in a command input."""

    BINDINGS = [Binding("escape", "cancel", "Esc", show=False)]

    def action_cancel(self) -> None:
        self.post_message(self.Cancelled())
