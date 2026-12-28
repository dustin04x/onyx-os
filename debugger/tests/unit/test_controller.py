"""Unit tests for the async debugger controller.

No QEMU is involved: a duck-typed fake target sits at the controller's target
boundary, and the real symbol/disassembly/CFG code runs against deterministic
code bytes. Target values are never fabricated inside production code; these
tests configure the fake target's replies explicitly.
"""

from __future__ import annotations

import asyncio

import pytest

from baremetal_onyx import controller as controller_module
from baremetal_onyx.controller import (
    DISASM_FALLBACK_BYTES,
    MEMORY_READ_BYTES,
    Controller,
    _stop_status,
)
from baremetal_onyx.dwarf import DwarfError, EvaluatedVariable
from baremetal_onyx.registers import RegisterLayout, RegisterSet, RegisterSpec
from baremetal_onyx.rsp import StopReply
from baremetal_onyx.symbols import Symbol, SymbolTable, SymbolTableError
from baremetal_onyx.target import TargetError, TargetState, Watchpoint
from baremetal_onyx.view import DebuggerState, UiSnapshot


CODE_BASE = 0x1000
STACK_BASE = 0x8000
HELPER_ADDRESS = 0x2000
EXTERNAL_CALLER = 0x1200
MEMORY_BASE = 0x1000
MEMORY_END = 0x9000

# test_function (0x1000, 12 bytes):
#   0x1000: 85 ff             test edi, edi
#   0x1002: 74 06             je   0x100a
#   0x1004: e8 f7 0f 00 00    call 0x2000 (helper)
#   0x1009: c3                ret
#   0x100a: 90                nop
#   0x100b: c3                ret
TEST_FUNCTION_BYTES = bytes.fromhex("85ff7406e8f70f0000c390c3")
# external_caller (0x1200, 6 bytes): 0f 8f fa 0d 00 00 -> jg 0x2000 (helper)
EXTERNAL_CALLER_BYTES = bytes.fromhex("0f8ffa0d0000")

TEST_FUNCTION = Symbol("test_function", CODE_BASE, len(TEST_FUNCTION_BYTES))
HELPER = Symbol("helper", HELPER_ADDRESS, 1)
EXTERNAL = Symbol("external_caller", EXTERNAL_CALLER, len(EXTERNAL_CALLER_BYTES))
DEFAULT_SYMBOLS = (TEST_FUNCTION, HELPER, EXTERNAL)


def _layout() -> RegisterLayout:
    return RegisterLayout(
        (
            RegisterSpec("rax", 64, 0),
            RegisterSpec("rip", 64, 8),
            RegisterSpec("rsp", 64, 16),
            RegisterSpec("rflags", 32, 24),
        )
    )


def _registers(rip: int = CODE_BASE, rsp: int = STACK_BASE) -> RegisterSet:
    return RegisterSet({"rax": 0xAA, "rip": rip, "rsp": rsp, "rflags": 0x46})


def _reply(reason: str, signal: int = 5, **fields: str) -> StopReply:
    return StopReply(
        signal=signal,
        reason=reason,
        thread="1",
        fields={"thread": "1", **fields},
    )


