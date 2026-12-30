"""Real-QEMU integration tests for the BAREMETAL: ONYX debugger.

Every value asserted here is read from the live QEMU target or from the built
kernel ELF. No target mocks are used.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from baremetal_onyx.cfg import build_cfg_from_bytes
from baremetal_onyx.controller import Controller
from baremetal_onyx.dwarf import DwarfInfo
from baremetal_onyx.symbols import SymbolTable
from baremetal_onyx.target import Target, TargetState
from baremetal_onyx.ui.app import OnyxApp
from baremetal_onyx.view import DebuggerState, UiSnapshot
from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from elftools.elf.elffile import ELFFile
from tests.integration.qemu_harness import QemuHarness

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
KERNEL_ELF = REPO_ROOT / "build" / "kernel.elf"
HIGHER_HALF_BASE = 0xFFFFFFFF80000000


@pytest.fixture(scope="module")
def booted_target():
    assert KERNEL_ELF.is_file(), f"kernel ELF not found: {KERNEL_ELF}"
    with QemuHarness(marker="workload started") as instance:
        yield instance


def elf_bytes_at(address: int, length: int) -> bytes:
    with KERNEL_ELF.open("rb") as stream:
        elf = ELFFile(stream)
        for segment in elf.iter_segments():
            if segment["p_type"] != "PT_LOAD":
                continue
            start = int(segment["p_vaddr"])
            file_size = int(segment["p_filesz"])
            if start <= address and address + length <= start + file_size:
                stream.seek(int(segment["p_offset"]) + (address - start))
                data = stream.read(length)
                assert len(data) == length
                return data
    raise AssertionError(
        f"ELF range 0x{address:x}+{length} is not backed by file bytes"
    )


def elf_symbol_address(name: str) -> tuple[int, int]:
    """Read a data symbol's address and size from the built kernel ELF."""
    with KERNEL_ELF.open("rb") as stream:
        elf = ELFFile(stream)
        symtab = elf.get_section_by_name(".symtab")
        assert symtab is not None, "kernel ELF has no .symtab"
        for entry in symtab.iter_symbols():  # type: ignore[attr-defined]
            if entry.name == name:
                return int(entry["st_value"]), int(entry["st_size"])
    raise AssertionError(f"ELF symbol {name!r} not found")


def register_value(snapshot: UiSnapshot, name: str) -> int:
    for row in snapshot.registers:
        if row.name == name:
            return int(row.value)
    raise AssertionError(f"register {name} missing from snapshot")


async def wait_for(
    predicate,
    *,
    timeout: float = 8.0,
    what: str = "condition",
) -> UiSnapshot:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return predicate.result
        await asyncio.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


class WaitForStop:
    """Callable predicate capturing the observed snapshot for ``wait_for``."""

    def __init__(
        self,
        controller: Controller,
        *,
        rip: int | None = None,
        status_contains: str | None = None,
    ) -> None:
        self.controller = controller
        self.rip = rip
        self.status_contains = status_contains
        self.result: UiSnapshot | None = None

    def __call__(self) -> bool:
        snapshot = self.controller.snapshot
        if snapshot.state is not DebuggerState.STOPPED:
            return False
        if self.rip is not None and register_value(snapshot, "RIP") != self.rip:
            return False
        if self.status_contains is not None and self.status_contains not in snapshot.status:
            return False
        self.result = snapshot
        return True


class WaitForState:
    def __init__(self, controller: Controller, state: DebuggerState) -> None:
        self.controller = controller
        self.state = state
        self.result: UiSnapshot | None = None

    def __call__(self) -> bool:
        snapshot = self.controller.snapshot
        if snapshot.state is not self.state:
            return False
        self.result = snapshot
        return True


class WaitForValue:
    def __init__(self, getter, predicate) -> None:
        self.getter = getter
        self.predicate = predicate
        self.result = None

    def __call__(self) -> bool:
        value = self.getter()
        if self.predicate(value):
            self.result = value
            return True
        return False


def rendered_text(widget) -> str:
    renderable = widget.render()
    return renderable.plain if hasattr(renderable, "plain") else str(renderable)


