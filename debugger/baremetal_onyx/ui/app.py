"""Textual application for the BAREMETAL: ONYX debugger."""

from __future__ import annotations

import threading
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Input

from ..view import ControllerProtocol, DebuggerState, DisasmView, UiSnapshot
from .backtrace_panel import CallStackPanel
from .format import format_address, sanitize_text
from .panels import (
    CfgPanel,
    DisassemblyPanel,
    HeaderPanel,
    MemoryInput,
    MemoryPanel,
    RegistersPanel,
    SourcePanel,
    StatusPanel,
    SymbolsPanel,
    VariablesPanel,
    WatchpointsPanel,
)


class OnyxApp(App[None]):
    CSS_PATH = Path(__file__).with_name("theme.tcss")
    TITLE = "BAREMETAL: ONYX"
    # Start with no focused widget so Up/Down move the disassembly cursor.
    AUTO_FOCUS = None
    BINDINGS = [
        Binding("f5,c", "continue", "Continue", key_display="F5/c"),
        Binding("f6,p", "pause", "Pause", key_display="F6/p"),
        Binding("f10,s", "step", "Step", key_display="F10/s"),
        Binding("f2,b", "breakpoint", "Breakpoint", key_display="F2/b"),
        Binding("f4,r", "reconnect", "Reconnect", key_display="F4/r"),
        Binding("m", "memory_input", "Memory", key_display="m"),
        Binding("w", "write_memory", "Write mem", key_display="w"),
        Binding("v", "write_register", "Write reg", key_display="v"),
        Binding("t", "watchpoint", "Watch", key_display="t"),
        Binding("u", "panel(8)", "Backtrace"),
        Binding("up", "cursor_up", "Up", show=False),
        Binding("down", "cursor_down", "Down", show=False),
        Binding("1", "panel(1)", "Disassembly", show=False),
        Binding("2", "panel(2)", "CFG", show=False),
        Binding("3", "panel(3)", "Registers", show=False),
        Binding("4", "panel(4)", "Symbols", show=False),
        Binding("5", "panel(5)", "Memory", show=False),
        Binding("6", "panel(6)", "Variables", show=False),
        Binding("7", "panel(7)", "Watchpoints", show=False),
        Binding("8", "panel(8)", "Backtrace", show=False),
        Binding("9", "panel(9)", "Source", show=False),
        Binding("tab", "next_panel", "Next panel", show=False),
        Binding("q", "quit", "Quit", key_display="q"),
        Binding("h", "return_rip", "Return to RIP", show=False),
        Binding("home", "return_rip", "Return to RIP", show=False),
        Binding("pageup", "memory_scroll(-1)", "Memory up", show=False),
        Binding("pagedown", "memory_scroll(1)", "Memory down", show=False),
    ]

    def __init__(
        self, controller: ControllerProtocol, *, auto_connect: bool = True
    ) -> None:
        super().__init__()
        self.controller = controller
        self.auto_connect = auto_connect
        self.active_panel = 1

    def compose(self) -> ComposeResult:
        yield HeaderPanel(id="header")
        yield StatusPanel(id="status")
        with Horizontal(id="wide-layout"):
            with Vertical(id="disassembly-column"):
                yield DisassemblyPanel(id="disassembly")
            with Vertical(id="side-column"):
                yield CfgPanel(id="cfg")
                yield RegistersPanel(id="registers")
                yield VariablesPanel(id="variables")
                yield WatchpointsPanel(id="watchpoints")
                yield CallStackPanel(id="callstack")
                yield SymbolsPanel(id="symbols")
                yield MemoryPanel(id="memory")
                yield SourcePanel(id="source")
                yield MemoryInput(id="memory-input", placeholder="address or symbol")
                yield MemoryInput(
                    id="write-input",
                    placeholder="memory write: address-or-symbol hex bytes",
                )
                yield MemoryInput(
                    id="register-input",
                    placeholder="register write: name=value",
                )
        yield Footer()

    def on_mount(self) -> None:
        self.controller.set_listener(self._on_snapshot)
        self._apply_snapshot(self.controller.snapshot)
        if self.auto_connect:
            self.run_worker(self.controller.connect(), group="connect", exclusive=True)

    def on_unmount(self) -> None:
        self.controller.set_listener(None)

    def _on_snapshot(self, snapshot: UiSnapshot) -> None:
        # Listeners may fire from the app's own thread (same-loop async backend
        # or tests) or from a worker thread (controller background task).
        if self._loop is None:
            return
        if self._thread_id == threading.get_ident():
            self.call_later(self._apply_snapshot, snapshot)
        else:
            self.call_from_thread(self._apply_snapshot, snapshot)

    def _apply_snapshot(self, snapshot: UiSnapshot) -> None:
        self.query_one("#header", HeaderPanel).update_snapshot(snapshot)
        status = self.query_one("#status", StatusPanel)
        suffix = "  STALE" if snapshot.stale else ""
        detail = sanitize_text(snapshot.error if snapshot.error is not None else snapshot.status)
        status.update(Text(f"{snapshot.state.value}{suffix}  |  {detail}"))

        self.query_one("#disassembly", DisassemblyPanel).update_snapshot(snapshot)
        self.query_one("#cfg", CfgPanel).update_snapshot(snapshot)
        self.query_one("#registers", RegistersPanel).update_snapshot(snapshot)
        self.query_one("#symbols", SymbolsPanel).update_snapshot(snapshot)
        self.query_one("#memory", MemoryPanel).update_snapshot(snapshot)
        self.query_one("#source", SourcePanel).update_snapshot(snapshot)
        self.query_one("#variables", VariablesPanel).update_snapshot(snapshot)
        self.query_one("#watchpoints", WatchpointsPanel).update_snapshot(snapshot)
        self.query_one("#callstack", CallStackPanel).update_snapshot(snapshot)

        self._apply_responsive_layout()

    def on_resize(self) -> None:
        self._apply_responsive_layout()

    def _apply_responsive_layout(self) -> None:
        narrow = self.size.width < 100
        wide = self.query_one("#wide-layout", Horizontal)
        wide.classes = "narrow" if narrow else "wide"
        ids = [
            "disassembly",
            "cfg",
            "registers",
            "symbols",
            "memory",
            "variables",
            "watchpoints",
            "callstack",
            "source",
        ]
        for index, panel_id in enumerate(ids, start=1):
            panel = self.query_one(f"#{panel_id}")
            panel.display = (not narrow) or index == self.active_panel
        self.query_one("#disassembly-column", Vertical).display = (
            (not narrow) or self.active_panel == 1
        )
        self.query_one("#side-column", Vertical).display = (
            (not narrow) or self.active_panel != 1
        )

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        state = self.controller.snapshot.state
        if action in (
            "continue",
            "step",
            "breakpoint",
            "cursor_up",
            "cursor_down",
            "return_rip",
            "memory_input",
            "write_memory",
            "write_register",
            "watchpoint",
            "memory_scroll",
        ):
            return state is DebuggerState.STOPPED
        if action == "pause":
            return state is DebuggerState.RUNNING
        if action == "reconnect":
            return state is not DebuggerState.CONNECTING
        return True

    async def action_continue(self) -> None:
        if self.controller.snapshot.state is DebuggerState.STOPPED:
            await self.controller.continue_()

    async def action_pause(self) -> None:
        if self.controller.snapshot.state is DebuggerState.RUNNING:
            await self.controller.pause()

    async def action_step(self) -> None:
        if self.controller.snapshot.state is DebuggerState.STOPPED:
            await self.controller.step()

    async def action_breakpoint(self) -> None:
        snapshot = self.controller.snapshot
        disasm = snapshot.disasm
        if snapshot.state is DebuggerState.STOPPED and disasm is not None:
            address = disasm.cursor_address
            if address is not None:
                await self.controller.toggle_breakpoint(address)

    async def action_cursor_up(self) -> None:
        await self._move_cursor(-1)

    async def action_cursor_down(self) -> None:
        await self._move_cursor(1)

    async def _move_cursor(self, delta: int) -> None:
        snapshot = self.controller.snapshot
        disasm = snapshot.disasm
        if snapshot.state is not DebuggerState.STOPPED or disasm is None or not disasm.lines:
            return
        lines = disasm.lines
        current_index = self._cursor_index(disasm)
        if current_index is None:
            target_index = len(lines) - 1 if delta < 0 else 0
        else:
            target_index = current_index + delta
        if target_index < 0 or target_index >= len(lines):
            return
        await self.controller.select_address(lines[target_index].address)

    @staticmethod
    def _cursor_index(disasm: DisasmView) -> int | None:
        for index, line in enumerate(disasm.lines):
            if line.is_cursor:
                return index
        for index, line in enumerate(disasm.lines):
            if line.address == disasm.cursor_address:
                return index
        return None

    async def action_reconnect(self) -> None:
        await self.controller.reconnect()

    async def action_return_rip(self) -> None:
        await self.controller.return_to_rip()

    async def action_memory_input(self) -> None:
        if self.controller.snapshot.state is not DebuggerState.STOPPED:
            return
        self._open_input("#memory-input")

    async def action_write_memory(self) -> None:
        if self.controller.snapshot.state is not DebuggerState.STOPPED:
            return
        self._open_input("#write-input")

    async def action_write_register(self) -> None:
        if self.controller.snapshot.state is not DebuggerState.STOPPED:
            return
        self._open_input("#register-input")

    async def action_watchpoint(self) -> None:
        snapshot = self.controller.snapshot
        disasm = snapshot.disasm
        if snapshot.state is not DebuggerState.STOPPED or disasm is None:
            return
        address = disasm.cursor_address
        if address is None:
            return
        toggle = getattr(self.controller, "toggle_watchpoint", None)
        if toggle is not None:
            await toggle(address)

    async def action_memory_scroll(self, delta: int) -> None:
        """Scroll the memory dump one full view up/down at the current base."""
        snapshot = self.controller.snapshot
        memory = snapshot.memory
        if (
            snapshot.state is not DebuggerState.STOPPED
            or memory is None
            or memory.data is None
        ):
            return
        step = len(memory.data)
        new_base = max(0, (memory.base or 0) + delta * step)
        if new_base != (memory.base or 0):
            await self.controller.set_memory_address(format_address(new_base))

    def _open_input(self, selector: str) -> None:
        self._close_inputs()
        widget = self.query_one(selector, MemoryInput)
        widget.display = True
        widget.focus()

    async def action_panel(self, number: int) -> None:
        self.active_panel = number
        self._apply_responsive_layout()
        if number == 4:
            self.query_one("#symbols", SymbolsPanel).focus()
        else:
            self.set_focus(None)

    async def action_next_panel(self) -> None:
        await self.action_panel(self.active_panel % 9 + 1)

    async def action_quit(self) -> None:
        await self.controller.shutdown()
        self.exit()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        widget_id = event.input.id
        if widget_id not in ("memory-input", "write-input", "register-input"):
            return
        event.stop()
        text = event.value.strip()
        self._close_inputs()
        if not text:
            return
        if widget_id == "memory-input":
            await self.controller.set_memory_address(text)
        elif widget_id == "write-input":
            write_memory = getattr(self.controller, "write_memory_text", None)
            if write_memory is not None:
                await write_memory(text)
        else:
            write_register = getattr(self.controller, "write_register_text", None)
            if write_register is not None:
                await write_register(text)

    def on_memory_input_cancelled(self, event: MemoryInput.Cancelled) -> None:
        event.stop()
        self._close_inputs()

    def _close_inputs(self) -> None:
        for selector in ("#memory-input", "#write-input", "#register-input"):
            widget = self.query_one(selector, MemoryInput)
            widget.value = ""
            widget.display = False
        self.set_focus(None)

    def _close_memory_input(self) -> None:
        self._close_inputs()
