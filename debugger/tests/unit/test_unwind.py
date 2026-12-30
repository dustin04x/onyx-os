"""Unit tests for stage-1 frame-pointer unwinding and controller integration.

These tests use synthetic memory at the I/O boundary only; production code
always reads live target memory through the supplied reader.
"""

from __future__ import annotations

import pytest
from baremetal_onyx import controller as controller_module
from baremetal_onyx.controller import Controller
from baremetal_onyx.dwarf import CfaRow, CfiFunction, DwarfInfo
from baremetal_onyx.registers import (
    RegisterLayout,
    RegisterSet,
    RegisterSpec,
)
from baremetal_onyx.rsp import StopReply
from baremetal_onyx.symbols import Symbol, SymbolTable
from baremetal_onyx.target import TargetError, TargetState
from baremetal_onyx.unwind import (
    CFI_UNWIND_METHOD,
    FRAME_RECORD_BYTES,
    MAX_DEPTH,
    MAX_FRAME_READ_BYTES,
    CfiUnwinder,
    FramePointerUnwinder,
    UnwindResult,
)
from baremetal_onyx.view import DebuggerState, StackFrame


class SparseMemory:
    """Test-only byte store with explicit read failures and read logging."""

    def __init__(self) -> None:
        self._bytes: dict[int, int] = {}
        self.reads: list[tuple[int, int]] = []
        self.fail_addresses: set[int] = set()
        self.short_addresses: set[int] = set()

    def write_u64(self, address: int, value: int) -> None:
        for offset, byte in enumerate(value.to_bytes(8, "little")):
            self._bytes[address + offset] = byte

    def write_bytes(self, address: int, data: bytes) -> None:
        for offset, byte in enumerate(data):
            self._bytes[address + offset] = byte

    async def read_memory(self, address: int, length: int) -> bytes:
        self.reads.append((address, length))
        if address in self.fail_addresses:
            raise TargetError(f"target memory read failed at 0x{address:x}")
        if address in self.short_addresses:
            return bytes(max(0, length - 1))
        data = bytearray()
        for offset in range(length):
            current = address + offset
            if current not in self._bytes:
                raise TargetError(f"unmapped target memory at 0x{current:x}")
            data.append(self._bytes[current])
        return bytes(data)


def _symbols() -> SymbolTable:
    return SymbolTable(
        (
            Symbol("inner", 0x1000, 0x20),
            Symbol("caller", 0x2000, 0x10),
            Symbol("next_func", 0x2010, 0x10),
            Symbol("middle", 0x3000, 0x30),
            Symbol("outer", 0x4000, 0x40),
            Symbol("top", 0x5000, 0x50),
        )
    )


def _registers(
    rip: int,
    rbp: int | None = 0,
    rsp: int = 0x7FF0,
) -> RegisterSet:
    values = {"rip": rip, "rsp": rsp}
    if rbp is not None:
        values["rbp"] = rbp
    return RegisterSet(values)


def _put_frame(
    memory: SparseMemory,
    rbp: int,
    saved_rbp: int,
    return_address: int,
) -> None:
    memory.write_u64(rbp, saved_rbp)
    memory.write_u64(rbp + 8, return_address)


@pytest.mark.asyncio
async def test_single_frame_uses_live_rip_and_exact_symbol_lookup() -> None:
    memory = SparseMemory()
    unwinder = FramePointerUnwinder(_symbols())

    result = await unwinder.unwind(
        _registers(0x1004, rbp=0), memory.read_memory
    )

    assert result == UnwindResult(
        frames=(
            StackFrame(
                index=0,
                address=0x1004,
                function_name="inner",
                function_address=0x1000,
                source=None,
                unwind_method="fp",
            ),
        ),
        error=None,
    )
    frame = result.frames[0]
    assert frame.is_current
    assert frame.source is None
    assert memory.reads == []


