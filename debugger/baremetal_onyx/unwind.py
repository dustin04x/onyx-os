"""Stage-1 x86-64 stack unwinder using the frame-pointer (RBP) chain.

The kernel is built with ``-fno-omit-frame-pointer``, so each non-leaf C
function keeps a standard frame record at ``RBP``::

    [rbp]     -> caller's saved RBP (or 0 at the outermost frame)
    [rbp + 8] -> return address into the caller

Unwinding starts at the live ``RIP``/``RBP`` registers. Frame 0 uses the live
``RIP`` directly; caller frames resolve symbols at ``return_address - 1`` so a
call that sits immediately before the next symbol still maps to its caller.
Memory is read exclusively through the supplied live target reader, and the
unwinder never fabricates addresses, frames, or symbol names.

Corrupt chains, failed or short reads, and the depth cap return the frames
recovered so far together with an explicit error string instead of raising.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from .dwarf import DwarfInfo
from .registers import RegisterSet
from .symbols import SymbolTable
from .view import StackFrame

# Maximum number of frames returned for one stop (including frame 0).
MAX_DEPTH = 64
# One frame record is [saved RBP, return RIP], both 8-byte little-endian words.
FRAME_RECORD_BYTES = 16
# Upper bound on target bytes read per frame; the fixed record is far smaller.
MAX_FRAME_READ_BYTES = 256
# Value used for StackFrame.unwind_method for stage-1 frame-pointer frames.
UNWIND_METHOD = "fp"
# Value used for StackFrame.unwind_method for stage-2 DWARF CFI frames.
CFI_UNWIND_METHOD = "cfi"

_ADDRESS_SPACE_SIZE = 1 << 64
_READ_MEMORY = Callable[[int, int], Awaitable[bytes]]


@dataclass(frozen=True)
class UnwindResult:
    """Frames recovered from the target plus an optional non-fatal error."""

    frames: tuple[StackFrame, ...] = ()
    error: str | None = None


class FramePointerUnwinder:
    """Walk the live x86-64 RBP chain and resolve frames against symbols."""

    def __init__(
        self,
        symbols: SymbolTable | None = None,
        *,
        max_depth: int = MAX_DEPTH,
    ) -> None:
        if isinstance(max_depth, bool) or not isinstance(max_depth, int):
            raise ValueError("max_depth must be a positive integer")
        if max_depth <= 0:
            raise ValueError("max_depth must be a positive integer")
        if max_depth > MAX_DEPTH:
            raise ValueError(f"max_depth must be at most {MAX_DEPTH}")
        self._symbols = symbols
        self._max_depth = max_depth

    async def unwind(
        self,
        registers: RegisterSet | Mapping[str, int] | None,
        read_memory: _READ_MEMORY,
    ) -> UnwindResult:
        """Unwind from ``registers`` using target memory from ``read_memory``."""
        if registers is None or not isinstance(registers, Mapping):
            return UnwindResult(
                error="cannot unwind: target registers are unavailable"
            )

        rip = _get_register(registers, "rip")
        if rip is None:
            return UnwindResult(
                error="cannot unwind: target has no rip register"
            )
        if rip < 0 or rip >= _ADDRESS_SPACE_SIZE:
            return UnwindResult(
                error=f"cannot unwind: rip 0x{rip:x} is outside the 64-bit address space"
            )

        frames: list[StackFrame] = [
            self._make_frame(0, rip, return_address=False)
        ]

        rbp = _get_register(registers, "rbp")
        if rbp is None:
            return UnwindResult(
                tuple(frames),
                "cannot unwind past frame 0: target has no rbp register",
            )
        if rbp == 0:
            return UnwindResult(tuple(frames), None)

        invalid = _validate_rbp(rbp)
        if invalid is not None:
            return UnwindResult(
                tuple(frames),
                f"cannot unwind past frame 0: frame pointer 0x{rbp:x} is {invalid}",
            )

        current_rbp = rbp
        visited = {rbp}
        while True:
            if len(frames) >= self._max_depth:
                return UnwindResult(
                    tuple(frames),
                    f"frame pointer unwind stopped at depth limit {self._max_depth}",
                )

            record_error, record = await _read_frame_record(
                current_rbp, read_memory
            )
            if record_error is not None:
                return UnwindResult(tuple(frames), record_error)

            saved_rbp = int.from_bytes(record[:8], "little")
            return_rip = int.from_bytes(record[8:], "little")

            if return_rip == 0:
                return UnwindResult(tuple(frames), None)
            if not _is_canonical_address(return_rip):
                return UnwindResult(
                    tuple(frames),
                    (
                        "cannot unwind: non-canonical return address "
                        f"0x{return_rip:x} at frame pointer 0x{current_rbp:x}"
                    ),
                )

            frames.append(
                self._make_frame(
                    len(frames), return_rip, return_address=True
                )
            )

            if saved_rbp == 0:
                # The caller frame is real, but the chain ends at this frame.
                return UnwindResult(tuple(frames), None)

            invalid = _validate_rbp(saved_rbp)
            if invalid is not None:
                return UnwindResult(
                    tuple(frames),
                    (
                        f"cannot unwind past 0x{current_rbp:x}: "
                        f"saved rbp 0x{saved_rbp:x} is {invalid}"
                    ),
                )
            if saved_rbp in visited:
                return UnwindResult(
                    tuple(frames),
                    f"frame pointer cycle detected at 0x{saved_rbp:x}",
                )
            if saved_rbp <= current_rbp:
                return UnwindResult(
                    tuple(frames),
                    (
                        "cannot unwind: non-monotonic frame pointer chain "
                        f"0x{current_rbp:x} -> 0x{saved_rbp:x}"
                    ),
                )

            visited.add(saved_rbp)
            current_rbp = saved_rbp

    def _make_frame(
        self,
        index: int,
        address: int,
        *,
        return_address: bool,
    ) -> StackFrame:
        function_name, function_address = self._resolve_function(
            address, return_address=return_address
        )
        return StackFrame(
            index=index,
            address=address,
            function_name=function_name,
            function_address=function_address,
            source=None,
            unwind_method=UNWIND_METHOD,
        )

    def _resolve_function(
        self,
        address: int,
        *,
        return_address: bool,
    ) -> tuple[str | None, int | None]:
        symbols = self._symbols
        if symbols is None:
            return None, None
        lookup_address = (
            address - 1 if return_address and address > 0 else address
        )
        ref = symbols.resolve(lookup_address)
        if ref is None:
            return None, None
        return ref.symbol.name, ref.symbol.address


async def _read_frame_record(
    rbp: int,
    read_memory: _READ_MEMORY,
) -> tuple[str | None, bytes]:
    if FRAME_RECORD_BYTES > MAX_FRAME_READ_BYTES:  # pragma: no cover - invariant
        return "cannot unwind: frame record read exceeds bound", b""
    try:
        record = await read_memory(rbp, FRAME_RECORD_BYTES)
    except Exception as exc:
        # The reader crosses the live target I/O boundary; any failure must
        # degrade to partial frames instead of aborting the stop snapshot.
        return (
            f"cannot unwind: memory read failed at 0x{rbp:x}: {exc}",
            b"",
        )
    if not isinstance(record, bytes | bytearray | memoryview):
        return (
            (
                f"cannot unwind: memory read at 0x{rbp:x} returned "
                f"{type(record).__name__}"
            ),
            b"",
        )
    data = bytes(record)
    if len(data) != FRAME_RECORD_BYTES:
        return (
            (
                f"cannot unwind: expected {FRAME_RECORD_BYTES} bytes at "
                f"0x{rbp:x}, got {len(data)}"
            ),
            b"",
        )
    return None, data


def _get_register(
    registers: Mapping[str, int],
    name: str,
) -> int | None:
    try:
        value = registers[name]
    except KeyError:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _is_canonical_address(address: int) -> bool:
    if address < 0 or address >= _ADDRESS_SPACE_SIZE:
        return False
    # x86-64 canonical form: bits 63:47 must be all 0 or all 1.
    upper = address >> 47
    return upper == 0 or upper == 0x1FFFF


def _validate_rbp(rbp: int) -> str | None:
    if rbp < 0 or rbp >= _ADDRESS_SPACE_SIZE:
        return "outside the 64-bit address space"
    if rbp % 8 != 0:
        return "not 8-byte aligned"
    if not _is_canonical_address(rbp):
        return "not a canonical address"
    if rbp > _ADDRESS_SPACE_SIZE - FRAME_RECORD_BYTES:
        return "too close to the end of the address space"
    return None


class CfiUnwinder:
    """Stage-2 unwinder using DWARF CFI (``.debug_frame``/``.eh_frame``).

    Uses :meth:`DwarfInfo.compute_cfa` when CFI rules are available and reads
    saved return addresses from the target. Falls back to partial frames plus an
    explicit error string when CFI is unavailable or any step fails; it never
    raises on target I/O failures.
    """

    def __init__(
        self,
        dwarf_info: DwarfInfo | None = None,
        symbols: SymbolTable | None = None,
        *,
        max_depth: int = MAX_DEPTH,
    ) -> None:
        if isinstance(max_depth, bool) or not isinstance(max_depth, int):
            raise ValueError("max_depth must be a positive integer")
        if max_depth <= 0:
            raise ValueError("max_depth must be a positive integer")
        if max_depth > MAX_DEPTH:
            raise ValueError(f"max_depth must be at most {MAX_DEPTH}")
        self._dwarf_info = dwarf_info
        self._symbols = symbols
        self._max_depth = max_depth

    def capability_probe(self) -> bool:
        """Return whether CFI unwind rules are available."""
        info = self._dwarf_info
        if info is None:
            return False
        try:
            return bool(info.has_cfi())
        except Exception:
            return False

    async def unwind(
        self,
        registers: RegisterSet | Mapping[str, int] | None,
        read_memory: _READ_MEMORY,
    ) -> UnwindResult:
        if registers is None or not isinstance(registers, Mapping):
            return UnwindResult(
                error="cannot unwind: target registers are unavailable"
            )

        rip = _get_register(registers, "rip")
        if rip is None:
            return UnwindResult(
                error="cannot unwind: target has no rip register"
            )
        if rip < 0 or rip >= _ADDRESS_SPACE_SIZE:
            return UnwindResult(
                error=f"cannot unwind: rip 0x{rip:x} is outside the 64-bit address space"
            )

        def make_frame(index: int, address: int, return_address: bool) -> StackFrame:
            function_name, function_address = self._resolve_function(
                address, return_address=return_address
            )
            return StackFrame(
                index=index,
                address=address,
                function_name=function_name,
                function_address=function_address,
                source=None,
                unwind_method=CFI_UNWIND_METHOD,
            )

        frames: list[StackFrame] = [make_frame(0, rip, return_address=False)]

        if not self.capability_probe():
            return UnwindResult(
                tuple(frames),
                "CFI unwind unavailable: no CFI rules for this target",
            )

        current_rip = rip
        current_registers: dict[str, int] = {
            str(key): int(value)
            for key, value in registers.items()
            if isinstance(key, str)
            and isinstance(value, int)
            and not isinstance(value, bool)
        }
        visited = {rip}

        while len(frames) < self._max_depth:
            try:
                cfa = self._dwarf_info.compute_cfa(  # type: ignore[union-attr]
                    current_rip, current_registers
                )
            except Exception as exc:
                return UnwindResult(
                    tuple(frames),
                    f"CFI unwind stopped at 0x{current_rip:x}: {exc}",
                )

            record_address = cfa - 8
            try:
                record = await read_memory(record_address, 8)
            except Exception as exc:
                return UnwindResult(
                    tuple(frames),
                    f"cannot unwind: memory read failed at 0x{record_address:x}: {exc}",
                )
            data = bytes(record)
            if len(data) != 8:
                return UnwindResult(
                    tuple(frames),
                    f"cannot unwind: expected 8 bytes at 0x{record_address:x}, got {len(data)}",
                )
            return_rip = int.from_bytes(data, "little")
            if return_rip == 0:
                return UnwindResult(tuple(frames), None)
            if not _is_canonical_address(return_rip):
                return UnwindResult(
                    tuple(frames),
                    (
                        "cannot unwind: non-canonical return address "
                        f"0x{return_rip:x} at CFA 0x{cfa:x}"
                    ),
                )
            if return_rip in visited:
                return UnwindResult(
                    tuple(frames),
                    f"CFI unwind cycle detected at 0x{return_rip:x}",
                )

            frames.append(make_frame(len(frames), return_rip, return_address=True))
            visited.add(return_rip)
            current_rip = return_rip
            current_registers = dict(current_registers)
            current_registers["rip"] = return_rip
            current_registers["rsp"] = cfa

        return UnwindResult(
            tuple(frames),
            f"CFI unwind stopped at depth limit {self._max_depth}",
        )

    def _resolve_function(
        self,
        address: int,
        *,
        return_address: bool,
    ) -> tuple[str | None, int | None]:
        symbols = self._symbols
        if symbols is None:
            return None, None
        lookup_address = address - 1 if return_address and address > 0 else address
        ref = symbols.resolve(lookup_address)
        if ref is None:
            return None, None
        return ref.symbol.name, ref.symbol.address
