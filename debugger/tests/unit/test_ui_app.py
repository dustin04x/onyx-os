"""Textual Pilot tests for the BAREMETAL: ONYX debugger UI."""

from __future__ import annotations

from dataclasses import replace

import pytest

from baremetal_onyx.ui.app import OnyxApp
from baremetal_onyx.view import (
    CfgBlockView,
    CfgEdgeView,
    CfgView,
    ControllerProtocol,
    DebuggerState,
    DisasmLine,
    DisasmView,
    MemoryView,
    RegisterRow,
    SnapshotListener,
    SymbolRow,
    UiSnapshot,
)


class FakeController:
    def __init__(self) -> None:
        self._snapshot = UiSnapshot(state=DebuggerState.STOPPED, status="stopped")
        self.listener: SnapshotListener | None = None
        self.calls: list[str] = []

    @property
    def snapshot(self) -> UiSnapshot:
        return self._snapshot

    def set_listener(self, listener: SnapshotListener | None) -> None:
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

    async def shutdown(self) -> None:
        self.calls.append("shutdown")


def stopped_snapshot() -> UiSnapshot:
    return UiSnapshot(
        state=DebuggerState.STOPPED,
        status="SIGTRAP at breakpoint",
        registers=(RegisterRow("RIP", 0x401000), RegisterRow("RSP", 0x7FFF0000)),
        disasm=DisasmView(
            lines=(
                DisasmLine(0x401000, b"\xcc", "int3", is_current=True, is_cursor=True, is_breakpoint=True),
            ),
            title="test_function",
            cursor_address=0x401000,
            rip_address=0x401000,
        ),
        memory=MemoryView(0x7FFF0000, "RSP", data=b"\x00\x00\x00\x00"),
    )