@pytest.mark.asyncio
async def test_multi_frame_chain_walks_rbp_records_in_order() -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0x8020, 0x3010)  # caller: middle
    _put_frame(memory, 0x8020, 0x8040, 0x4020)  # caller: outer
    _put_frame(memory, 0x8040, 0x8060, 0x5030)  # caller: top
    _put_frame(memory, 0x8060, 0, 0x9000)  # caller in unmapped code, chain end
    unwinder = FramePointerUnwinder(_symbols())

    result = await unwinder.unwind(
        _registers(0x1004, rbp=0x8000), memory.read_memory
    )

    assert result.error is None
    assert [frame.index for frame in result.frames] == [0, 1, 2, 3, 4]
    assert [frame.address for frame in result.frames] == [
        0x1004,
        0x3010,
        0x4020,
        0x5030,
        0x9000,
    ]
    assert [frame.function_name for frame in result.frames] == [
        "inner",
        "middle",
        "outer",
        "top",
        None,
    ]
    assert [frame.function_address for frame in result.frames] == [
        0x1000,
        0x3000,
        0x4000,
        0x5000,
        None,
    ]
    assert all(frame.unwind_method == "fp" for frame in result.frames)
    assert all(frame.source is None for frame in result.frames)
    assert memory.reads == [
        (0x8000, FRAME_RECORD_BYTES),
        (0x8020, FRAME_RECORD_BYTES),
        (0x8040, FRAME_RECORD_BYTES),
        (0x8060, FRAME_RECORD_BYTES),
    ]


@pytest.mark.asyncio
async def test_caller_symbol_lookup_uses_return_address_minus_one() -> None:
    memory = SparseMemory()
    # 0x2010 is the exact start of next_func, but the call site belongs to
    # caller, which ends at 0x2010 exclusively.
    _put_frame(memory, 0x8000, 0, 0x2010)
    symbols = _symbols()
    direct = symbols.resolve(0x2010)
    assert direct is not None and direct.symbol.name == "next_func"
    unwinder = FramePointerUnwinder(symbols)

    result = await unwinder.unwind(
        _registers(0x1004, rbp=0x8000), memory.read_memory
    )

    assert result.error is None
    assert len(result.frames) == 2
    caller = result.frames[1]
    assert caller.index == 1
    assert not caller.is_current
    assert caller.address == 0x2010
    assert caller.function_name == "caller"
    assert caller.function_address == 0x2000


@pytest.mark.asyncio
async def test_zero_rbp_register_terminates_cleanly_without_reads() -> None:
    memory = SparseMemory()

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0), memory.read_memory
    )

    assert result.error is None
    assert len(result.frames) == 1
    assert result.frames[0].function_name == "inner"
    assert memory.reads == []


@pytest.mark.asyncio
async def test_zero_saved_rbp_stops_after_recording_real_caller() -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0, 0x3010)

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0x8000), memory.read_memory
    )

    assert result.error is None
    assert [frame.function_name for frame in result.frames] == [
        "inner",
        "middle",
    ]
    assert len(memory.reads) == 1


@pytest.mark.asyncio
async def test_zero_return_address_terminates_without_caller_frame() -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0x8020, 0)

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0x8000), memory.read_memory
    )

    assert result.error is None
    assert len(result.frames) == 1
    assert result.frames[0].function_name == "inner"


@pytest.mark.asyncio
async def test_cycle_detection_returns_partial_frames_and_error() -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0x8020, 0x3010)
    _put_frame(memory, 0x8020, 0x8000, 0x4020)

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0x8000), memory.read_memory
    )

    assert [frame.function_name for frame in result.frames] == [
        "inner",
        "middle",
        "outer",
    ]
    assert result.error is not None
    assert "cycle" in result.error
    assert "0x8000" in result.error


@pytest.mark.asyncio
async def test_non_monotonic_frame_pointer_returns_partial_frames_and_error() -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0x4000, 0x3010)

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0x8000), memory.read_memory
    )

    assert [frame.function_name for frame in result.frames] == [
        "inner",
        "middle",
    ]
    assert result.error is not None
    assert "monotonic" in result.error