@pytest.mark.asyncio
async def test_attach_decodes_registers_and_matches_memory_to_elf(
    booted_target,
) -> None:
    target = await Target.connect(
        booted_target.host, booted_target.port, timeout=5.0
    )
    try:
        assert target.state is TargetState.STOPPED
        registers = target.registers
        assert registers is not None
        rip = registers.rip
        assert HIGHER_HALF_BASE <= rip < HIGHER_HALF_BASE + (1 << 30)
        assert registers["rsp"] >= HIGHER_HALF_BASE
        assert "rflags" in registers or "eflags" in registers

        live = await target.read_memory(rip, 16)
        assert live == elf_bytes_at(rip, 16)
        decoder = Cs(CS_ARCH_X86, CS_MODE_64)
        instructions = list(decoder.disasm(live, rip))
        assert instructions, "Capstone failed to decode real bytes at RIP"
        assert instructions[0].address == rip

        symbols = SymbolTable.from_elf(KERNEL_ELF)
        for name in ("test_function", "workload_loop", "kmain"):
            symbol = symbols.lookup_name(name)
            assert symbol is not None and symbol.size > 0
            live_bytes = await target.read_memory(symbol.address, symbol.size)
            assert live_bytes == elf_bytes_at(symbol.address, symbol.size), name
    finally:
        await target.detach()


@pytest.mark.asyncio
async def test_live_breakpoint_continue_step_rehit_remove_and_pause(
    booted_target,
) -> None:
    symbols = SymbolTable.from_elf(KERNEL_ELF)
    test_function = symbols.lookup_name("test_function")
    assert test_function is not None

    controller = Controller(
        str(KERNEL_ELF), booted_target.host, booted_target.port, timeout=5.0
    )
    await controller.connect()
    try:
        attach = controller.snapshot
        assert attach.state is DebuggerState.STOPPED
        assert "attach" in attach.status
        assert register_value(attach, "RIP") >= HIGHER_HALF_BASE
        assert attach.symbols and attach.disasm is not None

        # Anchor the disassembly window on test_function so the inline
        # breakpoint marker is visible before running.
        await controller.select_address(test_function.address)
        await controller.toggle_breakpoint(test_function.address)
        breakpoint_snapshot = controller.snapshot
        assert breakpoint_snapshot.disasm is not None
        flagged = [
            line for line in breakpoint_snapshot.disasm.lines if line.is_breakpoint
        ]
        assert [line.address for line in flagged] == [test_function.address]
        assert flagged[0].raw == elf_bytes_at(test_function.address, len(flagged[0].raw))

        await controller.continue_()
        stopped = await wait_for(
            WaitForStop(
                controller,
                rip=test_function.address,
                status_contains="breakpoint",
            ),
            what="breakpoint hit",
        )
        assert stopped.status == f"SIGTRAP breakpoint at 0x{test_function.address:x}"
        assert stopped.cfg is not None
        assert stopped.cfg.function_name == "test_function"
        assert stopped.disasm is not None
        assert stopped.disasm.rip_address == test_function.address
        current = [line for line in stopped.disasm.lines if line.is_current]
        assert len(current) == 1 and current[0].address == test_function.address
        assert current[0].raw == elf_bytes_at(
            test_function.address, len(current[0].raw)
        )
        first_instruction_size = len(current[0].raw)

        await controller.step()
        stepped = controller.snapshot
        assert stepped.state is DebuggerState.STOPPED
        stepped_rip = register_value(stepped, "RIP")
        assert stepped_rip == test_function.address + first_instruction_size
        assert stepped.status == f"SIGTRAP at 0x{stepped_rip:x}"
        assert stepped.disasm is not None
        assert stepped.disasm.rip_address == stepped_rip

        # The workload loop calls test_function repeatedly, so continuing must
        # hit the still-active breakpoint again.
        await controller.continue_()
        rehit = await wait_for(
            WaitForStop(
                controller,
                rip=test_function.address,
                status_contains="breakpoint",
            ),
            what="breakpoint re-hit",
        )
        assert "breakpoint" in rehit.status

        await controller.toggle_breakpoint(test_function.address)
        removed = controller.snapshot
        assert removed.disasm is not None
        assert not any(line.is_breakpoint for line in removed.disasm.lines)

        await controller.continue_()
        await wait_for(
            WaitForState(controller, DebuggerState.RUNNING), what="running state"
        )
        await asyncio.sleep(0.1)
        assert controller.snapshot.state is DebuggerState.RUNNING

        await controller.pause()
        paused = controller.snapshot
        assert paused.state is DebuggerState.STOPPED
        assert paused.status.startswith("paused (SIGINT) at 0x")
        assert register_value(paused, "RIP") >= HIGHER_HALF_BASE
    finally:
        await controller.shutdown()