class FakeTarget:
    """Duck-typed target boundary used by the controller tests."""

    def __init__(self) -> None:
        self.layout = _layout()
        self.registers: RegisterSet | None = _registers()
        self.refresh_error: str | None = None
        self.state = TargetState.STOPPED
        self.stop_reply: StopReply | None = _reply("signal")
        self.calls: list[object] = []
        self._breakpoints: dict[int, bytes] = {}
        self._watchpoints: list[Watchpoint] = []

        self.memory = bytearray(MEMORY_END - MEMORY_BASE)
        self.memory[CODE_BASE - MEMORY_BASE : CODE_BASE - MEMORY_BASE + len(TEST_FUNCTION_BYTES)] = TEST_FUNCTION_BYTES
        self.memory[HELPER_ADDRESS - MEMORY_BASE] = 0xC3
        self.memory[
            EXTERNAL_CALLER - MEMORY_BASE : EXTERNAL_CALLER - MEMORY_BASE + len(EXTERNAL_CALLER_BYTES)
        ] = EXTERNAL_CALLER_BYTES
        self.memory[STACK_BASE - MEMORY_BASE : STACK_BASE - MEMORY_BASE + 8] = CODE_BASE.to_bytes(8, "little")
        self.memory[STACK_BASE - MEMORY_BASE + 8 : STACK_BASE - MEMORY_BASE + 16] = HELPER_ADDRESS.to_bytes(8, "little")
        self.memory[STACK_BASE - MEMORY_BASE + 16 : STACK_BASE - MEMORY_BASE + 24] = (0xDEADBEEF).to_bytes(8, "little")
        self.fail_read = False

        self.release = asyncio.Event()
        self.release.set()
        self.step_release = asyncio.Event()
        self.step_release.set()
        self.continue_reply = _reply("breakpoint", swbreak="")
        self.continue_new_rip: int | None = 0x1004
        self.continue_error: Exception | None = None
        self.step_reply = _reply("signal")
        self.step_new_rip: int | None = 0x1002
        self.step_error: Exception | None = None
        self.pause_error: Exception | None = None
        self.breakpoint_error: str | None = None
        self.write_error: str | None = None
        self.register_error: str | None = None
        self.watchpoint_error: str | None = None
        self.detach_error: Exception | None = None

    @property
    def breakpoints(self) -> dict[int, bytes]:
        return dict(self._breakpoints)

    @property
    def watchpoints(self) -> tuple[Watchpoint, ...]:
        return tuple(self._watchpoints)

    @property
    def original_bytes(self) -> dict[int, bytes]:
        return dict(self._breakpoints)

    async def refresh_registers(self) -> RegisterSet:
        self.calls.append("refresh_registers")
        if self.refresh_error is not None:
            raise TargetError(self.refresh_error)
        if self.registers is None:
            raise TargetError("target registers unavailable")
        return self.registers

    async def read_memory(self, address: int, length: int) -> bytes:
        self.calls.append(("read_memory", address, length))
        if self.fail_read:
            raise TargetError(f"target memory read failed at 0x{address:x}")
        start = address - MEMORY_BASE
        if start < 0 or start + length > len(self.memory):
            raise TargetError(f"target memory read failed at 0x{address:x}")
        return bytes(self.memory[start : start + length])

    async def write_memory(self, address: int, data: bytes) -> None:
        payload = bytes(data)
        self.calls.append(("write_memory", address, payload))
        if self.write_error is not None:
            raise TargetError(self.write_error)
        start = address - MEMORY_BASE
        if start < 0 or start + len(payload) > len(self.memory):
            raise TargetError(f"target memory write failed at 0x{address:x}")
        self.memory[start : start + len(payload)] = payload

    async def write_register(self, name: str, value: int) -> None:
        self.calls.append(("write_register", name, value))
        if self.register_error is not None:
            raise TargetError(self.register_error)
        spec = self.layout.spec(name)
        if value < 0 or value >= 1 << spec.bitsize:
            raise TargetError(f"register {name} value does not fit in {spec.bitsize} bits")
        if self.registers is None:
            raise TargetError("target registers unavailable")
        values = self.registers.as_dict()
        values[name] = value
        self.registers = RegisterSet(values)

    async def add_watchpoint(
        self, address: int, kind: str = "write", length: int = 8
    ) -> None:
        self.calls.append(("add_watchpoint", address, kind, length))
        if self.watchpoint_error is not None:
            raise TargetError(self.watchpoint_error)
        normalized = {
            "write": "write",
            "w": "write",
            "watch": "write",
            "read": "read",
            "r": "read",
            "rwatch": "read",
            "access": "access",
            "a": "access",
            "awatch": "access",
        }.get(str(kind).casefold())
        if normalized is None:
            raise ValueError(f"unknown watchpoint kind: {kind!r}")
        if address < 0 or address + length > 1 << 64 or length <= 0:
            raise ValueError("invalid watchpoint range")
        key = (address, normalized)
        if any((wp.address, wp.kind) == key for wp in self._watchpoints):
            return
        self._watchpoints.append(Watchpoint(address, normalized, length))

    async def remove_watchpoint(self, address: int, kind: str = "write") -> None:
        self.calls.append(("remove_watchpoint", address, kind))
        if self.watchpoint_error is not None:
            raise TargetError(self.watchpoint_error)
        aliases = {
            "write": "write", "w": "write", "watch": "write",
            "read": "read", "r": "read", "rwatch": "read",
            "access": "access", "a": "access", "awatch": "access",
        }
        normalized = aliases.get(str(kind).casefold())
        if normalized is None:
            raise ValueError(f"unknown watchpoint kind: {kind!r}")
        self._watchpoints = [
            wp for wp in self._watchpoints
            if not (wp.address == address and wp.kind == normalized)
        ]

    async def add_breakpoint(self, address: int) -> None:
        self.calls.append(("add_breakpoint", address))
        if self.breakpoint_error is not None:
            raise TargetError(self.breakpoint_error)
        start = address - MEMORY_BASE
        self._breakpoints[address] = bytes(self.memory[start : start + 1])

    async def remove_breakpoint(self, address: int) -> None:
        self.calls.append(("remove_breakpoint", address))
        if self.breakpoint_error is not None:
            raise TargetError(self.breakpoint_error)
        self._breakpoints.pop(address, None)

    async def continue_(self) -> StopReply:
        self.calls.append("continue")
        if self.continue_error is not None:
            raise self.continue_error
        await self.release.wait()
        reply = self.continue_reply
        return self._apply_stop(reply, self.continue_new_rip)

    async def step(self) -> StopReply:
        self.calls.append("step")
        if self.step_error is not None:
            raise self.step_error
        await self.step_release.wait()
        return self._apply_stop(self.step_reply, self.step_new_rip)

    async def pause(self) -> None:
        self.calls.append("pause")
        if self.pause_error is not None:
            raise self.pause_error
        self.release.set()

    async def detach(self) -> None:
        self.calls.append("detach")
        if self.detach_error is not None:
            raise self.detach_error
        self.state = TargetState.DETACHED

    def _apply_stop(self, reply: StopReply, new_rip: int | None) -> StopReply:
        self.stop_reply = reply
        if reply.reason in ("exited", "terminated"):
            self.state = TargetState.EXITED
            return reply
        self.state = TargetState.STOPPED
        if self.registers is not None and new_rip is not None:
            values = self.registers.as_dict()
            values["rip"] = new_rip
            self.registers = RegisterSet(values)
        return reply


def install_targets(
    monkeypatch: pytest.MonkeyPatch,
    *targets: FakeTarget | Exception,
) -> list[tuple[str, int, float]]:
    pending = list(targets)
    calls: list[tuple[str, int, float]] = []

    async def fake_connect(
        cls: type,
        host: str,
        port: int,
        *,
        timeout: float = 3.0,
    ) -> FakeTarget:
        calls.append((host, port, timeout))
        if not pending:
            raise AssertionError("unexpected extra Target.connect call")
        item = pending.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(controller_module.Target, "connect", classmethod(fake_connect))
    return calls


def install_symbols(
    monkeypatch: pytest.MonkeyPatch,
    symbols: tuple[Symbol, ...] = DEFAULT_SYMBOLS,
    error: Exception | None = None,
) -> list[str]:
    calls: list[str] = []

    def fake_from_elf(cls: type, path: object) -> SymbolTable:
        calls.append(str(path))
        if error is not None:
            raise error
        return SymbolTable(symbols)

    monkeypatch.setattr(
        controller_module.SymbolTable, "from_elf", classmethod(fake_from_elf)
    )
    return calls