@pytest.mark.asyncio
async def test_depth_cap_bounds_frames_and_reads() -> None:
    memory = SparseMemory()
    base = 0x10000
    for step in range(MAX_DEPTH + 20):
        rbp = base + step * 0x10
        _put_frame(memory, rbp, rbp + 0x10, 0x3010)

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=base), memory.read_memory
    )

    assert len(result.frames) == MAX_DEPTH
    assert [frame.index for frame in result.frames] == list(range(MAX_DEPTH))
    assert result.error is not None
    assert "depth" in result.error.lower()
    assert len(memory.reads) == MAX_DEPTH - 1
    assert all(
        length <= MAX_FRAME_READ_BYTES for _, length in memory.reads
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rbp", "message"),
    [
        (0x8001, "aligned"),
        (0x0001_0000_0000_0000, "canonical"),
        ((1 << 64) - 8, "end of the address space"),
    ],
)
async def test_unaligned_and_invalid_rbp_returns_frame_zero_and_error(
    rbp: int, message: str
) -> None:
    memory = SparseMemory()

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=rbp), memory.read_memory
    )

    assert len(result.frames) == 1
    assert result.frames[0].function_name == "inner"
    assert result.error is not None
    assert message in result.error
    assert memory.reads == []


@pytest.mark.asyncio
async def test_mid_chain_read_failure_returns_partial_frames_and_error() -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0x8020, 0x3010)
    memory.fail_addresses.add(0x8020)

    result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0x8000), memory.read_memory
    )

    assert [frame.function_name for frame in result.frames] == [
        "inner",
        "middle",
    ]
    assert result.error is not None
    assert "memory read failed" in result.error
    assert "0x8020" in result.error


@pytest.mark.asyncio
async def test_short_read_and_non_canonical_return_do_not_fabricate_frames() -> None:
    short_memory = SparseMemory()
    _put_frame(short_memory, 0x8000, 0x8020, 0x3010)
    short_memory.short_addresses.add(0x8000)
    short_result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0x8000), short_memory.read_memory
    )
    assert len(short_result.frames) == 1
    assert short_result.error is not None
    assert "expected 16 bytes" in short_result.error

    bad_return_memory = SparseMemory()
    _put_frame(bad_return_memory, 0x8000, 0x8020, 1 << 48)
    bad_return_result = await FramePointerUnwinder(_symbols()).unwind(
        _registers(0x1004, rbp=0x8000), bad_return_memory.read_memory
    )
    assert len(bad_return_result.frames) == 1
    assert bad_return_result.error is not None
    assert "non-canonical return address" in bad_return_result.error


@pytest.mark.asyncio
async def test_no_registers_or_missing_registers_returns_error_not_exception() -> None:
    memory = SparseMemory()
    unwinder = FramePointerUnwinder(_symbols())

    no_registers = await unwinder.unwind(None, memory.read_memory)
    assert no_registers.frames == ()
    assert no_registers.error is not None
    assert "registers are unavailable" in no_registers.error

    no_rip = await unwinder.unwind(
        RegisterSet({"rsp": 0x7FF0, "rbp": 0x8000}), memory.read_memory
    )
    assert no_rip.frames == ()
    assert no_rip.error is not None
    assert "rip" in no_rip.error

    no_rbp = await unwinder.unwind(
        RegisterSet({"rip": 0x1004, "rsp": 0x7FF0}), memory.read_memory
    )
    assert len(no_rbp.frames) == 1
    assert no_rbp.error is not None
    assert "rbp" in no_rbp.error
    assert memory.reads == []


class FakeControllerTarget:
    """Minimal target boundary for controller snapshot integration tests."""

    def __init__(
        self,
        memory: SparseMemory,
        registers: RegisterSet | None,
    ) -> None:
        self.layout = RegisterLayout(
            (
                RegisterSpec("rax", 64, 0),
                RegisterSpec("rip", 64, 8),
                RegisterSpec("rsp", 64, 16),
                RegisterSpec("rbp", 64, 24),
            )
        )
        self.registers = registers
        self.memory = memory
        self.stop_reply = StopReply(
            signal=5,
            reason="signal",
            thread="1",
            fields={"thread": "1"},
        )
        self.state = TargetState.STOPPED
        self.refresh_error: str | None = None
        self._breakpoints: dict[int, bytes] = {}
        self._watchpoints: tuple[object, ...] = ()

    @property
    def breakpoints(self) -> dict[int, bytes]:
        return dict(self._breakpoints)

    @property
    def original_bytes(self) -> dict[int, bytes]:
        return dict(self._breakpoints)

    @property
    def watchpoints(self) -> tuple[object, ...]:
        return self._watchpoints

    async def refresh_registers(self) -> RegisterSet:
        if self.refresh_error is not None:
            raise TargetError(self.refresh_error)
        if self.registers is None:
            raise TargetError("target registers unavailable")
        return self.registers

    async def read_memory(self, address: int, length: int) -> bytes:
        return await self.memory.read_memory(address, length)