@pytest.mark.asyncio
async def test_detach_from_stopped_and_running_then_reconnect_without_stale_breakpoints(
    booted_target,
) -> None:
    symbols = SymbolTable.from_elf(KERNEL_ELF)
    test_function = symbols.lookup_name("test_function")
    assert test_function is not None

    controller = Controller(
        str(KERNEL_ELF), booted_target.host, booted_target.port, timeout=5.0
    )
    await controller.connect()
    try:
        # Detach from STOPPED with an active breakpoint.
        await controller.toggle_breakpoint(test_function.address)
        await controller.disconnect()
        assert controller.snapshot.state is DebuggerState.DISCONNECTED
        assert controller.snapshot.disasm is None

        # Reconnect: the breakpoint must be gone, so continuing does not stop at
        # test_function and the live target can still be paused.
        await controller.connect()
        attached = controller.snapshot
        assert attached.state is DebuggerState.STOPPED
        if attached.disasm is not None:
            assert not any(line.is_breakpoint for line in attached.disasm.lines)
        await controller.continue_()
        await wait_for(
            WaitForState(controller, DebuggerState.RUNNING), what="running state"
        )
        await asyncio.sleep(0.1)
        assert controller.snapshot.state is DebuggerState.RUNNING
        await controller.pause()
        assert "paused (SIGINT)" in controller.snapshot.status

        # Detach directly from RUNNING (with a breakpoint set): cleanup must
        # interrupt, remove breakpoints, detach and leave the controller usable.
        await controller.toggle_breakpoint(test_function.address)
        await controller.continue_()
        await asyncio.sleep(0)
        assert controller.snapshot.state is DebuggerState.RUNNING
        await controller.disconnect()
        assert controller.snapshot.state is DebuggerState.DISCONNECTED

        await controller.connect()
        assert controller.snapshot.state is DebuggerState.STOPPED
        assert register_value(controller.snapshot, "RIP") >= HIGHER_HALF_BASE
        if controller.snapshot.disasm is not None:
            assert not any(
                line.is_breakpoint for line in controller.snapshot.disasm.lines
            )
        await controller.disconnect()
    finally:
        await controller.shutdown()


@pytest.mark.asyncio
async def test_abrupt_socket_drop_does_not_wedge_qemu_stub(booted_target) -> None:
    reader, writer = await asyncio.open_connection(
        booted_target.host, booted_target.port
    )
    try:
        writer.write(b"$?#3f")
        await writer.drain()
        await asyncio.wait_for(reader.read(64), timeout=5.0)
        # Abort the transport without sending D (detach) or closing cleanly.
        transport = writer.transport
        assert transport is not None
        transport.abort()
    finally:
        writer.close()

    controller = Controller(
        str(KERNEL_ELF), booted_target.host, booted_target.port, timeout=5.0
    )
    await controller.connect()
    try:
        snapshot = controller.snapshot
        assert snapshot.state is DebuggerState.STOPPED
        rip = register_value(snapshot, "RIP")
        assert HIGHER_HALF_BASE <= rip < HIGHER_HALF_BASE + (1 << 30)
        assert snapshot.disasm is not None
        assert snapshot.cfg is not None
    finally:
        await controller.shutdown()