async def settle(
    controller: Controller,
    state: DebuggerState = DebuggerState.STOPPED,
    attempts: int = 100,
) -> UiSnapshot:
    for _ in range(attempts):
        if controller.snapshot.state is state:
            break
        await asyncio.sleep(0)
    assert controller.snapshot.state is state, controller.snapshot
    return controller.snapshot


def connected_controller(
    monkeypatch: pytest.MonkeyPatch,
    target: FakeTarget | None = None,
    symbols: tuple[Symbol, ...] = DEFAULT_SYMBOLS,
) -> tuple[Controller, FakeTarget, list[UiSnapshot]]:
    fake = target or FakeTarget()
    install_symbols(monkeypatch, symbols)
    install_targets(monkeypatch, fake)
    controller = Controller("kernel.elf", host="127.0.0.1", port=4321, timeout=1.5)
    snapshots: list[UiSnapshot] = []
    controller.set_listener(snapshots.append)
    return controller, fake, snapshots


def test_initial_snapshot_is_disconnected_and_does_not_claim_target_data() -> None:
    controller = Controller("missing-kernel.elf")
    assert controller.snapshot.state is DebuggerState.DISCONNECTED
    assert controller.snapshot.status == "not connected"
    assert controller.snapshot.registers == ()
    assert controller.snapshot.disasm is None


@pytest.mark.asyncio
async def test_connect_loads_symbols_and_builds_snapshot_only_from_target_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller, target, snapshots = connected_controller(monkeypatch)
    await controller.connect()

    assert snapshots[0].state is DebuggerState.DISCONNECTED
    assert snapshots[1].state is DebuggerState.CONNECTING
    assert snapshots[1].status == "connecting to 127.0.0.1:4321"
    snapshot = snapshots[-1]
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.status == "stopped at 0x1000 (attach)"

    registers = {row.name: row.value for row in snapshot.registers}
    assert registers == {"RAX": 0xAA, "RIP": 0x1000, "RSP": 0x8000, "RFLAGS": 0x46}
    assert snapshot.registers_error is None

    assert snapshot.disasm is not None
    assert snapshot.disasm.title == "test_function  0x1000"
    assert snapshot.disasm.cursor_address == 0x1000
    assert snapshot.disasm.rip_address == 0x1000
    assert snapshot.disasm.message is None
    assert snapshot.disasm.lines[0].address == 0x1000
    assert snapshot.disasm.lines[0].text == "test edi, edi"
    assert snapshot.disasm.lines[0].raw == b"\x85\xff"
    assert snapshot.disasm.lines[0].is_current
    assert snapshot.disasm.lines[0].is_cursor
    assert snapshot.disasm.lines[0].is_breakpoint is False

    assert [(row.name, row.address) for row in snapshot.symbols] == [
        ("test_function", CODE_BASE),
        ("external_caller", EXTERNAL_CALLER),
        ("helper", HELPER_ADDRESS),
    ]

    assert snapshot.cfg is not None
    assert snapshot.cfg.function_name == "test_function"
    assert snapshot.cfg.function_address == CODE_BASE
    assert snapshot.cfg.complete is True
    assert len(snapshot.cfg.blocks) == 3
    assert snapshot.cfg.blocks[0].is_current
    assert not snapshot.cfg.blocks[1].is_current
    all_lines = [line for block in snapshot.cfg.blocks for line in block.lines]
    assert any("call" in line and "helper" in line for line in all_lines)
    taken = snapshot.cfg.blocks[0].edges
    assert [edge.label for edge in taken] == ["T", "F"]
    assert taken[0].source == "je"
    assert taken[0].target_text == "block 2 (test_function+0xa) @ 0x100a"
    assert taken[1].target_text == "block 1 (test_function+0x4) @ 0x1004"
    assert taken[0].target_block == 2 and taken[1].target_block == 1

    assert snapshot.memory is not None
    assert snapshot.memory.base == STACK_BASE
    assert snapshot.memory.source == "raw stack memory at RSP"
    assert snapshot.memory.error is None
    assert snapshot.memory.data is not None
    assert len(snapshot.memory.data) == MEMORY_READ_BYTES
    assert snapshot.memory.data[:8] == CODE_BASE.to_bytes(8, "little")
    assert snapshot.memory.annotations == (
        (STACK_BASE, "test_function"),
        (STACK_BASE + 8, "helper"),
    )


@pytest.mark.asyncio
async def test_connect_failure_and_exited_target_enter_error_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_symbols(monkeypatch)
    install_targets(monkeypatch, TargetError("connection refused"))
    controller = Controller("kernel.elf")
    await controller.connect()
    assert controller.snapshot.state is DebuggerState.ERROR
    assert controller.snapshot.status == "connection failed"
    assert controller.snapshot.error == "connection refused"

    exited = FakeTarget()
    exited.stop_reply = StopReply(
        signal=0, reason="exited", thread="1", fields={"thread": "1"}, exit_code=7
    )
    exited.state = TargetState.EXITED
    install_targets(monkeypatch, exited)
    controller = Controller("kernel.elf")
    await controller.connect()
    assert controller.snapshot.state is DebuggerState.ERROR
    assert controller.snapshot.status == "target exited"
    assert "code 7" in (controller.snapshot.error or "")
    assert exited.calls == []


@pytest.mark.asyncio
async def test_connect_without_symbols_fails_without_touching_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connect_calls = install_targets(monkeypatch, FakeTarget())
    controller = Controller("missing-kernel.elf")
    await controller.connect()
    assert connect_calls == []
    assert controller.snapshot.state is DebuggerState.ERROR
    assert controller.snapshot.status == "cannot connect"
    assert "cannot load kernel symbols from missing-kernel.elf" in (
        controller.snapshot.error or ""
    )


@pytest.mark.asyncio
async def test_connect_with_symbol_load_error_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_symbols(monkeypatch, error=SymbolTableError("not an ELF file"))
    controller = Controller("kernel.elf")
    await controller.connect()
    assert controller.snapshot.state is DebuggerState.ERROR
    assert "not an ELF file" in (controller.snapshot.error or "")