def _connected_controller(
    monkeypatch: pytest.MonkeyPatch,
    target: FakeControllerTarget,
) -> Controller:
    symbols = _symbols()

    async def fake_connect(
        cls: type,
        host: str,
        port: int,
        *,
        timeout: float = 3.0,
    ) -> FakeControllerTarget:
        return target

    def fake_from_elf(cls: type, path: object) -> SymbolTable:
        return symbols

    monkeypatch.setattr(
        controller_module.Target, "connect", classmethod(fake_connect)
    )
    monkeypatch.setattr(
        controller_module.SymbolTable,
        "from_elf",
        classmethod(fake_from_elf),
    )
    return Controller("kernel.elf", host="127.0.0.1", port=4321, timeout=1.0)


@pytest.mark.asyncio
async def test_controller_snapshot_populates_backtrace_from_live_registers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0, 0x3010)
    target = FakeControllerTarget(
        memory, _registers(0x1004, rbp=0x8000)
    )
    controller = _connected_controller(monkeypatch, target)

    await controller.connect()

    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.backtrace_error is None
    assert [
        (frame.index, frame.address, frame.function_name)
        for frame in snapshot.backtrace
    ] == [
        (0, 0x1004, "inner"),
        (1, 0x3010, "middle"),
    ]
    assert snapshot.backtrace[0].is_current
    assert snapshot.backtrace[1].function_address == 0x3000
    assert all(frame.unwind_method == "fp" for frame in snapshot.backtrace)
    assert snapshot.registers


@pytest.mark.asyncio
async def test_controller_keeps_partial_snapshot_on_unwind_read_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    memory = SparseMemory()
    _put_frame(memory, 0x8000, 0x8020, 0x3010)
    memory.fail_addresses.add(0x8020)
    target = FakeControllerTarget(
        memory, _registers(0x1004, rbp=0x8000)
    )
    controller = _connected_controller(monkeypatch, target)

    await controller.connect()

    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.status == "stopped at 0x1004 (attach)"
    assert snapshot.registers
    assert [frame.function_name for frame in snapshot.backtrace] == [
        "inner",
        "middle",
    ]
    assert snapshot.backtrace_error is not None
    assert "0x8020" in snapshot.backtrace_error


@pytest.mark.asyncio
async def test_controller_catches_unwind_failure_and_preserves_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    memory = SparseMemory()
    target = FakeControllerTarget(
        memory, _registers(0x1004, rbp=0x8000)
    )
    controller = _connected_controller(monkeypatch, target)

    async def failing_unwind(
        self: FramePointerUnwinder,
        registers: object,
        read_memory: object,
    ) -> UnwindResult:
        raise TargetError("unwind exploded")

    monkeypatch.setattr(
        FramePointerUnwinder, "unwind", failing_unwind
    )

    await controller.connect()

    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.registers
    assert snapshot.backtrace == ()
    assert snapshot.backtrace_error == "cannot unwind stack: unwind exploded"


@pytest.mark.asyncio
async def test_controller_backtrace_reports_unavailable_registers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    memory = SparseMemory()
    target = FakeControllerTarget(memory, None)
    target.refresh_error = "g packet failed"
    controller = _connected_controller(monkeypatch, target)

    await controller.connect()

    snapshot = controller.snapshot
    assert snapshot.state is DebuggerState.STOPPED
    assert snapshot.registers == ()
    assert snapshot.registers_error == "g packet failed"
    assert snapshot.backtrace == ()
    assert snapshot.backtrace_error is not None
    assert "g packet failed" in snapshot.backtrace_error


