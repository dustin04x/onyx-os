"""Capstone x86-64 decoding, anchored disassembly views, and overlay helpers.

Pure host-side analysis: callers (the controller) supply live bytes and original
bytes for active software breakpoints; this module never reads target memory,
never talks to a UI, and never formats Rich/Textual content.

Key rules enforced here:

* Decoding stops at the first invalid or truncated instruction; the tail is
  reported explicitly in :class:`DecodeResult` rather than guessed or padded.
* If the requested address is inside a sized function symbol and the bytes for
  the symbol start are available, decoding is anchored at the symbol start.
* If the requested address is not an instruction boundary in that anchored
  decode, it is reported misaligned; a fallback decode starts exactly at the
  requested address and is labelled unverified prior to that address.
* Without a containing symbol, decoding starts at the requested address (or an
  explicitly supplied window start); no backward decoding is ever invented.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum

import capstone
from capstone import x86

from .symbols import Symbol, SymbolTable

UINT64_MASK = (1 << 64) - 1


class BranchKind(str, Enum):
    """Control-flow classification of a decoded instruction."""

    NORMAL = "normal"
    COND = "cond"
    JMP = "jmp"
    CALL = "call"
    RET = "ret"
    TRAP = "trap"


_COND_LOOP_MNEMONICS = frozenset(
    {"loop", "loope", "loopne", "loopz", "loopnz"}
)
_RETURN_MNEMONICS = frozenset(
    {
        "ret",
        "retf",
        "retfq",
        "lret",
        "lretq",
        "iret",
        "iretd",
        "iretq",
        "sysret",
        "sysretq",
    }
)
_TRAP_MNEMONICS = frozenset(
    {
        "int3",
        "int",
        "int1",
        "into",
        "ud0",
        "ud1",
        "ud2",
        "hlt",
        "icebp",
        "syscall",
        "sysenter",
        "sysexit",
    }
)


@dataclass(frozen=True)
class Instruction:
    """One decoded x86-64 instruction with branch metadata."""

    address: int
    size: int
    raw: bytes
    mnemonic: str
    operands: str
    kind: BranchKind
    direct_target: int | None = None

    @property
    def end(self) -> int:
        """Address immediately after this instruction."""
        return self.address + self.size

    @property
    def text(self) -> str:
        """Intel-syntax text, e.g. ``je 0xffffffff80001240``."""
        if self.operands:
            return f"{self.mnemonic} {self.operands}"
        return self.mnemonic

    @property
    def op_str(self) -> str:
        """Alias for the Capstone operand string."""
        return self.operands

    @property
    def branch(self) -> BranchKind:
        """Alias for ``kind``."""
        return self.kind

    @property
    def is_normal(self) -> bool:
        return self.kind is BranchKind.NORMAL

    @property
    def is_conditional(self) -> bool:
        return self.kind is BranchKind.COND

    @property
    def is_jump(self) -> bool:
        """True for unconditional jumps only (conditional branches use COND)."""
        return self.kind is BranchKind.JMP

    @property
    def is_unconditional_jump(self) -> bool:
        return self.kind is BranchKind.JMP

    @property
    def is_call(self) -> bool:
        return self.kind is BranchKind.CALL

    @property
    def is_return(self) -> bool:
        return self.kind is BranchKind.RET

    @property
    def is_trap(self) -> bool:
        return self.kind is BranchKind.TRAP

    @property
    def is_direct(self) -> bool:
        """True for a direct conditional/jump/call with a known target."""
        return (
            self.kind in (BranchKind.COND, BranchKind.JMP, BranchKind.CALL)
            and self.direct_target is not None
        )

    @property
    def is_indirect(self) -> bool:
        """True for an indirect jump or call (no direct target)."""
        return (
            self.kind in (BranchKind.JMP, BranchKind.CALL)
            and self.direct_target is None
        )

    @property
    def is_terminator(self) -> bool:
        """True if this instruction ends a basic block."""
        return self.kind in (
            BranchKind.COND,
            BranchKind.JMP,
            BranchKind.RET,
            BranchKind.TRAP,
        )


@dataclass(frozen=True)
class DecodeResult:
    """Result of decoding a byte range, including an explicit undecoded tail."""

    base: int
    code: bytes
    instructions: tuple[Instruction, ...]
    remaining: bytes = b""
    error: str | None = None
    error_offset: int | None = None

    @property
    def complete(self) -> bool:
        """True only if every byte was decoded cleanly."""
        return not self.remaining and self.error is None

    @property
    def incomplete(self) -> bool:
        return not self.complete

    @property
    def decoded_size(self) -> int:
        return len(self.code) - len(self.remaining)

    @property
    def decoded_end(self) -> int:
        """Address immediately after the last successfully decoded byte."""
        return self.base + self.decoded_size

    @property
    def end(self) -> int:
        return self.base + len(self.code)

    def index_at(self, address: int) -> int | None:
        """Return the index of an instruction starting exactly at address."""
        for index, instruction in enumerate(self.instructions):
            if instruction.address == address:
                return index
        return None

    def instruction_at(self, address: int) -> Instruction | None:
        """Return the instruction starting exactly at address, or None."""
        index = self.index_at(address)
        if index is None:
            return None
        return self.instructions[index]

    def containing_instruction(self, address: int) -> Instruction | None:
        """Return an instruction whose bytes contain address (including start)."""
        for instruction in self.instructions:
            if instruction.address <= address < instruction.end:
                return instruction
        return None


def _new_decoder() -> capstone.Cs:
    decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    decoder.detail = True
    decoder.syntax = capstone.CS_OPT_SYNTAX_INTEL
    return decoder


def _classify(insn: capstone.CsInsn) -> BranchKind:
    mnemonic = insn.mnemonic.lower()
    # Mnemonic checks first because Capstone group assignments are not uniform
    # (for example ``loop`` lacks the jump group and ``ud2`` has no group).
    if mnemonic == "jmp":
        return BranchKind.JMP
    if mnemonic == "call":
        return BranchKind.CALL
    if mnemonic.startswith("j") and mnemonic != "jmp":
        return BranchKind.COND
    if mnemonic in _COND_LOOP_MNEMONICS:
        return BranchKind.COND
    if mnemonic in _RETURN_MNEMONICS or mnemonic.startswith("ret"):
        return BranchKind.RET
    if mnemonic in _TRAP_MNEMONICS or mnemonic.startswith("int"):
        return BranchKind.TRAP

    groups = set(insn.groups)
    if capstone.CS_GRP_CALL in groups:
        return BranchKind.CALL
    if capstone.CS_GRP_RET in groups or capstone.CS_GRP_IRET in groups:
        return BranchKind.RET
    if capstone.CS_GRP_JUMP in groups:
        return BranchKind.JMP if mnemonic == "jmp" else BranchKind.COND
    if capstone.CS_GRP_BRANCH_RELATIVE in groups:
        return BranchKind.COND
    if capstone.CS_GRP_INT in groups:
        return BranchKind.TRAP
    return BranchKind.NORMAL


def _direct_target(insn: capstone.CsInsn, kind: BranchKind) -> int | None:
    if kind not in (BranchKind.COND, BranchKind.JMP, BranchKind.CALL):
        return None
    if not insn.operands:
        return None
    operand = insn.operands[0]
    if operand.type != x86.X86_OP_IMM:
        return None
    # Capstone 5 returns signed 32-bit relative targets at high-half addresses;
    # normalize to the unsigned 64-bit address form used by the target.
    return int(operand.imm) & UINT64_MASK


def decode_range(code: bytes | bytearray | memoryview, base: int) -> DecodeResult:
    """Decode x86-64 bytes at ``base`` until exhausted or an invalid byte.

    Capstone's disassembler stops at the first undecodable byte; this function
    detects the remaining tail and records an explicit error/offset.  It never
    pads or fabricates instructions.
    """
    raw = bytes(code)
    base = int(base)
    if not raw:
        return DecodeResult(base=base, code=raw, instructions=())

    decoder = _new_decoder()
    instructions: list[Instruction] = []
    for insn in decoder.disasm(raw, base):
        kind = _classify(insn)
        raw_bytes = bytes(insn.bytes)
        instructions.append(
            Instruction(
                address=int(insn.address),
                size=int(insn.size),
                raw=raw_bytes,
                mnemonic=insn.mnemonic,
                operands=insn.op_str,
                kind=kind,
                direct_target=_direct_target(insn, kind),
            )
        )

    consumed = 0
    if instructions:
        last = instructions[-1]
        consumed = last.address + last.size - base
    # Defensive: never trust a negative/overshooting consumed count.
    if consumed < 0 or consumed > len(raw):
        consumed = min(max(consumed, 0), len(raw))
    remaining = raw[consumed:]
    if remaining:
        offset = base + consumed
        error = (
            f"undecoded {len(remaining)} byte(s) at 0x{offset:x}: "
            "invalid or truncated instruction"
        )
        return DecodeResult(
            base=base,
            code=raw,
            instructions=tuple(instructions),
            remaining=remaining,
            error=error,
            error_offset=offset,
        )
    return DecodeResult(
        base=base,
        code=raw,
        instructions=tuple(instructions),
    )


OriginalByteValue = int | bytes | bytearray | memoryview
OriginalBytes = (
    Mapping[int, OriginalByteValue] | Iterable[tuple[int, OriginalByteValue]]
)


def _normalize_original_value(address: int, value: OriginalByteValue) -> bytes:
    if isinstance(value, bool):
        raise TypeError(
            f"original bytes for 0x{address:x} must not be a bool"
        )
    if isinstance(value, int):
        if not 0 <= value <= 0xFF:
            raise ValueError(
                f"original byte value for 0x{address:x} is out of range: {value}"
            )
        return bytes((value,))
    if isinstance(value, bytes | bytearray | memoryview):
        data = bytes(value)
        if not data:
            raise ValueError(
                f"original bytes for 0x{address:x} must not be empty"
            )
        return data
    raise TypeError(
        "original bytes must be int, bytes, bytearray, or memoryview; "
        f"got {type(value).__name__}"
    )


def overlay_original_bytes(
    code: bytes | bytearray | memoryview,
    base: int,
    originals: OriginalBytes | None,
) -> bytes:
    """Return a copy of ``code`` with breakpoint original bytes overlaid.

    ``originals`` maps or lists ``(address, value)`` pairs where ``value`` is an
    ``int`` byte or a non-empty bytes-like object.  Overlays must lie entirely
    inside ``[base, base + len(code))`` and must not overlap each other.  The
    input bytes are never mutated.
    """
    raw = bytes(code)
    base = int(base)
    if originals is None:
        return raw

    if isinstance(originals, Mapping):
        raw_items: Iterable[tuple[int, OriginalByteValue]] = originals.items()
    else:
        raw_items = originals

    entries: list[tuple[int, bytes]] = []
    for address, value in raw_items:
        if not isinstance(address, int) or isinstance(address, bool):
            raise TypeError(
                f"overlay address must be an int, got {type(address).__name__}"
            )
        entries.append((address, _normalize_original_value(address, value)))

    entries.sort(key=lambda item: item[0])
    end = base + len(raw)
    buffer = bytearray(raw)

    max_end: int | None = None
    max_end_start: int | None = None
    for address, data in entries:
        data_end = address + len(data)
        if address < base or data_end > end:
            raise ValueError(
                f"original bytes for 0x{address:x}..0x{data_end:x} are outside "
                f"byte range [0x{base:x}, 0x{end:x})"
            )
        if max_end is not None and address < max_end:
            raise ValueError(
                f"overlapping original-byte overlays: "
                f"0x{max_end_start:x}..0x{max_end:x} and "
                f"0x{address:x}..0x{data_end:x}"
            )
        buffer[address - base : data_end - base] = data
        if max_end is None or data_end > max_end:
            max_end = data_end
            max_end_start = address

    return bytes(buffer)


@dataclass(frozen=True)
class DisasmLine:
    """One rendered disassembly row: instruction plus UI-oriented metadata."""

    instruction: Instruction
    is_current: bool = False
    breakpoint: bool = False
    target_label: str | None = None
    target_symbol: Symbol | None = None
    target_offset: int | None = None

    @property
    def address(self) -> int:
        return self.instruction.address

    @property
    def text(self) -> str:
        return self.instruction.text

    @property
    def target_is_symbol_start(self) -> bool:
        return (
            self.target_symbol is not None
            and self.target_offset is not None
            and self.target_offset == 0
        )


@dataclass(frozen=True)
class DisasmView:
    """Anchored disassembly view around a requested address.

    ``anchor_address`` is the address whose decoding defines instruction
    boundaries (a containing symbol start, a caller-supplied window start, or
    the requested address).  ``decode_start`` is where the bytes of the
    displayed/primary decode actually begin; it differs from ``anchor_address``
    only for an unaligned fallback, which starts at the requested address.
    ``current_index`` indexes ``lines`` (the displayed window), not the full
    decoded range.
    """

    requested_address: int
    anchor_address: int | None
    decode_start: int | None
    anchor_kind: str  # "symbol" | "window" | "address" | "none"
    symbol: Symbol | None
    aligned: bool
    fallback: bool
    context_verified: bool
    lines: tuple[DisasmLine, ...]
    current_index: int | None
    decode: DecodeResult | None
    note: str | None
    breakpoints: frozenset[int]
    misaligned_instruction: Instruction | None = None

    @property
    def instructions(self) -> tuple[Instruction, ...]:
        return tuple(line.instruction for line in self.lines)

    @property
    def complete(self) -> bool:
        """True if the primary decode consumed all bytes without error."""
        return self.decode is not None and self.decode.complete

    @property
    def current_line(self) -> DisasmLine | None:
        if self.current_index is None:
            return None
        if 0 <= self.current_index < len(self.lines):
            return self.lines[self.current_index]
        return None

    @property
    def current_instruction(self) -> Instruction | None:
        line = self.current_line
        return line.instruction if line is not None else None


def _join_notes(notes: Iterable[str]) -> str | None:
    cleaned = [note for note in notes if note]
    return "; ".join(cleaned) if cleaned else None


def _build_lines(
    instructions: tuple[Instruction, ...],
    current: int,
    breakpoints: frozenset[int],
    symbols: SymbolTable | None,
    before: int | None,
    after: int | None,
) -> tuple[tuple[DisasmLine, ...], int | None]:
    current_index = None
    for index, instruction in enumerate(instructions):
        if instruction.address == current:
            current_index = index
            break
    if current_index is None:
        return (), None

    start = 0 if before is None else max(0, current_index - before)
    stop = (
        len(instructions)
        if after is None
        else min(len(instructions), current_index + after + 1)
    )

    lines: list[DisasmLine] = []
    for index in range(start, stop):
        instruction = instructions[index]
        target_label = None
        target_symbol = None
        target_offset = None
        if instruction.direct_target is not None and symbols is not None:
            ref = symbols.resolve(instruction.direct_target)
            if ref is not None:
                target_label = ref.label
                target_symbol = ref.symbol
                target_offset = ref.offset
        lines.append(
            DisasmLine(
                instruction=instruction,
                is_current=index == current_index,
                breakpoint=instruction.address in breakpoints,
                target_label=target_label,
                target_symbol=target_symbol,
                target_offset=target_offset,
            )
        )
    return tuple(lines), current_index - start


def _empty_view(
    *,
    requested: int,
    symbol: Symbol | None,
    breakpoints: frozenset[int],
    note: str,
) -> DisasmView:
    return DisasmView(
        requested_address=requested,
        anchor_address=None,
        decode_start=None,
        anchor_kind="none",
        symbol=symbol,
        aligned=False,
        fallback=False,
        context_verified=False,
        lines=(),
        current_index=None,
        decode=None,
        note=note,
        breakpoints=breakpoints,
    )


def build_disasm_view(
    code: bytes | bytearray | memoryview,
    base: int,
    current: int,
    symbols: SymbolTable | None = None,
    *,
    originals: OriginalBytes | None = None,
    breakpoints: Iterable[int] = (),
    before: int | None = 8,
    after: int | None = 12,
    window_start: int | None = None,
) -> DisasmView:
    """Decode live bytes into an honest, anchored disassembly view.

    Parameters:
    * ``code``: target bytes starting at ``base`` (usually a function range or
      memory window containing the requested address).
    * ``current``: RIP or cursor address to locate.
    * ``symbols``: optional ELF symbol table for anchoring and target labels.
    * ``originals``: breakpoint original-byte overlays applied before decoding.
    * ``breakpoints``: addresses to mark in ``DisasmLine.breakpoint``.
    * ``before``/``after``: instruction window counts around ``current`` (None
      shows the full decoded range in that direction).
    * ``window_start``: optional caller-supplied decode anchor used only when no
      sized containing symbol exists; must lie in ``[base, current]``.

    The function never raises for addresses outside ``code``; instead it returns
    an empty view with an explanatory note.  Overlay validation errors do raise
    (see :func:`overlay_original_bytes`).
    """
    raw = bytes(code)
    base = int(base)
    current = int(current)
    if before is not None and before < 0:
        raise ValueError("before must be >= 0 or None")
    if after is not None and after < 0:
        raise ValueError("after must be >= 0 or None")

    breakpoint_set = frozenset(int(address) for address in breakpoints)
    overlaid = (
        overlay_original_bytes(raw, base, originals)
        if originals is not None
        else raw
    )
    end = base + len(raw)
    symbol = symbols.containing(current) if symbols is not None else None

    if not raw:
        return _empty_view(
            requested=current,
            symbol=symbol,
            breakpoints=breakpoint_set,
            note="no bytes provided; nothing to decode",
        )
    if not (base <= current < end):
        return _empty_view(
            requested=current,
            symbol=symbol,
            breakpoints=breakpoint_set,
            note=(
                f"requested address 0x{current:x} is outside provided bytes "
                f"[0x{base:x}, 0x{end:x})"
            ),
        )

    notes: list[str] = []

    if symbol is not None and base <= symbol.address:
        # Full-context path: decode from the containing symbol's start over the
        # available part of its range.
        decode_start = symbol.address
        decode_limit = min(symbol.end, end)
        if end < symbol.end:
            notes.append(
                f"bytes for symbol {symbol.name} range "
                f"[0x{symbol.address:x}, 0x{symbol.end:x}) are not fully "
                f"available (byte buffer ends at 0x{end:x}); decoded range is "
                "incomplete"
            )
        anchored = decode_range(
            overlaid[decode_start - base : decode_limit - base],
            decode_start,
        )
        if anchored.error:
            notes.append(anchored.error)

        index = anchored.index_at(current)
        if index is not None:
            lines, current_index = _build_lines(
                anchored.instructions,
                current,
                breakpoint_set,
                symbols,
                before,
                after,
            )
            return DisasmView(
                requested_address=current,
                anchor_address=symbol.address,
                decode_start=decode_start,
                anchor_kind="symbol",
                symbol=symbol,
                aligned=True,
                fallback=False,
                context_verified=True,
                lines=lines,
                current_index=current_index,
                decode=anchored,
                note=_join_notes(notes),
                breakpoints=breakpoint_set,
            )

        misaligned = anchored.containing_instruction(current)
        if misaligned is not None:
            notes.insert(
                0,
                f"requested address 0x{current:x} is misaligned: it lies inside "
                f"instruction at 0x{misaligned.address:x} "
                f"({misaligned.text}); prior instruction context is unverified",
            )
        elif anchored.error:
            notes.insert(
                0,
                f"requested address 0x{current:x} is not a decoded instruction "
                f"boundary in {symbol.name} (decoding stopped at "
                f"0x{anchored.error_offset:x})",
            )
        else:
            notes.insert(
                0,
                f"requested address 0x{current:x} is not a decoded "
                f"instruction boundary in {symbol.name}",
            )

        fallback = decode_range(
            overlaid[current - base : decode_limit - base],
            current,
        )
        if fallback.error:
            notes.append(f"fallback: {fallback.error}")
        notes.append(
            f"fallback decode starts at requested address 0x{current:x}; "
            "earlier instructions are not verified"
        )
        lines, current_index = _build_lines(
            fallback.instructions,
            current,
            breakpoint_set,
            symbols,
            before,
            after,
        )
        return DisasmView(
            requested_address=current,
            anchor_address=symbol.address,
            decode_start=current,
            anchor_kind="symbol",
            symbol=symbol,
            aligned=False,
            fallback=True,
            context_verified=False,
            lines=lines,
            current_index=current_index,
            decode=fallback,
            note=_join_notes(notes),
            breakpoints=breakpoint_set,
            misaligned_instruction=misaligned,
        )

    # Unanchored path: no containing sized symbol, or symbol-start bytes are
    # unavailable.  Never decode backward from arbitrary bytes.
    if symbol is not None:
        # Containing symbol exists but its start bytes were not supplied.
        decode_limit = min(symbol.end, end)
        start_address = current
        anchor_address: int | None = current
        anchor_kind = "address"
        context_verified = False
        notes.append(
            f"bytes for start of symbol {symbol.name} "
            f"(0x{symbol.address:x}) are not available (byte buffer starts at "
            f"0x{base:x}); decoding from requested address 0x{current:x} with "
            "earlier context unverified"
        )
    elif (
        window_start is not None
        and base <= int(window_start) <= current
        and current < end
    ):
        start_address = int(window_start)
        anchor_address = start_address
        anchor_kind = "window"
        context_verified = True
        decode_limit = end
        notes.append(
            f"no containing symbol for 0x{current:x}; decoding from "
            f"caller-supplied window start 0x{start_address:x}"
        )
    else:
        if window_start is not None:
            notes.append(
                f"ignored window_start 0x{int(window_start):x}: must lie in "
                f"[0x{base:x}, 0x{current:x}]"
            )
        start_address = current
        anchor_address = current
        anchor_kind = "address"
        context_verified = False
        decode_limit = end
        notes.append(
            f"no containing symbol for 0x{current:x}; decoding from requested "
            "address with earlier context unverified"
        )

    anchored = decode_range(
        overlaid[start_address - base : decode_limit - base],
        start_address,
    )
    if anchored.error:
        notes.append(anchored.error)

    index = anchored.index_at(current)
    if index is not None:
        lines, current_index = _build_lines(
            anchored.instructions,
            current,
            breakpoint_set,
            symbols,
            before,
            after,
        )
        return DisasmView(
            requested_address=current,
            anchor_address=anchor_address,
            decode_start=start_address,
            anchor_kind=anchor_kind,
            symbol=symbol,
            aligned=True,
            fallback=False,
            context_verified=context_verified,
            lines=lines,
            current_index=current_index,
            decode=anchored,
            note=_join_notes(notes),
            breakpoints=breakpoint_set,
        )

    misaligned = anchored.containing_instruction(current)
    if misaligned is not None:
        notes.insert(
            0,
            f"requested address 0x{current:x} is misaligned: it lies inside "
            f"instruction at 0x{misaligned.address:x} ({misaligned.text}); "
            "prior instruction context is unverified",
        )
    elif anchored.error:
        notes.insert(
            0,
            f"requested address 0x{current:x} is not a decoded instruction "
            f"boundary (decoding stopped at 0x{anchored.error_offset:x})",
        )
    else:
        notes.insert(
            0,
            f"requested address 0x{current:x} is not a decoded instruction "
            "boundary",
        )

    fallback = decode_range(
        overlaid[current - base : decode_limit - base],
        current,
    )
    if fallback.error:
        notes.append(f"fallback: {fallback.error}")
    notes.append(
        f"fallback decode starts at requested address 0x{current:x}; earlier "
        "instructions are not verified"
    )
    lines, current_index = _build_lines(
        fallback.instructions,
        current,
        breakpoint_set,
        symbols,
        before,
        after,
    )
    return DisasmView(
        requested_address=current,
        anchor_address=anchor_address,
        decode_start=current,
        anchor_kind=anchor_kind,
        symbol=symbol,
        aligned=False,
        fallback=True,
        context_verified=False,
        lines=lines,
        current_index=current_index,
        decode=fallback,
        note=_join_notes(notes),
        breakpoints=breakpoint_set,
        misaligned_instruction=misaligned,
    )
