"""Unit tests for the debugger UI panels (MemoryPanel, RegistersPanel).

Renders panels through a real Textual app so ``Static.update`` has an app
context, then asserts on the rendered plain text.
"""

from __future__ import annotations

import pytest
from baremetal_onyx.ui.app import OnyxApp
from baremetal_onyx.view import (
    DebuggerState,
    MemoryView,
    RegisterRow,
    SourceLocation,
    StackFrame,
    UiSnapshot,
)


class FakeController:
    def __init__(self) -> None:
        self._snapshot = UiSnapshot(state=DebuggerState.STOPPED, status="stopped")
        self.listener = None
        self.calls: list[str] = []

    @property
    def snapshot(self) -> UiSnapshot:
        return self._snapshot

    def set_listener(self, listener) -> None:
        self.listener = listener

    def publish(self, snapshot: UiSnapshot) -> None:
        self._snapshot = snapshot
        if self.listener is not None:
            self.listener(snapshot)

    async def connect(self) -> None:
        self.calls.append("connect")

    async def reconnect(self) -> None:
        self.calls.append("reconnect")

    async def disconnect(self) -> None:
        self.calls.append("disconnect")

    async def continue_(self) -> None:
        self.calls.append("continue")

    async def pause(self) -> None:
        self.calls.append("pause")

    async def step(self) -> None:
        self.calls.append("step")

    async def toggle_breakpoint(self, address: int) -> None:
        self.calls.append(f"breakpoint:{address:x}")

    async def select_address(self, address: int) -> None:
        self.calls.append(f"select:{address:x}")

    async def return_to_rip(self) -> None:
        self.calls.append("return_to_rip")

    async def set_memory_address(self, text: str) -> None:
        self.calls.append(f"memory:{text}")

    async def write_memory(self, address, data) -> None:
        self.calls.append(f"write_memory:{address}:{data!r}")

    async def write_memory_text(self, text: str) -> None:
        self.calls.append(f"write_memory_text:{text}")

    async def write_register(self, name: str, value) -> None:
        self.calls.append(f"write_register:{name}:{value!r}")

    async def write_register_text(self, text: str) -> None:
        self.calls.append(f"write_register_text:{text}")

    async def add_watchpoint(self, address: int, kind: str = "write", length: int = 8) -> None:
        self.calls.append(f"add_watchpoint:{address:x}:{kind}:{length}")

    async def remove_watchpoint(self, address: int, kind: str = "write") -> None:
        self.calls.append(f"remove_watchpoint:{address:x}:{kind}")

    async def toggle_watchpoint(self, address: int, kind: str = "write", length: int = 8) -> None:
        self.calls.append(f"watchpoint:{address:x}:{kind}:{length}")

    async def shutdown(self) -> None:
        self.calls.append("shutdown")


def registers_snapshot() -> UiSnapshot:
    return UiSnapshot(
        state=DebuggerState.STOPPED,
        status="stopped",
        registers=(RegisterRow("RIP", 0x401000), RegisterRow("RSP", 0x7FFF0000)),
    )


def memory_snapshot() -> UiSnapshot:
    return UiSnapshot(
        state=DebuggerState.STOPPED,
        status="stopped",
        memory=MemoryView(
            0x8000,
            "raw stack memory at RSP",
            data=b"\x00" * 16,
            annotations=((0x8000, "fn"),),
        ),
    )


def backtrace_snapshot() -> UiSnapshot:
    return UiSnapshot(
        state=DebuggerState.STOPPED,
        status="stopped",
        backtrace=(
            StackFrame(
                index=0,
                address=0x401000,
                function_name="kmain",
                function_address=0x401000,
                source=SourceLocation(path="src/kmain.c", line=42),
                unwind_method="fp",
            ),
            StackFrame(
                index=1,
                address=0x40200A,
                function_name="entry",
                function_address=0x402000,
                source=SourceLocation(path="src/entry.S", line=15, column=3),
                unwind_method="cfi",
            ),
            StackFrame(index=2, address=0x403000, unwind_method="unknown"),
        ),
    )