def _cfa_row(start_pc: int, cfa_reg: int = 7, cfa_offset: int = 8) -> CfaRow:
    return CfaRow(
        start_pc=start_pc, cfa_reg=cfa_reg, cfa_offset=cfa_offset
    )


def _dwarf_info(cfi: tuple[CfiFunction, ...] = ()) -> DwarfInfo:
    return DwarfInfo(
        address_size=8,
        globals=(),
        functions=(),
        cfi=cfi,
        target_functions=(),
    )


def _cfi_chain_symbols() -> SymbolTable:
    return SymbolTable(
        (
            Symbol("inner", 0x1000, 0x20),
            Symbol("caller", 0x2000, 0x10),
            Symbol("outer", 0x4000, 0x40),
        )
    )


def _chain_functions() -> tuple[CfiFunction, ...]:
    # inner (0x1000-0x1100), caller (0x2000-0x2100), outer (0x4000-0x4100)
    return (
        CfiFunction(
            start=0x1000,
            end=0x1100,
            rows=(_cfa_row(0x1000),),
        ),
        CfiFunction(
            start=0x2000,
            end=0x2100,
            rows=(_cfa_row(0x2000),),
        ),
        CfiFunction(
            start=0x4000,
            end=0x4100,
            rows=(_cfa_row(0x4000),),
        ),
    )


@pytest.mark.asyncio
async def test_cfi_unwinder_without_dwarf_info_reports_unavailable() -> None:
    unwinder = CfiUnwinder(dwarf_info=None, symbols=_symbols())
    assert unwinder.capability_probe() is False

    result = await unwinder.unwind(_registers(0x1004), SparseMemory().read_memory)

    assert len(result.frames) == 1
    assert result.frames[0].index == 0
    assert result.frames[0].address == 0x1004
    assert result.frames[0].unwind_method == CFI_UNWIND_METHOD
    assert result.frames[0].function_name == "inner"
    assert result.frames[0].function_address == 0x1000
    assert result.error is not None
    assert "unavailable" in result.error


@pytest.mark.asyncio
async def test_cfi_capability_probe_true_when_cfi_exists() -> None:
    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_symbols()
    )
    assert unwinder.capability_probe() is True

    empty = CfiUnwinder(dwarf_info=_dwarf_info(()), symbols=_symbols())
    assert empty.capability_probe() is False


@pytest.mark.asyncio
async def test_cfi_unwinds_multi_frame_chain() -> None:
    memory = SparseMemory()
    # Frame 0: rip=0x1004, rsp=0x7FF0 -> CFA=0x7FF8, read 0x7FF0 -> 0x2004
    # Frame 1: rip=0x2004, rsp=0x7FF8 -> CFA=0x8000, read 0x7FF8 -> 0x4004
    # Frame 2: rip=0x4004, rsp=0x8000 -> CFA=0x8008, read 0x8000 -> 0 (stop)
    memory.write_u64(0x7FF0, 0x2004)
    memory.write_u64(0x7FF8, 0x4004)
    memory.write_u64(0x8000, 0x0000)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()),
        symbols=_cfi_chain_symbols(),
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is None
    assert [f.address for f in result.frames] == [0x1004, 0x2004, 0x4004]
    assert [f.index for f in result.frames] == [0, 1, 2]
    assert all(f.unwind_method == CFI_UNWIND_METHOD for f in result.frames)
    # Caller frames resolve at return_address - 1.
    assert result.frames[1].function_name == "caller"
    assert result.frames[1].function_address == 0x2000
    assert result.frames[2].function_name == "outer"
    assert result.frames[2].function_address == 0x4000


@pytest.mark.asyncio
async def test_cfi_stops_at_zero_return_address_with_no_error() -> None:
    memory = SparseMemory()
    memory.write_u64(0x7FF0, 0x0000)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_cfi_chain_symbols()
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is None
    assert len(result.frames) == 1
    assert result.frames[0].address == 0x1004


