"""Honest intraprocedural control-flow graph for one decoded function.

The CFG is a linear-sweep, single-function graph:

* Input must be the complete decoded range ``[symbol.address, symbol.end)``.
  A missing/zero-size symbol, mismatched range, or incomplete/invalid decode
  yields an unavailable CFG with an explicit reason and no fake blocks.
* Calls stay inside their basic block and fall through; they are recorded as
  :class:`CallAnnotation` objects, never as CFG edges.
* Conditional branches produce ``T`` (taken) and ``F`` (fallthrough) edges.
  Direct unconditional jumps produce ``goto``.  Calls and normal instructions
  can fall through to a following block when a leader splits the range.
* Direct targets outside the function are ``external``; indirect jumps are
  ``unknown`` with no guessed target; direct targets inside the function that
  are not decoded instruction boundaries are ``invalid``.
* Returns and traps have no successors.  Decoded code after a terminator is
  kept in address order as unreachable blocks rather than silently dropped.

This module is pure: it does not read target memory, touch a UI, or perform
interprocedural analysis or jump-table recovery.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .disasm import (
    BranchKind,
    DecodeResult,
    Instruction,
    OriginalBytes,
    decode_range,
    overlay_original_bytes,
)
from .symbols import Symbol, SymbolTable

# Edge kind/label constants.
EDGE_TAKEN = "T"
EDGE_FALLTHROUGH = "F"
EDGE_GOTO = "goto"
EDGE_UNKNOWN = "unknown"
EDGE_EXTERNAL = "external"
EDGE_INVALID = "invalid"
EDGE_CALL = "call"
EDGE_INDIRECT = "indirect"
EDGE_JUMP_TABLE = "jump-table (heuristic)"


@dataclass(frozen=True)
class Edge:
    """An outgoing edge from a basic block.

    ``kind`` and ``label`` are the same value: one of ``T``, ``F``, ``goto``,
    ``unknown``, ``external``, or ``invalid``.  Internal edges have
    ``target_block`` set; non-internal edges carry a human-readable ``detail``.
    """

    kind: str
    target_block: int | None = None
    target_address: int | None = None
    detail: str | None = None
    indirect: bool = False

    @property
    def label(self) -> str:
        return self.kind

    @property
    def is_internal(self) -> bool:
        return self.target_block is not None


@dataclass(frozen=True)
class CallAnnotation:
    """A call instruction kept inside a block without creating a CFG edge."""

    address: int
    target: int | None
    target_label: str | None
    indirect: bool
    text: str


@dataclass(frozen=True)
class BasicBlock:
    """A straight-line sequence of decoded instructions with ordered edges."""

    id: int
    start: int
    end: int
    instructions: tuple[Instruction, ...]
    edges: tuple[Edge, ...]
    reachable: bool = True
    calls: tuple[CallAnnotation, ...] = ()

    @property
    def last_instruction(self) -> Instruction:
        return self.instructions[-1]

    @property
    def terminator(self) -> Instruction | None:
        last = self.last_instruction
        return last if last.is_terminator else None

    def contains(self, address: int) -> bool:
        return self.start <= address < self.end


@dataclass(frozen=True)
class CFG:
    """Function CFG result, possibly unavailable with a reason."""

    symbol: Symbol | None = None
    blocks: tuple[BasicBlock, ...] = ()
    entry_block_id: int | None = None
    complete: bool = False
    available: bool = False
    reason: str | None = None
    notes: tuple[str, ...] = ()

    @property
    def function_name(self) -> str | None:
        return self.symbol.name if self.symbol is not None else None

    @property
    def function_address(self) -> int | None:
        return self.symbol.address if self.symbol is not None else None

    @property
    def function_size(self) -> int:
        return self.symbol.size if self.symbol is not None else 0

    @property
    def function_end(self) -> int | None:
        return self.symbol.end if self.symbol is not None else None

    @property
    def entry_block(self) -> BasicBlock | None:
        return self.block_by_id(self.entry_block_id)

    def block_by_id(self, block_id: int | None) -> BasicBlock | None:
        if block_id is None:
            return None
        if 0 <= block_id < len(self.blocks):
            return self.blocks[block_id]
        return None

    def block_containing(self, address: int) -> BasicBlock | None:
        """Return the block whose ``[start, end)`` range contains address."""
        for block in self.blocks:
            if block.start <= address < block.end:
                return block
        return None


def _unavailable(
    symbol: Symbol | None,
    reason: str,
    *,
    notes: tuple[str, ...] = (),
) -> CFG:
    return CFG(
        symbol=symbol,
        blocks=(),
        entry_block_id=None,
        complete=False,
        available=False,
        reason=reason,
        notes=notes,
    )


def _call_annotations(
    instructions: tuple[Instruction, ...],
    symbols: SymbolTable | None,
) -> tuple[CallAnnotation, ...]:
    calls: list[CallAnnotation] = []
    for instruction in instructions:
        if instruction.kind is not BranchKind.CALL:
            continue
        if instruction.direct_target is not None:
            target = instruction.direct_target
            label = None
            if symbols is not None:
                ref = symbols.resolve(target)
                if ref is not None:
                    label = ref.label
            if label is not None:
                text = f"call at 0x{instruction.address:x} -> {label} (0x{target:x})"
            else:
                text = f"call at 0x{instruction.address:x} -> 0x{target:x}"
            calls.append(
                CallAnnotation(
                    address=instruction.address,
                    target=target,
                    target_label=label,
                    indirect=False,
                    text=text,
                )
            )
        else:
            calls.append(
                CallAnnotation(
                    address=instruction.address,
                    target=None,
                    target_label=None,
                    indirect=True,
                    text=(
                        f"call at 0x{instruction.address:x} "
                        f"({instruction.text}) -> indirect target unknown"
                    ),
                )
            )
    return tuple(calls)


def _direct_edge(
    label: str,
    target: int,
    symbol: Symbol,
    block_id_by_start: dict[int, int],
) -> Edge:
    if symbol.address <= target < symbol.end:
        target_block = block_id_by_start.get(target)
        if target_block is not None:
            return Edge(
                kind=label,
                target_block=target_block,
                target_address=target,
                detail=None,
            )
        return Edge(
            kind=EDGE_INVALID,
            target_block=None,
            target_address=target,
            detail=(
                f"{label} target 0x{target:x} is not a decoded instruction "
                f"boundary inside {symbol.name} (mid-instruction target)"
            ),
        )
    return Edge(
        kind=EDGE_EXTERNAL,
        target_block=None,
        target_address=target,
        detail=(
            f"{label} target 0x{target:x} is outside function "
            f"{symbol.name} [0x{symbol.address:x}, 0x{symbol.end:x})"
        ),
    )


def _normalize_options(kwargs: dict) -> tuple[bool, bool, bool]:
    jump_tables = bool(
        kwargs.pop("jump_tables", kwargs.pop("jump_table", kwargs.pop(
            "jump_tables_heuristic", kwargs.pop("jump_table_heuristic",
            kwargs.pop("allow_jump_tables", kwargs.pop("heuristic_jump_tables", False))
            ))))
    )
    call_edges = bool(
        kwargs.pop("call_edges", kwargs.pop("call_edge", False))
    )
    indirect_markers = bool(
        kwargs.pop("indirect_markers", kwargs.pop("indirect_marker", True))
    )
    return jump_tables, call_edges, indirect_markers


def build_cfg(
    decoded: DecodeResult | None,
    symbol: Symbol | None,
    *,
    symbols: SymbolTable | None = None,
    jump_tables: bool = False,
    call_edges: bool = False,
    indirect_markers: bool = True,
    **kwargs: object,
) -> CFG:
    _jt, _ce, _im = _normalize_options(dict(kwargs))
    jump_tables = bool(jump_tables or _jt)
    call_edges = bool(call_edges or _ce)
    indirect_markers = bool(indirect_markers and _im)
    """Build the intraprocedural CFG from one fully decoded function range.

    ``decoded`` must have been produced from exactly
    ``[symbol.address, symbol.end)`` with a clean complete decode.  If not, the
    result is unavailable (``available=False``, ``complete=False``) with a
    reason and no blocks.  ``symbols`` is optional and only used to label direct
    call annotations.
    """
    if symbol is None:
        return _unavailable(
            None,
            "no function symbol available; CFG unavailable",
        )
    if symbol.size <= 0:
        return _unavailable(
            symbol,
            (
                f"function symbol {symbol.name} has size 0 and defines no "
                "range; CFG unavailable"
            ),
        )
    if decoded is None:
        return _unavailable(
            symbol,
            f"no decoded bytes supplied for function {symbol.name}; CFG unavailable",
        )

    decoded_start = decoded.base
    decoded_end = decoded.base + len(decoded.code)
    if decoded_start != symbol.address or decoded_end != symbol.end:
        return _unavailable(
            symbol,
            (
                f"decoded range [0x{decoded_start:x}, 0x{decoded_end:x}) does "
                f"not match function {symbol.name} range "
                f"[0x{symbol.address:x}, 0x{symbol.end:x}); CFG unavailable"
            ),
        )
    if decoded.incomplete:
        detail = decoded.error or f"{len(decoded.remaining)} undecoded byte(s)"
        return _unavailable(
            symbol,
            (
                f"decoding of function {symbol.name} is incomplete or invalid "
                f"({detail}); CFG unavailable"
            ),
            notes=tuple(note for note in (decoded.error,) if note),
        )
    if not decoded.instructions:
        return _unavailable(
            symbol,
            f"no instructions decoded for function {symbol.name}; CFG unavailable",
        )

    instructions = decoded.instructions
    expected = symbol.address
    for instruction in instructions:
        if instruction.address != expected:
            return _unavailable(
                symbol,
                (
                    f"decoded instructions are not contiguous at "
                    f"0x{expected:x} (next instruction at "
                    f"0x{instruction.address:x}); CFG unavailable"
                ),
            )
        expected = instruction.end
    if expected != symbol.end:
        return _unavailable(
            symbol,
            (
                f"decoded instructions end at 0x{expected:x}, not at function "
                f"end 0x{symbol.end:x}; CFG unavailable"
            ),
        )

    by_start: dict[int, int] = {
        instruction.address: index
        for index, instruction in enumerate(instructions)
    }

    # Leaders: function entry, valid in-function direct branch targets,
    # fallthrough after conditional branches, and code after ANY terminator
    # (including an unconditional jump: bytes after a jump are a separate,
    # normally unreachable block and must not be merged into the jump block).
    leaders: set[int] = {instructions[0].address}
    for index, instruction in enumerate(instructions):
        next_address = (
            instructions[index + 1].address
            if index + 1 < len(instructions)
            else None
        )
        if instruction.kind is BranchKind.COND:
            if next_address is not None:
                leaders.add(next_address)
            target = instruction.direct_target
            if (
                target is not None
                and symbol.address <= target < symbol.end
                and target in by_start
            ):
                leaders.add(target)
        elif instruction.kind is BranchKind.JMP:
            if next_address is not None:
                leaders.add(next_address)
            target = instruction.direct_target
            if (
                target is not None
                and symbol.address <= target < symbol.end
                and target in by_start
            ):
                leaders.add(target)
        elif instruction.kind in (BranchKind.RET, BranchKind.TRAP):
            if next_address is not None:
                leaders.add(next_address)

    sorted_leaders = sorted(leaders)
    block_id_by_start: dict[int, int] = {
        address: index for index, address in enumerate(sorted_leaders)
    }

    # First create raw block ranges in address order.
    raw_blocks: list[tuple[int, int, tuple[Instruction, ...]]] = []
    for block_index, leader in enumerate(sorted_leaders):
        start_index = by_start[leader]
        if block_index + 1 < len(sorted_leaders):
            stop_index = by_start[sorted_leaders[block_index + 1]]
        else:
            stop_index = len(instructions)
        block_instructions = instructions[start_index:stop_index]
        raw_blocks.append(
            (leader, block_instructions[-1].end, block_instructions)
        )

    # Build edges for each block.
    built: list[tuple[int, int, tuple[Instruction, ...], tuple[Edge, ...], tuple[CallAnnotation, ...]]] = []
    for start, end, block_instructions in raw_blocks:
        last = block_instructions[-1]
        edges: list[Edge] = []

        if last.kind is BranchKind.COND:
            target = last.direct_target
            if target is None:
                edges.append(
                    Edge(
                        kind=EDGE_UNKNOWN,
                        target_block=None,
                        target_address=None,
                        detail=(
                            f"conditional branch at 0x{last.address:x} "
                            f"({last.text}) has no direct target"
                        ),
                    )
                )
            else:
                edges.append(
                    _direct_edge(
                        EDGE_TAKEN,
                        target,
                        symbol,
                        block_id_by_start,
                    )
                )
            fallthrough = last.end
            if fallthrough < symbol.end:
                target_block = block_id_by_start.get(fallthrough)
                if target_block is not None:
                    edges.append(
                        Edge(
                            kind=EDGE_FALLTHROUGH,
                            target_block=target_block,
                            target_address=fallthrough,
                            detail=None,
                        )
                    )
                else:
                    edges.append(
                        Edge(
                            kind=EDGE_INVALID,
                            target_block=None,
                            target_address=fallthrough,
                            detail=(
                                f"F fallthrough target 0x{fallthrough:x} is "
                                "not a decoded instruction boundary"
                            ),
                        )
                    )
            else:
                edges.append(
                    Edge(
                        kind=EDGE_EXTERNAL,
                        target_block=None,
                        target_address=fallthrough,
                        detail=(
                            f"F fallthrough target 0x{fallthrough:x} leaves "
                            f"function {symbol.name}"
                        ),
                    )
                )
        elif last.kind is BranchKind.JMP:
            target = last.direct_target
            if target is None:
                edges.append(
                    Edge(
                        kind=EDGE_UNKNOWN,
                        target_block=None,
                        target_address=None,
                        detail=(
                            f"indirect jump at 0x{last.address:x} "
                            f"({last.text}); target unknown"
                        ),
                        indirect=True,
                    )
                )
            else:
                edges.append(
                    _direct_edge(
                        EDGE_GOTO,
                        target,
                        symbol,
                        block_id_by_start,
                    )
                )
        elif last.kind in (BranchKind.RET, BranchKind.TRAP):
            # Returns and traps have no successors.
            pass
        else:
            # Normal instructions and calls fall through.  At function end there
            # is no successor; otherwise a leader split creates an F edge.
            fallthrough = last.end
            if fallthrough < symbol.end:
                target_block = block_id_by_start.get(fallthrough)
                if target_block is not None:
                    edges.append(
                        Edge(
                            kind=EDGE_FALLTHROUGH,
                            target_block=target_block,
                            target_address=fallthrough,
                            detail=None,
                        )
                    )
                else:
                    edges.append(
                        Edge(
                            kind=EDGE_INVALID,
                            target_block=None,
                            target_address=fallthrough,
                            detail=(
                                f"F fallthrough target 0x{fallthrough:x} is "
                                "not a decoded instruction boundary"
                            ),
                        )
                    )

        calls = _call_annotations(block_instructions, symbols)
        built.append((start, end, block_instructions, tuple(edges), calls))

    # Reachability from the entry block over internal edges.
    entry_block_id = block_id_by_start[instructions[0].address]
    reachable: set[int] = {entry_block_id}
    queue: deque[int] = deque([entry_block_id])
    while queue:
        current_id = queue.popleft()
        for edge in built[current_id][3]:
            target_id = edge.target_block
            if target_id is not None and target_id not in reachable:
                reachable.add(target_id)
                queue.append(target_id)

    blocks = tuple(
        BasicBlock(
            id=block_id,
            start=start,
            end=end,
            instructions=block_instructions,
            edges=edges,
            reachable=block_id in reachable,
            calls=calls,
        )
        for block_id, (start, end, block_instructions, edges, calls) in enumerate(
            built
        )
    )

    notes: list[str] = []
    unreachable_count = sum(1 for block in blocks if not block.reachable)
    if unreachable_count:
        notes.append(
            f"{unreachable_count} basic block(s) are not reachable from the "
            "function entry"
        )

    return CFG(
        symbol=symbol,
        blocks=blocks,
        entry_block_id=entry_block_id,
        complete=True,
        available=True,
        reason=None,
        notes=tuple(notes),
    )


def build_cfg_from_bytes(
    code: bytes | bytearray | memoryview,
    symbol: Symbol | None,
    *,
    originals: OriginalBytes | None = None,
    symbols: SymbolTable | None = None,
    jump_tables: bool = False,
    call_edges: bool = False,
    indirect_markers: bool = True,
    **kwargs: object,
) -> CFG:
    _jt, _ce, _im = _normalize_options(dict(kwargs))
    jump_tables = bool(jump_tables or _jt)
    call_edges = bool(call_edges or _ce)
    indirect_markers = bool(indirect_markers and _im)
    """Decode ``code`` starting at ``symbol.address`` and build its CFG.

    ``code`` must start at the symbol start and cover the full symbol range for
    a complete CFG.  Active breakpoint originals can be overlaid first via
    ``originals`` (see :func:`disasm.overlay_original_bytes`).  If the symbol is
    missing or has size 0, the returned CFG is unavailable with a reason.
    """
    if symbol is None:
        return build_cfg(None, None, symbols=symbols, jump_tables=jump_tables, call_edges=call_edges, indirect_markers=indirect_markers)
    if symbol.size <= 0:
        return build_cfg(None, symbol, symbols=symbols, jump_tables=jump_tables, call_edges=call_edges, indirect_markers=indirect_markers)
    raw = bytes(code)
    overlaid = (
        overlay_original_bytes(raw, symbol.address, originals)
        if originals is not None
        else raw
    )
    decoded = decode_range(overlaid, symbol.address)
    return build_cfg(decoded, symbol, symbols=symbols, jump_tables=jump_tables, call_edges=call_edges, indirect_markers=indirect_markers)