@pytest.mark.asyncio
async def test_connect_passes_configured_endpoint_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    calls = install_targets(monkeypatch, target)
    install_symbols(monkeypatch)
    controller = Controller("kernel.elf", host="10.0.0.5", port=5678, timeout=4.5)
    await controller.connect()
    assert calls == [("10.0.0.5", 5678, 4.5)]
    assert controller.snapshot.state is DebuggerState.STOPPED


@pytest.mark.asyncio
async def test_continue_marks_stale_immediately_and_publishes_stop_after_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.release.clear()
    controller, _, snapshots = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.continue_()
    running = controller.snapshot
    assert running.state is DebuggerState.RUNNING
    assert running.status == "running"
    assert running.stale is True
    assert running.registers  # previous real data is retained and marked stale
    await asyncio.sleep(0)  # let the spawned run task issue the real continue
    assert target.calls.count("continue") == 1

    # While running, only pause is accepted; other operations are no-ops.
    await controller.continue_()
    await controller.step()
    await controller.toggle_breakpoint(0x1004)
    await controller.select_address(0x1004)
    await controller.set_memory_address("helper")
    assert target.calls.count("continue") == 1
    assert "step" not in target.calls
    assert controller.snapshot.state is DebuggerState.RUNNING

    target.release.set()
    snapshot = await settle(controller)
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.status == "SIGTRAP breakpoint at 0x1004"
    registers = {row.name: row.value for row in snapshot.registers}
    assert registers["RIP"] == 0x1004
    assert snapshot.disasm is not None
    assert snapshot.disasm.rip_address == 0x1004
    assert any(line.is_current and line.address == 0x1004 for line in snapshot.disasm.lines)
    assert any(s.state is DebuggerState.RUNNING for s in snapshots)
    assert snapshots[-1] is snapshot


@pytest.mark.asyncio
async def test_pause_interrupts_running_target_and_consumes_paused_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.release.clear()
    target.continue_reply = _reply("signal", signal=2)
    target.continue_new_rip = 0x1002
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.pause()  # no-op while stopped
    assert "pause" not in target.calls

    await controller.continue_()
    assert controller.snapshot.state is DebuggerState.RUNNING
    await controller.pause()
    assert "pause" in target.calls
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.status == "paused (SIGINT) at 0x1002"
    registers = {row.name: row.value for row in snapshot.registers}
    assert registers["RIP"] == 0x1002


@pytest.mark.asyncio
async def test_continue_failure_enters_error_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.continue_error = TargetError("target disappeared")
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    await controller.continue_()
    snapshot = await settle(controller, DebuggerState.ERROR)
    assert snapshot.status == "continue failed"
    assert snapshot.error == "target disappeared"


@pytest.mark.asyncio
async def test_step_publishes_new_rip_and_errors_are_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.step()
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.status == "SIGTRAP at 0x1002"
    registers = {row.name: row.value for row in snapshot.registers}
    assert registers["RIP"] == 0x1002
    assert snapshot.disasm is not None
    assert snapshot.disasm.cursor_address == 0x1002
    assert snapshot.disasm.rip_address == 0x1002
    current = [line for line in snapshot.disasm.lines if line.is_current]
    assert [line.text for line in current] == ["je 0x100a"]

    target.step_error = TargetError("step rejected")
    await controller.step()
    assert controller.snapshot.state is DebuggerState.ERROR
    assert controller.snapshot.status == "step failed"
    assert controller.snapshot.error == "step rejected"