@pytest.mark.asyncio
async def test_live_cfg_for_test_function_and_workload_loop_follows_rip(
    booted_target,
) -> None:
    symbols = SymbolTable.from_elf(KERNEL_ELF)
    test_function = symbols.lookup_name("test_function")
    workload_loop = symbols.lookup_name("workload_loop")
    assert test_function is not None and workload_loop is not None

    # Derive a loop-block entry address from the ELF's real bytes, then use a
    # breakpoint there to stop the live target inside the workload loop.
    loop_elf_cfg = build_cfg_from_bytes(
        elf_bytes_at(workload_loop.address, workload_loop.size),
        workload_loop,
        symbols=symbols,
    )
    assert loop_elf_cfg.available and loop_elf_cfg.complete
    goto_blocks = [
        block
        for block in loop_elf_cfg.blocks
        if any(edge.kind == "goto" for edge in block.edges)
    ]
    assert goto_blocks, "workload_loop ELF CFG has no goto block"
    loop_block = goto_blocks[0]

    controller = Controller(
        str(KERNEL_ELF), booted_target.host, booted_target.port, timeout=5.0
    )
    await controller.connect()
    try:
        await controller.toggle_breakpoint(test_function.address)
        await controller.continue_()
        stopped = await wait_for(
            WaitForStop(controller, rip=test_function.address),
            what="test_function breakpoint",
        )
        assert stopped.cfg is not None
        assert stopped.cfg.function_name == "test_function"
        assert stopped.cfg.complete is True
        assert stopped.cfg.function_address == test_function.address
        edge_labels = {
            edge.label
            for block in stopped.cfg.blocks
            for edge in block.edges
        }
        assert {"T", "F"} <= edge_labels
        current_blocks = [block for block in stopped.cfg.blocks if block.is_current]
        assert len(current_blocks) == 1
        initial_block_id = current_blocks[0].id

        # Two single-steps execute `test` then the conditional `je`, leaving the
        # entry block; the highlighted CFG block must follow the real RIP.
        await controller.step()
        await controller.step()
        stepped = controller.snapshot
        assert stepped.cfg is not None
        stepped_rip = register_value(stepped, "RIP")
        current = [block for block in stepped.cfg.blocks if block.is_current]
        assert len(current) == 1
        assert current[0].id != initial_block_id
        assert (
            current[0].title is not None
            and register_value(stepped, "RIP") == stepped_rip
        )
        start_hex = current[0].title.split("0x", 1)[1].split("-", 1)[0]
        end_hex = current[0].title.split("-0x", 1)[1].split(" ", 1)[0]
        assert int(start_hex, 16) <= stepped_rip < int(end_hex, 16)

        await controller.toggle_breakpoint(test_function.address)
        await controller.toggle_breakpoint(loop_block.start)
        await controller.continue_()
        loop_snapshot = await wait_for(
            WaitForStop(controller, rip=loop_block.start),
            what="workload_loop breakpoint",
        )
        assert loop_snapshot.cfg is not None
        assert loop_snapshot.cfg.function_name == "workload_loop"
        assert loop_snapshot.cfg.complete is True
        assert loop_snapshot.cfg.function_address == workload_loop.address
        loop_edges = {
            edge.kind
            for block in loop_snapshot.cfg.blocks
            for edge in block.edges
        }
        assert "goto" in loop_edges
        loop_current = [
            block for block in loop_snapshot.cfg.blocks if block.is_current
        ]
        assert len(loop_current) == 1
        start_hex = loop_current[0].title.split("0x", 1)[1].split("-", 1)[0]
        end_hex = loop_current[0].title.split("-0x", 1)[1].split(" ", 1)[0]
        assert int(start_hex, 16) <= loop_block.start < int(end_hex, 16)
        assert any("call" in line for block in loop_snapshot.cfg.blocks for line in block.lines)
        await controller.toggle_breakpoint(loop_block.start)
    finally:
        await controller.shutdown()


@pytest.mark.asyncio
async def test_live_memory_and_register_writes_restore_and_dwarf_variables(
    booted_target,
) -> None:
    sink_address, sink_size = elf_symbol_address("workload_sink")
    counter_address, counter_size = elf_symbol_address("workload_counter")
    assert sink_size == 4 and counter_size == 8

    target = await Target.connect(
        booted_target.host, booted_target.port, timeout=5.0
    )
    try:
        original_sink = await target.read_memory(sink_address, sink_size)
        marker_sink = bytes(byte ^ 0xFF for byte in original_sink)
        assert marker_sink != original_sink
        restored_memory = False
        try:
            await target.write_memory(sink_address, marker_sink)
            assert await target.read_memory(sink_address, sink_size) == marker_sink
            await target.write_memory(sink_address, original_sink)
            restored_memory = True
            assert await target.read_memory(sink_address, sink_size) == original_sink
        finally:
            if not restored_memory and target.state is TargetState.STOPPED:
                await target.write_memory(sink_address, original_sink)

        registers = target.registers
        assert registers is not None
        original_rax = registers["rax"]
        original_r10 = registers["r10"]
        marker_rax = original_rax ^ 0x5A5A5A5A5A5A5A5A
        marker_r10 = original_r10 ^ 0xA5A5A5A5A5A5A5A5
        restored_registers = False
        try:
            await target.write_register("rax", marker_rax)
            assert target.registers is not None
            assert target.registers["rax"] == marker_rax

            await target.write_registers({"rax": marker_rax, "r10": marker_r10})
            assert target.registers["rax"] == marker_rax
            assert target.registers["r10"] == marker_r10

            await target.write_registers({"rax": original_rax, "r10": original_r10})
            restored_registers = True
            assert target.registers["rax"] == original_rax
            assert target.registers["r10"] == original_r10
        finally:
            if not restored_registers and target.state is TargetState.STOPPED:
                await target.write_registers({"rax": original_rax, "r10": original_r10})

        original_counter = await target.read_memory(counter_address, counter_size)
        dwarf = DwarfInfo.from_elf(KERNEL_ELF)
        live_registers = target.registers
        assert live_registers is not None
        evaluated = await dwarf.inspect_at(
            live_registers.rip, live_registers, target.read_memory
        )
        by_name = {variable.name: variable for variable in evaluated}

        sink = by_name["workload_sink"]
        assert sink.error is None
        assert sink.address == sink_address
        assert sink.byte_size == sink_size
        assert sink.scope == "global"
        assert sink.value is not None
        assert int(sink.value) == int.from_bytes(
            original_sink, "little", signed=True
        )

        counter = by_name["workload_counter"]
        assert counter.error is None
        assert counter.address == counter_address
        assert counter.byte_size == counter_size
        assert counter.value is not None
        assert int(counter.value) == int.from_bytes(
            original_counter, "little", signed=False
        )
    finally:
        await target.detach()


