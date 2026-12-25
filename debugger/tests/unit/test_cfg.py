"""Unit tests for honest intraprocedural CFG construction."""

from __future__ import annotations

import pytest

from baremetal_onyx.cfg import (
    EDGE_EXTERNAL,
    EDGE_FALLTHROUGH,
    EDGE_GOTO,
    EDGE_INVALID,
    EDGE_TAKEN,
    EDGE_UNKNOWN,
    build_cfg,
    build_cfg_from_bytes,
)
from baremetal_onyx.disasm import decode_range
from baremetal_onyx.symbols import Symbol, SymbolTable


def _edges(block):
    return [(edge.kind, edge.target_block, edge.target_address) for edge in block.edges]


def test_if_else_diamond_has_taken_and_fallthrough_edges() -> None:
    # 0x1000: test edi,edi ; je 0x1009 ; mov eax,1 ; ret ; ret
    code = bytes.fromhex("85ff7405b801000000c3")
    symbol = Symbol("diamond", 0x1000, len(code))
    cfg = build_cfg(decode_range(code, symbol.address), symbol)

    assert cfg.available and cfg.complete
    assert cfg.function_name == "diamond"
    assert cfg.entry_block_id == 0
    assert len(cfg.blocks) == 3
    assert _edges(cfg.blocks[0]) == [
        (EDGE_TAKEN, 2, 0x1009),
        (EDGE_FALLTHROUGH, 1, 0x1004),
    ]
    assert _edges(cfg.blocks[1]) == [(EDGE_FALLTHROUGH, 2, 0x1009)]
    assert cfg.blocks[2].edges == ()
    assert all(block.reachable for block in cfg.blocks)
    assert cfg.block_containing(0x1005).id == 1
    assert cfg.entry_block.id == 0
    assert cfg.block_by_id(None) is None
    assert cfg.block_by_id(99) is None


def test_loop_has_back_edge_and_code_after_jump_is_separate_unreachable_block() -> None:
    # 0x2000: mov eax,0
    # 0x2005: add eax,1
    # 0x2008: cmp eax,0x10
    # 0x200d: jne 0x2005
    # 0x200f: jmp 0x2005
    # 0x2011: ret            (unreachable)
    code = bytes.fromhex("b80000000083c0013d1000000075f6ebf4c3")
    symbol = Symbol("loop", 0x2000, len(code))
    cfg = build_cfg(decode_range(code, symbol.address), symbol)

    assert cfg.available and cfg.complete
    assert len(cfg.blocks) == 4
    assert _edges(cfg.blocks[0]) == [(EDGE_FALLTHROUGH, 1, 0x2005)]
    assert _edges(cfg.blocks[1]) == [
        (EDGE_TAKEN, 1, 0x2005),
        (EDGE_FALLTHROUGH, 2, 0x200F),
    ]
    assert _edges(cfg.blocks[2]) == [(EDGE_GOTO, 1, 0x2005)]
    # The block after the unconditional jump must be split out, not merged
    # into the jump block, and is reported as unreachable.
    assert cfg.blocks[3].start == 0x2011
    assert cfg.blocks[3].edges == ()
    assert cfg.blocks[3].reachable is False
    assert any("not reachable" in note for note in cfg.notes)


def test_call_falls_through_without_creating_an_edge_and_is_annotated() -> None:
    # 0x3000: call 0x3010 ; nop ; ret
    code = bytes.fromhex("e80b00000090c3")
    symbol = Symbol("caller", 0x3000, len(code))
    helper = Symbol("helper", 0x3010, 1)
    symbols = SymbolTable((symbol, helper))
    cfg = build_cfg_from_bytes(code, symbol, symbols=symbols)

    assert cfg.available and cfg.complete
    assert len(cfg.blocks) == 1
    block = cfg.blocks[0]
    assert block.edges == ()
    assert len(block.calls) == 1
    call = block.calls[0]
    assert call.address == 0x3000
    assert call.target == 0x3010
    assert call.target_label == "helper"
    assert not call.indirect
    assert "helper" in call.text


def test_call_without_sized_symbol_still_annotates_raw_target() -> None:
    code = bytes.fromhex("e80b00000090c3")
    symbol = Symbol("caller", 0x3000, len(code))
    cfg = build_cfg_from_bytes(code, symbol, symbols=SymbolTable(()))
    call = cfg.blocks[0].calls[0]
    assert call.target_label is None
    assert "0x3010" in call.text


def test_indirect_jump_is_unknown_with_no_guessed_target() -> None:
    code = bytes.fromhex("ffe0")
    symbol = Symbol("indirect", 0x4000, len(code))
    cfg = build_cfg(decode_range(code, symbol.address), symbol)

    assert cfg.available and cfg.complete
    edges = cfg.blocks[0].edges
    assert len(edges) == 1
    assert edges[0].kind == EDGE_UNKNOWN
    assert edges[0].target_block is None
    assert edges[0].target_address is None
    assert "unknown" in (edges[0].detail or "")