@pytest.mark.asyncio
async def test_wide_layout_and_stopped_snapshot() -> None:
    controller = FakeController()
    controller.publish(stopped_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.screen.query_one("#disassembly") is not None
        assert app.screen.query_one("#cfg") is not None
        assert app.screen.query_one("#registers") is not None
        assert app.screen.query_one("#symbols") is not None
        assert app.screen.query_one("#memory") is not None


@pytest.mark.asyncio
async def test_narrow_layout_switches_panels_and_keys_dispatch() -> None:
    controller = FakeController()
    controller.publish(stopped_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause()
        await pilot.press("2")
        await pilot.press("b")
        await pilot.press("h")
        await pilot.press("c")
        await pilot.press("s")
        await pilot.pause()
        assert "breakpoint:401000" in controller.calls
        assert "select:401000" in controller.calls or "return_to_rip" in controller.calls
        assert "continue" in controller.calls
        assert "step" in controller.calls


@pytest.mark.asyncio
async def test_running_and_disconnected_clear_data() -> None:
    controller = FakeController()
    app = OnyxApp(controller)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        controller.publish(UiSnapshot(state=DebuggerState.RUNNING, status="running", stale=True,
                                      disasm=stopped_snapshot().disasm,
                                      registers=stopped_snapshot().registers))
        await pilot.pause()
        assert "STALE" in app.screen.query_one("#status").render().plain
        controller.publish(UiSnapshot(state=DebuggerState.DISCONNECTED, status="not connected"))
        await pilot.pause()
        assert "No target data" in app.screen.query_one("#disassembly").render().plain


def navigable_snapshot() -> UiSnapshot:
    return UiSnapshot(
        state=DebuggerState.STOPPED,
        status="stopped",
        registers=(RegisterRow("RIP", 0x401000),),
        disasm=DisasmView(
            lines=(
                DisasmLine(0x401000, b"\x90", "nop", is_current=True, is_cursor=True),
                DisasmLine(0x401001, b"\x90", "nop"),
                DisasmLine(0x401002, b"\xc3", "ret"),
            ),
            title="test_function  0x401000",
            cursor_address=0x401000,
            rip_address=0x401000,
        ),
        symbols=(
            SymbolRow("test_function", 0x401000, 3),
            SymbolRow("helper", 0x401020, 8),
        ),
    )


@pytest.mark.asyncio
async def test_up_down_moves_disassembly_cursor_from_current_line() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("down")
        await pilot.press("home")
        assert controller.calls == [
            "connect",
            "select:401001",
            "return_to_rip",
        ]


@pytest.mark.asyncio
async def test_symbols_panel_enter_selects_highlighted_symbol() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("4")
        await pilot.press("down")
        await pilot.press("enter")
        assert "select:401020" in controller.calls


@pytest.mark.asyncio
async def test_memory_input_submits_address_and_escape_cancels() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("m")
        widget = app.query_one("#memory-input")
        assert widget.display is True
        await pilot.press("8", "0", "0", "0")
        await pilot.press("enter")
        await pilot.pause()
        assert "memory:8000" in controller.calls
        assert widget.display is False
        assert widget.value == ""

        await pilot.press("m")
        assert widget.display is True
        await pilot.press("escape")
        await pilot.pause()
        assert widget.display is False
        memory_calls = [call for call in controller.calls if call.startswith("memory:")]
        assert memory_calls == ["memory:8000"]


@pytest.mark.asyncio
async def test_memory_input_is_disabled_while_running() -> None:
    controller = FakeController()
    controller.publish(UiSnapshot(state=DebuggerState.RUNNING, status="running", stale=True))
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("m")
        await pilot.pause()
        assert app.query_one("#memory-input").display is False
        assert app.focused is None


@pytest.mark.asyncio
async def test_status_renders_target_markup_as_literal_text() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="[bold red]spoofed status[/]",
        )
    )
    app = OnyxApp(controller, auto_connect=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        rendered = app.query_one("#status").render()
        assert "[bold red]spoofed status[/]" in rendered.plain


@pytest.mark.asyncio
async def test_no_connect_starts_disconnected_until_reconnect_key() -> None:
    controller = FakeController()
    app = OnyxApp(controller, auto_connect=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert controller.calls == []
        await pilot.press("r")
        await pilot.pause()
        assert controller.calls == ["reconnect"]


@pytest.mark.asyncio
async def test_panels_render_cfg_edges_memory_annotations_and_error_states() -> None:
    controller = FakeController()
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        controller.publish(
            UiSnapshot(
                state=DebuggerState.STOPPED,
                status="stopped",
                registers=(),
                registers_error="g packet failed",
                disasm=DisasmView(
                    lines=(),
                    title="fn  0x10",
                    message="requested address is misaligned",
                    cursor_address=0x10,
                    rip_address=0x10,
                ),
                cfg=CfgView(
                    function_name="fn",
                    function_address=0x10,
                    blocks=(
                        CfgBlockView(
                            id=0,
                            title="block 0  0x10-0x20",
                            lines=("nop",),
                            edges=(
                                CfgEdgeView("T", "block 1", 1, "taken", "je"),
                            ),
                            is_current=True,
                        ),
                    ),
                    message="note",
                ),
                memory=MemoryView(
                    0x8000,
                    "raw stack memory at RSP",
                    data=b"\x00" * 16,
                    annotations=((0x8000, "fn"),),
                ),
            )
        )
        await pilot.pause()
        assert "misaligned" in app.query_one("#disassembly").render().plain
        cfg_text = app.query_one("#cfg").render().plain
        assert "block 0" in cfg_text and "T: block 1" in cfg_text
        assert "g packet failed" in app.query_one("#registers").render().plain
        memory_text = app.query_one("#memory").render().plain
        assert "fn" in memory_text and "00008000" in memory_text

        controller.publish(
            UiSnapshot(
                state=DebuggerState.STOPPED,
                status="stopped",
                cfg=CfgView(message="CFG unavailable", complete=False),
                memory=MemoryView(
                    0x8000,
                    "memory",
                    data=None,
                    error="unreadable memory at 0x8000",
                ),
            )
        )
        await pilot.pause()
        assert "CFG unavailable" in app.query_one("#cfg").render().plain
        assert "unreadable memory at 0x8000" in app.query_one("#memory").render().plain


@pytest.mark.asyncio
async def test_symbols_panel_clamps_selection_when_symbol_list_shrinks() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("4")
        await pilot.press("down")
        await pilot.press("down")
        await pilot.press("enter")
        assert controller.calls[-1] == "select:401020"
        controller.publish(
            replace(
                navigable_snapshot(),
                symbols=(SymbolRow("test_function", 0x401000, 3),),
            )
        )
        await pilot.pause()
        await pilot.press("enter")
        assert controller.calls[-1] == "select:401000"


@pytest.mark.asyncio
async def test_header_sanitizes_target_derived_status_control_characters() -> None:
    controller = FakeController()
    app = OnyxApp(controller)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        controller.publish(
            UiSnapshot(
                state=DebuggerState.ERROR,
                status="failed\x1b[2Jbad",
                error="failed\x1b[2Jbad",
            )
        )
        await pilot.pause()
        header = app.screen.query_one("#header").render().plain
        status = app.screen.query_one("#status").render().plain
        assert "\x1b" not in header
        assert "\x1b" not in status
        assert "\\x1b" in header
        assert "\\x1b" in status


def test_cli_parser_accepts_no_connect(tmp_path) -> None:
    from baremetal_onyx.__main__ import build_parser

    kernel = tmp_path / "kernel.elf"
    kernel.write_bytes(b"\x7fELF")
    args = build_parser().parse_args(
        ["--kernel", str(kernel), "--host", "127.0.0.1", "--port", "1235",
         "--no-connect"]
    )
    assert str(args.kernel) == str(kernel)
    assert args.port == 1235
    assert args.no_connect is True


def test_cli_parser_rejects_missing_kernel_and_bad_port(tmp_path) -> None:
    from baremetal_onyx.__main__ import build_parser

    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--kernel", str(tmp_path / "missing.elf")])
    kernel = tmp_path / "kernel.elf"
    kernel.write_bytes(b"\x7fELF")
    for bad_port in ("0", "65536", "abc", "-1"):
        with pytest.raises(SystemExit):
            parser.parse_args(["--kernel", str(kernel), "--port", bad_port])
