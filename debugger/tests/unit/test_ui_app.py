"""Textual Pilot tests for the BAREMETAL: ONYX debugger UI."""

from __future__ import annotations

from dataclasses import replace

import pytest
from baremetal_onyx.ui.app import OnyxApp
from baremetal_onyx.view import (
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
    VariableRow,
    WatchpointRow,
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

    async def write_memory(self, address: int | str, data: bytes | str) -> None:
        self.calls.append(f"write_memory:{address}:{data!r}")

    async def write_memory_text(self, text: str) -> None:
        self.calls.append(f"write_memory_text:{text}")

    async def write_register(self, name: str, value: int | str) -> None:
        self.calls.append(f"write_register:{name}:{value!r}")

    async def write_register_text(self, text: str) -> None:
        self.calls.append(f"write_register_text:{text}")

    async def add_watchpoint(
        self, address: int, kind: str = "write", length: int = 8
    ) -> None:
        self.calls.append(f"add_watchpoint:{address:x}:{kind}:{length}")

    async def remove_watchpoint(self, address: int, kind: str = "write") -> None:
        self.calls.append(f"remove_watchpoint:{address:x}:{kind}")

    async def toggle_watchpoint(
        self, address: int, kind: str = "write", length: int = 8
    ) -> None:
        self.calls.append(f"watchpoint:{address:x}:{kind}:{length}")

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
        assert app.screen.query_one("#variables") is not None
        assert app.screen.query_one("#watchpoints") is not None
        assert app.screen.query_one("#write-input") is not None
        assert app.screen.query_one("#register-input") is not None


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
async def test_pageup_pagedown_scroll_memory_view() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="stopped",
            memory=MemoryView(0x1000, "RSP", data=bytes(range(16))),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("pagedown")
        await pilot.pause()
        assert "memory:0000000000001010" in controller.calls
        controller.publish(
            replace(
                controller.snapshot,
                memory=MemoryView(0x1010, "RSP", data=bytes(range(16))),
            )
        )
        await pilot.pause()
        await pilot.press("pageup")
        await pilot.pause()
        # One full view back from the scrolled base.
        assert "memory:0000000000001000" in controller.calls
        controller.publish(
            replace(
                controller.snapshot,
                memory=MemoryView(0x1000, "RSP", data=bytes(range(16))),
            )
        )
        await pilot.pause()
        await pilot.press("pageup")
        await pilot.pause()
        assert "memory:0000000000000ff0" in controller.calls


@pytest.mark.asyncio
async def test_memory_scroll_clamps_at_zero() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.STOPPED,
            status="stopped",
            memory=MemoryView(0x8, "RSP", data=bytes(range(16))),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("pageup")
        await pilot.pause()
        assert "memory:0000000000000000" in controller.calls


@pytest.mark.asyncio
async def test_memory_scroll_is_disabled_while_running() -> None:
    controller = FakeController()
    controller.publish(
        UiSnapshot(
            state=DebuggerState.RUNNING,
            status="running",
            stale=True,
            memory=MemoryView(0x1000, "RSP", data=bytes(range(16))),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        before = list(controller.calls)
        await pilot.press("pageup")
        await pilot.pause()
        assert controller.calls == before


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


@pytest.mark.asyncio
async def test_write_inputs_submit_and_escape_cancels() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()

        await pilot.press("w")
        write_input = app.query_one("#write-input")
        assert write_input.display is True
        assert app.focused is write_input
        write_input.value = "8000 aa bb"
        await pilot.press("enter")
        await pilot.pause()
        assert "write_memory_text:8000 aa bb" in controller.calls
        assert write_input.display is False
        assert write_input.value == ""

        await pilot.press("w")
        assert write_input.display is True
        await pilot.press("escape")
        await pilot.pause()
        assert write_input.display is False
        assert not any(call.startswith("write_memory_text:") for call in controller.calls[:-1])

        await pilot.press("v")
        register_input = app.query_one("#register-input")
        assert register_input.display is True
        assert app.focused is register_input
        register_input.value = "rax=0x1234"
        await pilot.press("enter")
        await pilot.pause()
        assert "write_register_text:rax=0x1234" in controller.calls
        assert register_input.display is False
        assert register_input.value == ""

        await pilot.press("v")
        assert register_input.display is True
        await pilot.press("escape")
        await pilot.pause()
        assert register_input.display is False
        assert controller.calls.count("write_register_text:rax=0x1234") == 1

        # Empty submissions close the input without touching the target.
        await pilot.press("w")
        await pilot.press("enter")
        await pilot.pause()
        assert write_input.display is False
        assert controller.calls.count("write_memory_text:8000 aa bb") == 1


@pytest.mark.asyncio
async def test_watchpoint_key_toggles_at_disassembly_cursor() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("t")
        await pilot.pause()
        assert "watchpoint:401000:write:8" in controller.calls


@pytest.mark.asyncio
async def test_write_and_watchpoint_actions_are_disabled_while_running() -> None:
    controller = FakeController()
    controller.publish(UiSnapshot(state=DebuggerState.RUNNING, status="running", stale=True))
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        calls_before = list(controller.calls)
        await pilot.press("w")
        await pilot.press("v")
        await pilot.press("t")
        await pilot.pause()
        assert app.query_one("#write-input").display is False
        assert app.query_one("#register-input").display is False
        assert app.focused is None
        assert controller.calls == calls_before


@pytest.mark.asyncio
async def test_variables_and_watchpoints_panels_render_rows_and_errors() -> None:
    controller = FakeController()
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        controller.publish(
            UiSnapshot(
                state=DebuggerState.STOPPED,
                status="stopped",
                variables=(
                    VariableRow(
                        "workload_sink",
                        "volatile int32_t",
                        "global",
                        value="-7",
                        address=0x401020,
                        byte_size=4,
                    ),
                    VariableRow(
                        "a",
                        "int32_t",
                        "parameter",
                        value="5",
                        address=0x7FF0,
                        byte_size=4,
                    ),
                    VariableRow(
                        "missing",
                        "int",
                        "local",
                        error="variable location is unavailable at this PC",
                    ),
                    VariableRow("unavailable", "int", "local"),
                ),
                watchpoints=(
                    WatchpointRow(0x401020, "write", 4),
                    WatchpointRow(0x7FF0, "access", 8),
                ),
            )
        )
        await pilot.pause()
        variables_text = app.query_one("#variables").render().plain
        assert "[global] workload_sink: volatile int32_t = -7  @ 0x401020" in variables_text
        assert "[param] a: int32_t = 5  @ 0x7ff0" in variables_text
        assert "<error: variable location is unavailable at this PC>" in variables_text
        assert "<unavailable>" in variables_text
        watchpoints_text = app.query_one("#watchpoints").render().plain
        assert "write  0x0000000000401020  4 byte(s)" in watchpoints_text
        assert "access  0x0000000000007ff0  8 byte(s)" in watchpoints_text

        controller.publish(
            UiSnapshot(
                state=DebuggerState.STOPPED,
                status="stopped",
                variables=(),
                variables_error="cannot inspect DWARF variables: malformed data",
            )
        )
        await pilot.pause()
        assert "malformed data" in app.query_one("#variables").render().plain
        assert "No watchpoints data" in app.query_one("#watchpoints").render().plain

        controller.publish(
            UiSnapshot(state=DebuggerState.RUNNING, status="running", stale=True)
        )
        await pilot.pause()
        assert "STALE" in app.query_one("#variables").render().plain
        assert "STALE" in app.query_one("#watchpoints").render().plain


@pytest.mark.asyncio
async def test_narrow_layout_panels_six_and_seven() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause()
        await pilot.press("6")
        await pilot.pause()
        assert app.query_one("#variables").display is True
        assert app.query_one("#disassembly").display is False
        assert app.query_one("#watchpoints").display is False
        await pilot.press("7")
        await pilot.pause()
        assert app.query_one("#watchpoints").display is True
        assert app.query_one("#variables").display is False
        await pilot.press("1")
        await pilot.pause()
        assert app.active_panel == 1
        assert app.query_one("#disassembly").display is True
        await app.action_next_panel()
        assert app.active_panel == 2
        assert app.query_one("#cfg").display is True


@pytest.mark.asyncio
async def test_narrow_layout_shows_source_panel() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause()
        await pilot.press("9")
        await pilot.pause()
        assert app.active_panel == 9
        assert app.query_one("#source").display is True
        assert app.query_one("#disassembly").display is False
        assert app.query_one("#watchpoints").display is False
        await pilot.press("1")
        await pilot.pause()
        assert app.active_panel == 1
        assert app.query_one("#disassembly").display is True
        assert app.query_one("#source").display is False


@pytest.mark.asyncio
async def test_next_panel_cycles_through_source_and_wraps() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause()
        assert app.active_panel == 1
        # Walk through panels 1..9 via tab, then wrap back to 1.
        for _ in range(9):
            await app.action_next_panel()
            await pilot.pause()
        assert app.active_panel == 1
        # source (panel 9) must be reachable by the cycle.
        app.active_panel = 9
        app._apply_responsive_layout()
        assert app.query_one("#source").display is True
        assert app.query_one("#disassembly").display is False


@pytest.mark.asyncio
async def test_narrow_layout_applies_narrow_class_and_active_side_panel() -> None:
    controller = FakeController()
    controller.publish(navigable_snapshot())
    app = OnyxApp(controller)
    async with app.run_test(size=(60, 20)) as pilot:
        await pilot.pause()
        assert "narrow" in app.query_one("#wide-layout").classes
        await pilot.press("6")
        await pilot.pause()
        assert app.query_one("#variables").display is True
        assert app.query_one("#disassembly").display is False


@pytest.mark.asyncio
async def test_stale_banner_on_cfg_error_branch() -> None:
    controller = FakeController()
    controller.publish(
        replace(
            navigable_snapshot(),
            state=DebuggerState.STOPPED,
            stale=True,
            cfg=CfgView(function_name="test_fn", blocks=(), message="cannot build CFG"),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("2")
        await pilot.pause()
        cfg_text = app.query_one("#cfg").render().plain
        assert "STALE" in cfg_text
        assert "cannot build CFG" in cfg_text


@pytest.mark.asyncio
async def test_stale_banner_on_registers_error_branch() -> None:
    controller = FakeController()
    controller.publish(
        replace(
            navigable_snapshot(),
            state=DebuggerState.STOPPED,
            stale=True,
            registers_error="target register layout has no register: rip",
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        text = app.query_one("#registers").render().plain
        assert "STALE" in text
        assert "no register: rip" in text


@pytest.mark.asyncio
async def test_stale_banner_on_memory_no_data() -> None:
    controller = FakeController()
    controller.publish(
        replace(
            navigable_snapshot(),
            state=DebuggerState.STOPPED,
            stale=True,
            memory=None,
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        text = app.query_one("#memory").render().plain
        assert "STALE — no memory" in text


@pytest.mark.asyncio
async def test_stale_banner_on_variables_no_data() -> None:
    controller = FakeController()
    controller.publish(
        replace(
            navigable_snapshot(),
            state=DebuggerState.STOPPED,
            stale=True,
            variables=(),
        )
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        text = app.query_one("#variables").render().plain
        assert "STALE — no variables" in text