def test_indirect_call_is_annotated_and_falls_through() -> None:
    # 0x4100: call rax (ff d0) ; ret (c3)
    code = bytes.fromhex("ffd0c3")
    symbol = Symbol("icall", 0x4100, len(code))
    cfg = build_cfg_from_bytes(code, symbol)
    assert cfg.available and cfg.complete
    block = cfg.blocks[0]
    assert block.edges == ()
    assert len(block.calls) == 1
    assert block.calls[0].indirect is True
    assert block.calls[0].target is None
    assert "indirect" in block.calls[0].text


def test_direct_jump_outside_function_is_external() -> None:
    code = bytes.fromhex("eb10")
    symbol = Symbol("jumper", 0x5000, len(code))
    cfg = build_cfg(decode_range(code, symbol.address), symbol)

    assert cfg.available and cfg.complete
    edges = cfg.blocks[0].edges
    assert len(edges) == 1
    assert edges[0].kind == EDGE_EXTERNAL
    assert edges[0].target_block is None
    assert edges[0].target_address == 0x5012
    assert "outside function" in (edges[0].detail or "")


def test_direct_branch_target_inside_instruction_is_invalid() -> None:
    # 0x6000: je 0x6003 (target is inside the mov at 0x6002..0x6007)
    code = bytes.fromhex("7401b801000000")
    symbol = Symbol("badtarget", 0x6000, len(code))
    cfg = build_cfg(decode_range(code, symbol.address), symbol)

    assert cfg.available and cfg.complete
    edges = cfg.blocks[0].edges
    assert edges[0].kind == EDGE_INVALID
    assert edges[0].target_address == 0x6003
    assert "mid-instruction" in (edges[0].detail or "")
    assert edges[1].kind == EDGE_FALLTHROUGH


def test_traps_and_returns_have_no_successors_and_split_trailing_code() -> None:
    # 0x7000: ud2 ; nop ; ret
    code = bytes.fromhex("0f0b90c3")
    symbol = Symbol("trapper", 0x7000, len(code))
    cfg = build_cfg(decode_range(code, symbol.address), symbol)

    assert cfg.available and cfg.complete
    assert cfg.blocks[0].edges == ()
    assert cfg.blocks[0].last_instruction.mnemonic == "ud2"
    assert cfg.blocks[1].start == 0x7002
    assert cfg.blocks[1].reachable is False


def test_unavailable_cases_report_reasons_and_no_fake_blocks() -> None:
    code = bytes.fromhex("c3")

    missing = build_cfg_from_bytes(code, None)
    assert not missing.available and not missing.complete
    assert "no function symbol" in (missing.reason or "")
    assert missing.blocks == ()

    zero = Symbol("zero", 0x1000, 0)
    zero_cfg = build_cfg_from_bytes(code, zero)
    assert not zero_cfg.available
    assert "size 0" in (zero_cfg.reason or "")

    symbol = Symbol("fn", 0x1000, 4)
    no_bytes = build_cfg(None, symbol)
    assert not no_bytes.available
    assert "no decoded bytes" in (no_bytes.reason or "")

    mismatch = build_cfg(decode_range(b"\xc3\xc3", 0x1000), symbol)
    assert not mismatch.available
    assert "does not match" in (mismatch.reason or "")


def test_invalid_bytes_make_cfg_unavailable() -> None:
    symbol = Symbol("bad", 0x8000, 2)
    cfg = build_cfg_from_bytes(bytes.fromhex("0f0a"), symbol)
    assert not cfg.available
    assert not cfg.complete
    assert "incomplete or invalid" in (cfg.reason or "")
    assert cfg.blocks == ()


def test_cfg_from_bytes_overlays_original_breakpoint_byte() -> None:
    # Live byte is 0xCC (int3); the original instruction is nop; ret.
    code = bytes.fromhex("ccc3")
    symbol = Symbol("overlay", 0x9000, len(code))
    cfg = build_cfg_from_bytes(code, symbol, originals={0x9000: 0x90})
    assert cfg.available and cfg.complete
    assert cfg.blocks[0].instructions[0].mnemonic == "nop"
    assert cfg.blocks[0].instructions[1].mnemonic == "ret"

    # Without the overlay, the 0xCC is decoded honestly as a trap, splitting
    # the trailing ret into an unreachable block.
    plain = build_cfg_from_bytes(code, symbol)
    assert plain.blocks[0].instructions[0].mnemonic == "int3"
    assert plain.blocks[1].reachable is False