@pytest.mark.asyncio
async def test_cfi_memory_read_failure_returns_partial_frames_and_error() -> None:
    memory = SparseMemory()
    memory.fail_addresses.add(0x7FF0)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_cfi_chain_symbols()
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is not None
    assert "read failed" in result.error
    assert len(result.frames) == 1


@pytest.mark.asyncio
async def test_cfi_short_read_returns_error() -> None:
    memory = SparseMemory()
    memory.short_addresses.add(0x7FF0)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_cfi_chain_symbols()
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is not None
    assert "expected 8 bytes" in result.error
    assert len(result.frames) == 1


@pytest.mark.asyncio
async def test_cfi_non_canonical_return_address_returns_error() -> None:
    memory = SparseMemory()
    # 0x0001000000000000 is non-canonical (bit 48 set, not sign-extended).
    memory.write_u64(0x7FF0, 0x0001000000000000)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_cfi_chain_symbols()
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is not None
    assert "non-canonical" in result.error
    assert len(result.frames) == 1


@pytest.mark.asyncio
async def test_cfi_cycle_detected_returns_error() -> None:
    memory = SparseMemory()
    # read at 0x7FF0 returns 0x1004 (the live rip) -> cycle on next iteration.
    memory.write_u64(0x7FF0, 0x1004)
    memory.write_u64(0x7FF8, 0x1004)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_cfi_chain_symbols()
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is not None
    assert "cycle" in result.error


@pytest.mark.asyncio
async def test_cfi_depth_limit_returns_error() -> None:
    memory = SparseMemory()
    # Two successful unwind steps, then depth limit (max_depth=3 = 3 frames).
    memory.write_u64(0x7FF0, 0x2004)
    memory.write_u64(0x7FF8, 0x4004)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()),
        symbols=_cfi_chain_symbols(),
        max_depth=3,
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is not None
    assert "depth limit" in result.error
    assert len(result.frames) == 3


@pytest.mark.asyncio
async def test_cfi_compute_cfa_error_returns_partial_frames_and_error() -> None:
    memory = SparseMemory()
    memory.write_u64(0x7FF0, 0x2004)

    # Only one CFI function; frame 1 (rip=0x2004) has no CFI entry -> compute_cfa fails.
    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info((_chain_functions()[0],)),
        symbols=_cfi_chain_symbols(),
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert result.error is not None
    assert "no CFI frame information" in result.error
    assert len(result.frames) == 2  # frame 0 + frame 1 before failure


def test_cfi_max_depth_validation_rejects_invalid_values() -> None:
    for bad in (True, False, 0, -1, MAX_DEPTH + 1):
        with pytest.raises(ValueError):
            CfiUnwinder(
                dwarf_info=_dwarf_info(), symbols=_symbols(), max_depth=bad
            )


@pytest.mark.asyncio
async def test_cfi_unwind_rejects_none_and_invalid_registers() -> None:
    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_cfi_chain_symbols()
    )

    result = await unwinder.unwind(None, SparseMemory().read_memory)
    assert result.error is not None
    assert "registers are unavailable" in result.error

    result = await unwinder.unwind(
        RegisterSet({"rsp": 0x7FF0}), SparseMemory().read_memory
    )
    assert result.error is not None
    assert "no rip register" in result.error

    result = await unwinder.unwind(
        RegisterSet({"rip": -1}), SparseMemory().read_memory
    )
    assert result.error is not None
    assert "outside the 64-bit address space" in result.error


@pytest.mark.asyncio
async def test_cfi_resolves_caller_symbol_at_return_address_minus_one() -> None:
    memory = SparseMemory()
    memory.write_u64(0x7FF0, 0x2004)

    unwinder = CfiUnwinder(
        dwarf_info=_dwarf_info(_chain_functions()), symbols=_cfi_chain_symbols()
    )

    result = await unwinder.unwind(
        _registers(0x1004, rsp=0x7FF0), memory.read_memory
    )

    assert len(result.frames) == 2
    assert result.frames[1].function_name == "caller"
    assert result.frames[1].function_address == 0x2000