@pytest.mark.asyncio
async def test_toggle_breakpoint_adds_removes_and_preserves_original_byte(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.toggle_breakpoint(0x1009)
    assert 0x1009 in target.breakpoints
    assert target.original_bytes[0x1009] == b"\xc3"
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    flagged = [line for line in snapshot.disasm.lines if line.is_breakpoint]
    assert [line.address for line in flagged] == [0x1009]
    assert flagged[0].text == "ret"  # original instruction, not a 0xCC stub

    await controller.toggle_breakpoint(0x1009)
    assert 0x1009 not in target.breakpoints
    snapshot = controller.snapshot
    assert not any(line.is_breakpoint for line in snapshot.disasm.lines)

    target.breakpoint_error = "cannot write breakpoint"
    await controller.toggle_breakpoint(0x1009)
    assert controller.snapshot.state is DebuggerState.STOPPED
    assert controller.snapshot.status == "breakpoint update failed: cannot write breakpoint"
    assert 0x1009 not in target.breakpoints


@pytest.mark.asyncio
async def test_select_address_and_return_to_rip_move_cursor_without_changing_rip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.select_address(0x100a)
    snapshot = controller.snapshot
    assert snapshot.disasm is not None
    assert snapshot.disasm.title == "test_function  0x1000"
    assert snapshot.disasm.cursor_address == 0x100a
    assert snapshot.disasm.rip_address == 0x1000
    cursor = [line for line in snapshot.disasm.lines if line.is_cursor]
    assert [line.address for line in cursor] == [0x100a]
    current = [line for line in snapshot.disasm.lines if line.is_current]
    assert [line.address for line in current] == [0x1000]

    await controller.select_address(0x1500)  # no containing symbol: fallback window
    snapshot = controller.snapshot
    assert snapshot.disasm is not None
    assert snapshot.disasm.title == "0x1500"
    assert snapshot.disasm.cursor_address == 0x1500
    assert snapshot.disasm.rip_address == 0x1000
    assert snapshot.disasm.lines[0].address == 0x1500
    assert snapshot.disasm.lines[0].is_cursor
    assert not any(line.is_current for line in snapshot.disasm.lines)
    assert ("read_memory", 0x1500, DISASM_FALLBACK_BYTES) in target.calls

    await controller.return_to_rip()
    snapshot = controller.snapshot
    assert snapshot.disasm is not None
    assert snapshot.disasm.cursor_address == 0x1000
    assert snapshot.disasm.rip_address == 0x1000
    assert any(line.is_cursor and line.is_current for line in snapshot.disasm.lines)


@pytest.mark.asyncio
async def test_cfg_for_function_with_external_branch_reports_resolved_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.registers = _registers(rip=EXTERNAL_CALLER)
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    snapshot = controller.snapshot
    assert snapshot.cfg is not None
    assert snapshot.cfg.function_name == "external_caller"
    assert snapshot.cfg.complete is True
    edges = snapshot.cfg.blocks[0].edges
    assert any(
        edge.kind == "external" and edge.target_text == "helper (0x2000)"
        for edge in edges
    )


@pytest.mark.asyncio
async def test_cfg_reports_unavailable_when_rip_has_no_symbol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.registers = _registers(rip=0x1600)
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    snapshot = controller.snapshot
    assert snapshot.cfg is not None
    assert snapshot.cfg.complete is False
    assert snapshot.cfg.blocks == ()
    assert "no function symbol contains RIP" in (snapshot.cfg.message or "")
    assert snapshot.disasm is not None
    assert snapshot.disasm.title == "0x1600"


@pytest.mark.asyncio
async def test_breakpoints_in_other_functions_do_not_break_disasm_or_cfg(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    # Breakpoints live in two different functions at the same time. Their
    # original bytes must only overlay the bytes being decoded, not fail the
    # disassembly or CFG views.
    await controller.toggle_breakpoint(CODE_BASE)
    await controller.toggle_breakpoint(EXTERNAL_CALLER)
    assert set(target.breakpoints) == {CODE_BASE, EXTERNAL_CALLER}

    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.disasm is not None
    assert snapshot.disasm.message is None
    assert snapshot.disasm.lines[0].address == CODE_BASE
    assert snapshot.disasm.lines[0].text == "test edi, edi"
    assert snapshot.disasm.lines[0].is_breakpoint is True

    assert snapshot.cfg is not None
    assert snapshot.cfg.complete is True
    assert snapshot.cfg.message is None


@pytest.mark.asyncio
async def test_continue_during_in_flight_step_serializes_instead_of_racing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.step_release.clear()
    controller, _, snapshots = connected_controller(monkeypatch, target)
    await controller.connect()

    step_task = asyncio.create_task(controller.step())
    await asyncio.sleep(0)
    assert target.calls.count("step") == 1
    assert controller.snapshot.state is DebuggerState.STOPPED

    continue_task = asyncio.create_task(controller.continue_())
    await asyncio.sleep(0)
    # The step holds the operation lock; continue must not issue a concurrent
    # target request while the step is still waiting for its reply.
    assert "continue" not in target.calls
    assert controller.snapshot.state is DebuggerState.STOPPED

    target.step_release.set()
    await step_task
    await continue_task
    snapshot = await settle(controller)
    assert target.calls.count("step") == 1
    assert target.calls.count("continue") == 1
    assert [call for call in target.calls if call == "continue"] == ["continue"]
    assert not any(s.state is DebuggerState.ERROR for s in snapshots)
    assert snapshot.state is DebuggerState.STOPPED


@pytest.mark.asyncio
async def test_disasm_and_cfg_read_failures_are_shown_not_faked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.fail_read = True
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.disasm is not None
    assert snapshot.disasm.lines == ()
    assert "cannot read target memory at 0x1000" in (snapshot.disasm.message or "")
    assert snapshot.cfg is not None
    assert snapshot.cfg.complete is False
    assert "cannot read function bytes for test_function" in (
        snapshot.cfg.message or ""
    )
    assert snapshot.memory is not None
    assert snapshot.memory.data is None
    assert "unreadable memory at 0x8000" in (snapshot.memory.error or "")


@pytest.mark.asyncio
async def test_registers_unavailable_keeps_snapshot_honest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.registers = None
    target.refresh_error = "g packet failed"
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.registers == ()
    assert snapshot.registers_error == "g packet failed"
    assert snapshot.disasm is None
    assert snapshot.cfg is None
    assert snapshot.memory is not None
    assert snapshot.memory.data is None
    assert "RSP unavailable" in (snapshot.memory.error or "")


@pytest.mark.asyncio
async def test_memory_address_accepts_symbols_hex_and_reports_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.set_memory_address("helper")
    memory = controller.snapshot.memory
    assert memory is not None
    assert memory.base == HELPER_ADDRESS
    assert memory.source == "memory at symbol helper"
    assert memory.data is not None and memory.data[0] == 0xC3

    await controller.set_memory_address(" 0x8000 ")
    memory = controller.snapshot.memory
    assert memory is not None
    assert memory.base == 0x8000
    assert memory.source == "memory at 0x8000"
    assert memory.data is not None and len(memory.data) == MEMORY_READ_BYTES
    assert memory.annotations == (
        (STACK_BASE, "test_function"),
        (STACK_BASE + 8, "helper"),
    )

    await controller.set_memory_address("no_such_symbol")
    memory = controller.snapshot.memory
    assert memory is not None
    assert memory.data is None
    assert "cannot resolve memory address or symbol" in (memory.error or "")
    assert controller.snapshot.state is DebuggerState.STOPPED

    await controller.set_memory_address("")
    assert "memory address input is empty" in (
        controller.snapshot.memory.error or ""
    )

    await controller.set_memory_address("10000000000000000")  # > 64-bit
    assert "out of 64-bit range" in (controller.snapshot.memory.error or "")

    await controller.set_memory_address("not-in-memory")
    assert "cannot resolve" in (controller.snapshot.memory.error or "")

    target.fail_read = True
    await controller.set_memory_address("0x1000")
    memory = controller.snapshot.memory
    assert memory is not None
    assert memory.data is None
    assert "unreadable memory at 0x1000" in (memory.error or "")


@pytest.mark.asyncio
async def test_disconnect_clears_target_and_reconnect_reattaches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = FakeTarget()
    second = FakeTarget()
    second.registers = _registers(rip=0x100a)
    install_symbols(monkeypatch)
    calls = install_targets(monkeypatch, first, second)
    controller = Controller("kernel.elf", host="127.0.0.1", port=9999)
    await controller.connect()
    await controller.select_address(0x1004)

    await controller.disconnect()
    assert first.state is TargetState.DETACHED
    assert first.calls[-1] == "detach"
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.DISCONNECTED
    assert snapshot.status == "disconnected"
    assert snapshot.registers == ()
    assert snapshot.disasm is None
    assert snapshot.cfg is None
    assert snapshot.symbols == ()
    assert snapshot.memory is None
    assert snapshot.error is None
    assert snapshot.stale is False

    await controller.reconnect()
    assert len(calls) == 2
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.disasm is not None
    assert snapshot.disasm.rip_address == 0x100a
    assert snapshot.disasm.cursor_address == 0x100a  # cursor reset to new RIP


@pytest.mark.asyncio
async def test_connect_replaces_existing_target_and_detach_errors_are_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = FakeTarget()
    second = FakeTarget()
    first.detach_error = TargetError("peer already dropped")
    install_symbols(monkeypatch)
    install_targets(monkeypatch, first, second)
    controller = Controller("kernel.elf")
    await controller.connect()
    await controller.connect()
    assert "detach" in first.calls
    assert controller.snapshot.state is DebuggerState.STOPPED


@pytest.mark.asyncio
async def test_pause_failure_enters_error_and_shutdown_detaches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.release.clear()
    target.pause_error = TargetError("interrupt rejected")
    controller, _, snapshots = connected_controller(monkeypatch, target)
    await controller.connect()
    await controller.continue_()
    await controller.pause()
    assert controller.snapshot.state is DebuggerState.ERROR
    assert controller.snapshot.status == "pause failed"
    assert controller.snapshot.error == "interrupt rejected"

    target.release.set()
    await settle(controller, DebuggerState.STOPPED)

    listener_calls: list[UiSnapshot] = []
    controller.set_listener(listener_calls.append)
    await controller.shutdown()
    assert target.state is TargetState.DETACHED
    assert controller.snapshot.state is DebuggerState.DISCONNECTED
    assert [snapshot.state for snapshot in listener_calls] == [
        DebuggerState.DISCONNECTED
    ]
    # The listener is cleared by shutdown, so later operations notify nobody.
    await controller.disconnect()
    assert len(listener_calls) == 1


@pytest.mark.asyncio
async def test_operations_are_noops_while_disconnected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controller = Controller("missing-kernel.elf")
    await controller.continue_()
    await controller.pause()
    await controller.step()
    await controller.toggle_breakpoint(0x1000)
    await controller.select_address(0x1000)
    await controller.return_to_rip()
    await controller.set_memory_address("0x1000")
    await controller.disconnect()
    assert controller.snapshot.state is DebuggerState.DISCONNECTED


@pytest.mark.parametrize(
    ("reply", "rip", "initial", "expected"),
    [
        (None, 0x1000, False, "stopped at 0x1000"),
        (None, None, False, "stopped at unknown address"),
        (_reply("breakpoint"), 0x1000, False, "SIGTRAP breakpoint at 0x1000"),
        (
            _reply("watchpoint", watch="8000"),
            0x1000,
            False,
            "SIGTRAP watchpoint at 0x8000",
        ),
        (
            _reply("rwatchpoint", rwatch="8008"),
            0x1000,
            False,
            "SIGTRAP rwatchpoint at 0x8008",
        ),
        (
            _reply("awatchpoint", awatch="8010"),
            0x1000,
            False,
            "SIGTRAP awatchpoint at 0x8010",
        ),
        (
            _reply("watchpoint", watch="not-hex"),
            0x1000,
            False,
            "SIGTRAP watchpoint at 0x1000",
        ),
        (_reply("paused", signal=2), 0x1000, False, "paused (SIGINT) at 0x1000"),
        (
            StopReply(signal=0, reason="exited", thread="1", fields={}, exit_code=3),
            0x1000,
            False,
            "target exited code 3",
        ),
        (
            StopReply(signal=0, reason="terminated", thread="1", fields={}),
            0x1000,
            False,
            "target terminated",
        ),
        (_reply("signal", signal=5), 0x1000, True, "stopped at 0x1000 (attach)"),
        (_reply("signal", signal=5), 0x1000, False, "SIGTRAP at 0x1000"),
        (_reply("signal", signal=2), 0x1000, False, "paused (SIGINT) at 0x1000"),
        (_reply("signal", signal=11), 0x1000, False, "signal 11 at 0x1000"),
        (_reply("other"), 0x1000, False, "other at 0x1000"),
    ],
)
def test_stop_status_describes_real_stop_replies(
    reply: StopReply | None, rip: int | None, initial: bool, expected: str
) -> None:
    assert _stop_status(reply, rip, initial=initial) == expected


@pytest.mark.asyncio
async def test_write_memory_updates_target_and_reports_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.write_memory("helper", b"\x90\x91")
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.status == "wrote 2 bytes at 0x2000"
    assert target.memory[HELPER_ADDRESS - MEMORY_BASE : HELPER_ADDRESS - MEMORY_BASE + 2] == b"\x90\x91"
    assert snapshot.memory is not None
    assert snapshot.memory.base == HELPER_ADDRESS
    assert snapshot.memory.data is not None and snapshot.memory.data[:2] == b"\x90\x91"

    await controller.write_memory(0x8000, "0xde 0xad")
    assert target.memory[STACK_BASE - MEMORY_BASE : STACK_BASE - MEMORY_BASE + 2] == b"\xde\xad"
    assert controller.snapshot.status == "wrote 2 bytes at 0x8000"

    await controller.write_memory_text("8000 01 02,0x03")
    assert target.memory[STACK_BASE - MEMORY_BASE : STACK_BASE - MEMORY_BASE + 3] == b"\x01\x02\x03"
    assert controller.snapshot.status == "wrote 3 bytes at 0x8000"

    calls_before = len(target.calls)
    for bad_text, message in (
        ("", "input must be"),
        ("0x8000", "input must be"),
        ("0x8000 zz", "invalid hexadecimal"),
        ("0x8000 abc", "even number"),
        ("not-a-symbol 00", "cannot resolve"),
        ("10000000000000000 00", "64-bit"),
    ):
        await controller.write_memory_text(bad_text)
        assert "memory write failed" in controller.snapshot.status
        assert message in controller.snapshot.status
    assert len(target.calls) == calls_before

    for address, data in ((0x8000, b""), (0x8000, "nothex"), (-1, b"\x00")):
        await controller.write_memory(address, data)
        assert "memory write failed" in controller.snapshot.status
    assert len(target.calls) == calls_before

    target.write_error = "write protected"
    await controller.write_memory(0x8000, b"\xaa")
    assert controller.snapshot.state is DebuggerState.STOPPED
    assert controller.snapshot.status == "memory write failed: write protected"
    assert target.memory[STACK_BASE - MEMORY_BASE] == 0x01


@pytest.mark.asyncio
async def test_write_register_updates_readback_and_rejects_bad_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.write_register("RIP", "0x1004")
    snapshot = controller.snapshot
    registers = {row.name: row.value for row in snapshot.registers}
    assert registers["RIP"] == 0x1004
    assert snapshot.status == "wrote register rip = 0x1004"
    assert target.registers is not None and target.registers["rip"] == 0x1004

    await controller.write_register("rax", 123)
    assert target.registers is not None and target.registers["rax"] == 123
    assert controller.snapshot.status == "wrote register rax = 0x7b"

    await controller.write_register_text("rsp=0x9000")
    registers = {row.name: row.value for row in controller.snapshot.registers}
    assert registers["RSP"] == 0x9000
    assert controller.snapshot.status == "wrote register rsp = 0x9000"

    await controller.write_register_text("rax 0xff")
    assert target.registers is not None and target.registers["rax"] == 0xFF

    calls_before = len(target.calls)
    for bad_text, message in (
        ("", "must be"),
        ("rax", "must be"),
        ("=1", "must include name and value"),
        ("rax=", "must include name and value"),
        ("rax=zz", "cannot parse"),
    ):
        await controller.write_register_text(bad_text)
        assert "register write failed" in controller.snapshot.status
        assert message in controller.snapshot.status
    assert len(target.calls) == calls_before

    await controller.write_register("", 1)
    assert "register write failed" in controller.snapshot.status
    await controller.write_register("rax", "not-a-number")
    assert "register write failed" in controller.snapshot.status
    await controller.write_register("rflags", 1 << 32)
    assert "does not fit" in controller.snapshot.status
    await controller.write_register("missing", 1)
    assert "no register" in controller.snapshot.status
    assert len(target.calls) == calls_before + 2

    target.register_error = "register write rejected"
    await controller.write_register("rax", 5)
    assert controller.snapshot.status == "register write failed: register write rejected"
    registers = {row.name: row.value for row in controller.snapshot.registers}
    assert registers["RAX"] == 0xFF


@pytest.mark.asyncio
async def test_watchpoint_add_remove_toggle_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    assert controller.snapshot.watchpoints == ()

    await controller.add_watchpoint(0x8000, "write", 8)
    rows = controller.snapshot.watchpoints
    assert [(row.address, row.kind, row.length) for row in rows] == [
        (0x8000, "write", 8)
    ]
    assert controller.snapshot.status == "watchpoint set: write at 0x8000 (8 bytes)"

    await controller.add_watchpoint(HELPER_ADDRESS, "rwatch", 4)
    rows = controller.snapshot.watchpoints
    assert [(row.address, row.kind, row.length) for row in rows] == [
        (0x8000, "write", 8),
        (HELPER_ADDRESS, "read", 4),
    ]

    await controller.toggle_watchpoint(0x8000, "write", 8)
    assert [row.address for row in controller.snapshot.watchpoints] == [HELPER_ADDRESS]
    assert controller.snapshot.status == "watchpoint removed: write at 0x8000"

    await controller.toggle_watchpoint(0x8000, "access", 2)
    rows = controller.snapshot.watchpoints
    assert [(row.address, row.kind, row.length) for row in rows] == [
        (HELPER_ADDRESS, "read", 4),
        (0x8000, "access", 2),
    ]

    await controller.remove_watchpoint(HELPER_ADDRESS, "read")
    assert [row.address for row in controller.snapshot.watchpoints] == [0x8000]
    assert controller.snapshot.status == "watchpoint removed: read at 0x2000"

    calls_before = len(target.calls)
    target.watchpoint_error = "no debug registers"
    await controller.add_watchpoint(0x9000, "write", 8)
    assert controller.snapshot.status == (
        "watchpoint update failed: no debug registers"
    )
    await controller.remove_watchpoint(0x8000, "write")
    assert controller.snapshot.status == (
        "watchpoint update failed: no debug registers"
    )
    await controller.toggle_watchpoint(0x8000, "write", 8)
    assert controller.snapshot.status == (
        "watchpoint update failed: no debug registers"
    )
    assert [row.address for row in controller.snapshot.watchpoints] == [0x8000]
    # The fake target records each rejected call, but none changed state.
    assert len(target.calls) == calls_before + 3

    target.watchpoint_error = None
    await controller.add_watchpoint(0x9000, "bogus", 8)
    assert "unknown watchpoint kind" in controller.snapshot.status
    await controller.add_watchpoint(0x9000, "write", 0)
    assert "invalid watchpoint range" in controller.snapshot.status


@pytest.mark.asyncio
async def test_watchpoint_stop_reply_status_uses_watch_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.continue_reply = _reply("watchpoint", watch="8000")
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    await controller.continue_()
    snapshot = await settle(controller)
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.status == "SIGTRAP watchpoint at 0x8000"


class FakeDwarfInfo:
    def __init__(
        self,
        rows: tuple[EvaluatedVariable, ...] = (),
        *,
        error: Exception | None = None,
    ) -> None:
        self.rows = rows
        self.error = error
        self.calls: list[tuple[int, RegisterSet, object]] = []

    async def inspect_at(self, pc: int, registers: RegisterSet, read_memory: object):
        self.calls.append((pc, registers, read_memory))
        if self.error is not None:
            raise self.error
        return self.rows


def install_dwarf(
    monkeypatch: pytest.MonkeyPatch,
    info: FakeDwarfInfo | Exception,
) -> list[str]:
    calls: list[str] = []

    def fake_from_elf(cls: type, path: object) -> FakeDwarfInfo:
        calls.append(str(path))
        if isinstance(info, Exception):
            raise info
        return info

    monkeypatch.setattr(
        controller_module.DwarfInfo, "from_elf", classmethod(fake_from_elf)
    )
    return calls


@pytest.mark.asyncio
async def test_snapshot_includes_dwarf_variable_rows_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = (
        EvaluatedVariable(
            "workload_sink",
            "volatile int32_t",
            "global",
            value="-7",
            address=0x8000,
            byte_size=4,
        ),
        EvaluatedVariable(
            "missing",
            "int",
            "local",
            error="variable location is unavailable at this PC",
        ),
    )
    dwarf = FakeDwarfInfo(rows)
    calls = install_dwarf(monkeypatch, dwarf)
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    assert calls == ["kernel.elf"]
    snapshot = controller.snapshot
    assert snapshot.variables_error is None
    assert len(snapshot.variables) == 2
    first = snapshot.variables[0]
    assert (first.name, first.type_name, first.scope) == (
        "workload_sink",
        "volatile int32_t",
        "global",
    )
    assert first.value == "-7"
    assert first.address == 0x8000 and first.byte_size == 4
    assert snapshot.variables[1].error == (
        "variable location is unavailable at this PC"
    )
    assert len(dwarf.calls) == 1
    pc, registers, reader = dwarf.calls[0]
    assert pc == CODE_BASE
    assert registers["rip"] == CODE_BASE
    assert reader == target.read_memory

    dwarf.error = DwarfError("malformed location list")
    await controller.select_address(0x1004)
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.variables == ()
    assert snapshot.variables_error == (
        "cannot inspect DWARF variables: malformed location list"
    )


@pytest.mark.asyncio
async def test_missing_debug_info_is_surfaced_without_hiding_target_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_dwarf(monkeypatch, DwarfError("no .debug_info section"))
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.variables == ()
    assert snapshot.variables_error is not None
    assert "no .debug_info section" in snapshot.variables_error
    assert snapshot.registers


@pytest.mark.asyncio
async def test_new_operations_are_noops_while_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    target.release.clear()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    await controller.continue_()
    calls_before = len(target.calls)
    await controller.write_memory(0x8000, b"\xaa")
    await controller.write_memory_text("8000 aa")
    await controller.write_register("rax", 1)
    await controller.write_register_text("rax=1")
    await controller.add_watchpoint(0x8000)
    await controller.remove_watchpoint(0x8000)
    await controller.toggle_watchpoint(0x8000)
    assert len(target.calls) == calls_before
    assert controller.snapshot.state is DebuggerState.RUNNING
    target.release.set()
    await settle(controller)


@pytest.mark.asyncio
async def test_pause_while_stopped_is_a_noop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    calls_before = len(target.calls)
    await controller.pause()
    assert "pause" not in [call for call in target.calls[calls_before:]]
    assert controller.snapshot.state is DebuggerState.STOPPED


@pytest.mark.asyncio
async def test_watchpoint_aliases_via_controller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    await controller.add_watchpoint(0x8000, "w", 8)
    await controller.add_watchpoint(0x9000, "rwatch", 4)
    await controller.add_watchpoint(0xa000, "awatch", 2)
    rows = controller.snapshot.watchpoints
    assert [(row.address, row.kind, row.length) for row in rows] == [
        (0x8000, "write", 8),
        (0x9000, "read", 4),
        (0xa000, "access", 2),
    ]

    await controller.toggle_watchpoint(0x8000, "watch", 8)
    assert [row.address for row in controller.snapshot.watchpoints] == [
        0x9000,
        0xa000,
    ]
    await controller.toggle_watchpoint(0x8000, "access", 8)
    assert [row.address for row in controller.snapshot.watchpoints] == [
        0x9000,
        0xa000,
        0x8000,
    ]

    await controller.remove_watchpoint(0x9000, "r")
    assert [row.address for row in controller.snapshot.watchpoints] == [0xa000, 0x8000]


@pytest.mark.asyncio
async def test_select_address_rejects_bool_negative_and_out_of_range_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()

    for bad in (True, -1, 1 << 64, "not-a-number"):
        await controller.select_address(bad)  # type: ignore[arg-type]
        assert "address selection failed" in controller.snapshot.status

    assert controller.snapshot.state is DebuggerState.STOPPED
    await controller.select_address(0x1004)
    assert controller.snapshot.state is DebuggerState.STOPPED
    registers = {row.name: row.value for row in controller.snapshot.registers}
    assert registers.get("RIP") == CODE_BASE


@pytest.mark.asyncio
async def test_dwarf_unexpected_exception_propagates_rather_than_being_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_dwarf(monkeypatch, FakeDwarfInfo(error=RuntimeError("unexpected DWARF failure")))
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    with pytest.raises(RuntimeError, match="unexpected DWARF failure"):
        await controller.connect()


@pytest.mark.asyncio
async def test_dwarf_handled_error_becomes_variables_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_dwarf(monkeypatch, FakeDwarfInfo(error=DwarfError("malformed debug info")))
    target = FakeTarget()
    controller, _, _ = connected_controller(monkeypatch, target)
    await controller.connect()
    assert controller.snapshot.state is DebuggerState.STOPPED
    assert controller.snapshot.variables_error is not None
    assert "cannot inspect DWARF variables: malformed debug info" in controller.snapshot.variables_error