@pytest.mark.asyncio
async def test_registers_panel_renders_rows_with_column_header() -> None:
    controller = FakeController()
    controller.publish(registers_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        text = app.query_one("#registers").render().plain
        assert "REGISTER  VALUE" in text
        assert "RIP  00401000" in text
        assert "RSP  7fff0000" in text


@pytest.mark.asyncio
async def test_registers_panel_shows_error() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(state=DebuggerState.STOPPED, status="stopped", registers_error="g packet failed")
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "g packet failed" in app.query_one("#registers").render().plain


@pytest.mark.asyncio
async def test_registers_panel_empty_state() -> None:
    controller = FakeController()
    controller.publish(UiSnapshot(state=DebuggerState.STOPPED, status="stopped", registers=()))
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "No registers data" in app.query_one("#registers").render().plain


@pytest.mark.asyncio
async def test_registers_panel_stale_empty_state() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(state=DebuggerState.STOPPED, status="stopped", stale=True, registers=())
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "STALE — no registers" in app.query_one("#registers").render().plain


@pytest.mark.asyncio
async def test_registers_panel_disconnected() -> None:
    controller = FakeController()
    controller.publish(UiSnapshot(state=DebuggerState.DISCONNECTED, status="not connected"))
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "No target data" in app.query_one("#registers").render().plain


@pytest.mark.asyncio
async def test_memory_panel_renders_header_and_dump() -> None:
    controller = FakeController()
    controller.publish(memory_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        text = app.query_one("#memory").render().plain
        assert "raw stack memory at RSP" in text
        assert "00008000" in text
        assert "(16 bytes)" in text
        assert "00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00" in text
        assert "fn" in text


@pytest.mark.asyncio
async def test_memory_panel_shows_error() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="stopped",
            memory=MemoryView(0x8000, "memory", data=None, error="unreadable memory at 0x8000"),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "unreadable memory at 0x8000" in app.query_one("#memory").render().plain


@pytest.mark.asyncio
async def test_memory_panel_data_none_empty_state() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="stopped",
            memory=MemoryView(0x8000, "memory", data=None),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "No memory data" in app.query_one("#memory").render().plain


@pytest.mark.asyncio
async def test_memory_panel_data_none_stale_empty_state() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="stopped",
            stale=True,
            memory=MemoryView(0x8000, "memory", data=None),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "STALE — no memory" in app.query_one("#memory").render().plain


@pytest.mark.asyncio
async def test_memory_panel_disconnected() -> None:
    controller = FakeController()
    controller.publish(UiSnapshot(state=DebuggerState.DISCONNECTED, status="not connected"))
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "No target data" in app.query_one("#memory").render().plain


@pytest.mark.asyncio
async def test_callstack_panel_renders_frames() -> None:
    controller = FakeController()
    controller.publish(backtrace_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        text = app.query_one("#callstack").render().plain
        assert "BACKTRACE" in text
        assert "#0  0000000000401000  kmain" in text
        assert "src/kmain.c:42" in text
        assert "(fp)" in text
        assert "#1  000000000040200a  entry" in text
        assert "src/entry.S:15:3" in text
        assert "(cfi)" in text
        assert "#2  0000000000403000  (unknown)" in text


@pytest.mark.asyncio
async def test_callstack_panel_shows_error() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="stopped",
            backtrace_error="cannot unwind stack: bad CFA at 0x7fff0000",
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert (
            "cannot unwind stack: bad CFA at 0x7fff0000"
            in app.query_one("#callstack").render().plain
        )


@pytest.mark.asyncio
async def test_callstack_panel_empty_state() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(state=DebuggerState.STOPPED, status="stopped", backtrace=())
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "No backtrace data" in app.query_one("#callstack").render().plain


@pytest.mark.asyncio
async def test_callstack_panel_stale_empty_state() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="stopped",
            stale=True,
            backtrace=(),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "STALE — no backtrace" in app.query_one("#callstack").render().plain


@pytest.mark.asyncio
async def test_callstack_panel_disconnected() -> None:
    controller = FakeController()
    controller.publish(UiSnapshot(state=DebuggerState.DISCONNECTED, status="not connected"))
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert "No target data" in app.query_one("#callstack").render().plain