@pytest.mark.asyncio
async def test_live_controller_writes_watchpoint_and_variable_snapshot(
    booted_target,
) -> None:
    sink_address, sink_size = elf_symbol_address("workload_sink")
    assert sink_size == 4
    counter_address, counter_size = elf_symbol_address("workload_counter")
    assert counter_size == 8

    controller = Controller(
        str(KERNEL_ELF), booted_target.host, booted_target.port, timeout=5.0
    )
    await controller.connect()
    memory_restored = False
    register_restored = False
    original_rax: int | None = None
    original_sink: bytes | None = None
    try:
        snapshot = controller.snapshot
        assert snapshot.state is DebuggerState.STOPPED
        assert snapshot.variables_error is None
        sink_row = next(
            row for row in snapshot.variables if row.name == "workload_sink"
        )
        assert sink_row.error is None
        assert sink_row.address == sink_address
        assert sink_row.byte_size == sink_size
        assert sink_row.value is not None
        original_sink = int(sink_row.value).to_bytes(
            sink_size, "little", signed=True
        )
        marker_sink = bytes(byte ^ 0x3C for byte in original_sink)
        assert marker_sink != original_sink

        await controller.write_memory(sink_address, marker_sink)
        assert controller.snapshot.status == (
            f"wrote {sink_size} bytes at 0x{sink_address:x}"
        )
        sink_row = next(
            row
            for row in controller.snapshot.variables
            if row.name == "workload_sink"
        )
        assert sink_row.value == str(
            int.from_bytes(marker_sink, "little", signed=True)
        )
        await controller.write_memory(sink_address, original_sink)
        memory_restored = True
        assert controller.snapshot.status == (
            f"wrote {sink_size} bytes at 0x{sink_address:x}"
        )
        sink_row = next(
            row
            for row in controller.snapshot.variables
            if row.name == "workload_sink"
        )
        assert sink_row.value == str(
            int.from_bytes(original_sink, "little", signed=True)
        )

        original_rax = register_value(controller.snapshot, "RAX")
        marker_rax = original_rax ^ 0x0F0F0F0F0F0F0F0F
        await controller.write_register("rax", marker_rax)
        assert controller.snapshot.status == (
            f"wrote register rax = 0x{marker_rax:x}"
        )
        assert register_value(controller.snapshot, "RAX") == marker_rax
        await controller.write_register("rax", original_rax)
        register_restored = True
        assert controller.snapshot.status == (
            f"wrote register rax = 0x{original_rax:x}"
        )
        assert register_value(controller.snapshot, "RAX") == original_rax

        await controller.toggle_watchpoint(sink_address, "write", sink_size)
        snapshot = controller.snapshot
        assert snapshot.status == (
            f"watchpoint set: write at 0x{sink_address:x} ({sink_size} bytes)"
        )
        assert [
            (row.address, row.kind, row.length) for row in snapshot.watchpoints
        ] == [(sink_address, "write", sink_size)]

        await controller.continue_()
        stopped = await wait_for(
            WaitForStop(controller, status_contains="watchpoint"),
            what="hardware watchpoint stop",
        )
        assert stopped.state is DebuggerState.STOPPED
        assert stopped.status == (
            f"SIGTRAP watchpoint at 0x{sink_address:x}"
        )
        assert [
            (row.address, row.kind, row.length) for row in stopped.watchpoints
        ] == [(sink_address, "write", sink_size)]
        counter_row = next(
            row for row in stopped.variables if row.name == "workload_counter"
        )
        assert counter_row.error is None
        assert counter_row.value is not None
        assert counter_address == counter_row.address
        live_counter = await controller._target.read_memory(
            counter_address, counter_size
        )
        assert int(counter_row.value) == int.from_bytes(
            live_counter, "little", signed=False
        )

        await controller.toggle_watchpoint(sink_address, "write", sink_size)
        assert controller.snapshot.status == (
            f"watchpoint removed: write at 0x{sink_address:x}"
        )
        assert controller.snapshot.watchpoints == ()
    finally:
        try:
            if controller.snapshot.state is DebuggerState.STOPPED:
                if not memory_restored and original_sink is not None:
                    await controller.write_memory(sink_address, original_sink)
                if not register_restored and original_rax is not None:
                    await controller.write_register("rax", original_rax)
                if any(
                    row.address == sink_address for row in controller.snapshot.watchpoints
                ):
                    await controller.remove_watchpoint(sink_address, "write")
        finally:
            await controller.shutdown()


@pytest.mark.asyncio
async def test_live_textual_pilot_breakpoint_continue_and_step(
    booted_target,
) -> None:
    symbols = SymbolTable.from_elf(KERNEL_ELF)
    test_function = symbols.lookup_name("test_function")
    assert test_function is not None
    assert test_function.name == "test_function"

    controller = Controller(
        str(KERNEL_ELF), booted_target.host, booted_target.port, timeout=5.0
    )
    app = OnyxApp(controller)
    async with app.run_test(size=(140, 45)) as pilot:
        await wait_for(
            WaitForState(controller, DebuggerState.STOPPED), what="app auto-connect"
        )
        await pilot.pause()
        header_text = rendered_text(app.query_one("#header"))
        assert "STOPPED" in header_text
        disasm_text = rendered_text(app.query_one("#disassembly"))
        assert "0x" in disasm_text

        # Move the disassembly cursor to test_function and toggle a breakpoint
        # with the real UI key.
        await controller.select_address(test_function.address)
        assert controller.snapshot.disasm is not None
        assert controller.snapshot.disasm.title.startswith("test_function")
        await pilot.press("b")
        await wait_for(
            WaitForValue(
                lambda: any(
                    line.is_breakpoint and line.address == test_function.address
                    for line in (controller.snapshot.disasm.lines if controller.snapshot.disasm else ())
                ),
                bool,
            ),
            what="breakpoint marker",
        )
        await pilot.pause()
        assert "test_function" in rendered_text(app.query_one("#disassembly"))

        await pilot.press("c")
        stopped = await wait_for(
            WaitForStop(
                controller,
                rip=test_function.address,
                status_contains="breakpoint",
            ),
            what="breakpoint stop in UI flow",
        )
        await pilot.pause()
        assert "breakpoint" in stopped.status
        header_text = rendered_text(app.query_one("#header"))
        assert "STOPPED" in header_text and "breakpoint" in header_text
        current_address = test_function.address
        assert stopped.disasm is not None
        current = [line for line in stopped.disasm.lines if line.is_current]
        assert len(current) == 1 and current[0].address == current_address

        await pilot.press("s")
        snapshot = await wait_for(
            WaitForValue(
                lambda: (
                    controller.snapshot
                    if controller.snapshot.state is DebuggerState.STOPPED
                    and register_value(controller.snapshot, "RIP") != current_address
                    else None
                ),
                lambda snapshot: snapshot is not None,
            ),
            what="step update in UI flow",
        )
        assert snapshot is not None and snapshot.disasm is not None
        new_rip = register_value(snapshot, "RIP")
        assert new_rip != current_address
        await pilot.pause()
        disasm_text = rendered_text(app.query_one("#disassembly"))
        assert f"{new_rip:016x}" in disasm_text
        registers_text = rendered_text(app.query_one("#registers"))
        assert "RIP" in registers_text

        await controller.shutdown()
        await pilot.pause()
        assert "DISCONNECTED" in rendered_text(app.query_one("#header"))
