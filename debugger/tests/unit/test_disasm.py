"""Unit tests for Capstone decoding, anchoring, overlays, and disassembly views."""

from __future__ import annotations

import pytest

from baremetal_onyx.disasm import (
    BranchKind,
    build_disasm_view,
    decode_range,
    overlay_original_bytes,
)
from baremetal_onyx.symbols import Symbol, SymbolTable


# test_function (0x1000, 12 bytes):
#   0x1000: 85 ff          test edi, edi
#   0x1002: 74 06          je   0x100a
#   0x1004: e8 f7 0f 00 00 call 0x2000
#   0x1009: c3             ret
#   0x100a: 90             nop
#   0x100b: c3             ret
CODE = bytes.fromhex("85ff7406e8f70f0000c390c3")
BASE = 0x1000
TEST_FUNCTION = Symbol("test_function", BASE, len(CODE))
HELPER = Symbol("helper", 0x2000, 1)
SYMBOLS = SymbolTable((TEST_FUNCTION, HELPER))


def test_decode_range_classifies_real_instructions_and_targets() -> None:
    decoded = decode_range(CODE, BASE)

    assert decoded.complete
    assert decoded.error is None
    assert decoded.remaining == b""
    assert [ins.address for ins in decoded.instructions] == [
        0x1000,
        0x1002,
        0x1004,
        0x1009,
        0x100A,
        0x100B,
    ]
    assert [ins.kind for ins in decoded.instructions] == [
        BranchKind.NORMAL,
        BranchKind.COND,
        BranchKind.CALL,
        BranchKind.RET,
        BranchKind.NORMAL,
        BranchKind.RET,
    ]
    assert decoded.instructions[1].direct_target == 0x100A
    assert decoded.instructions[2].direct_target == 0x2000
    assert decoded.instructions[0].text == "test edi, edi"
    assert decoded.instructions[0].raw == b"\x85\xff"
    assert decoded.instruction_at(0x1004) == decoded.instructions[2]
    assert decoded.index_at(0x1003) is None
    assert decoded.containing_instruction(0x1005) == decoded.instructions[2]


def test_decode_range_reports_invalid_and_truncated_tail_without_padding() -> None:
    for raw in (bytes.fromhex("0f0a"), bytes.fromhex("48")):
        decoded = decode_range(raw, BASE)
        assert not decoded.complete
        assert decoded.incomplete
        assert decoded.instructions == ()
        assert decoded.remaining == raw
        assert decoded.error is not None
        assert decoded.error_offset == BASE
        assert decoded.decoded_end == BASE


def test_branch_kind_predicates_and_aliases() -> None:
    decoded = decode_range(CODE, BASE)
    normal, cond, call, ret = decoded.instructions[:4]
    assert normal.is_normal and not normal.is_conditional
    assert cond.is_conditional and cond.is_direct
    assert call.is_call and call.is_direct
    assert ret.is_return and ret.is_terminator
    assert not normal.is_terminator
    assert cond.op_str == cond.operands == "0x100a"
    assert cond.branch is BranchKind.COND


def test_direct_target_normalizes_signed_relative_target_for_high_half() -> None:
    # 0xffffffff80000000: eb fe  jmp 0xffffffff80000000 (back to self)
    decoded = decode_range(bytes.fromhex("ebfe"), 0xFFFFFFFF80000000)
    assert decoded.complete
    instruction = decoded.instructions[0]
    assert instruction.kind is BranchKind.JMP
    assert instruction.direct_target == 0xFFFFFFFF80000000
    assert instruction.is_jump and instruction.is_direct


def test_unconditional_and_indirect_jumps_have_expected_target_metadata() -> None:
    direct = decode_range(bytes.fromhex("eb10"), 0x1000).instructions[0]
    assert direct.direct_target == 0x1012
    indirect = decode_range(bytes.fromhex("ffe0"), 0x1000).instructions[0]
    assert indirect.kind is BranchKind.JMP
    assert indirect.direct_target is None
    assert indirect.is_indirect and not indirect.is_direct


def test_trap_and_call_classification() -> None:
    assert decode_range(bytes.fromhex("0f0b"), 0x1000).instructions[0].kind is BranchKind.TRAP
    assert decode_range(bytes.fromhex("cc"), 0x1000).instructions[0].kind is BranchKind.TRAP
    assert decode_range(bytes.fromhex("f4"), 0x1000).instructions[0].kind is BranchKind.TRAP
    call = decode_range(bytes.fromhex("e80b000000"), 0x3000).instructions[0]
    assert call.kind is BranchKind.CALL
    assert call.direct_target == 0x3010


def test_anchored_view_uses_function_start_and_labels_direct_targets() -> None:
    view = build_disasm_view(CODE, BASE, 0x1004, SYMBOLS)

    assert view.aligned and not view.fallback
    assert view.context_verified
    assert view.anchor_kind == "symbol"
    assert view.anchor_address == BASE
    assert view.decode_start == BASE
    assert view.symbol == TEST_FUNCTION
    assert view.complete
    assert view.note is None
    assert view.current_instruction is not None
    assert view.current_instruction.address == 0x1004
    call_line = view.current_line
    assert call_line is not None and call_line.target_label == "helper"
    assert call_line.target_symbol == HELPER
    assert call_line.target_offset == 0
    assert call_line.target_is_symbol_start
    cond_line = next(line for line in view.lines if line.address == 0x1002)
    assert cond_line.target_label == "test_function+0xa"
    assert cond_line.target_offset == 0xA
    assert not cond_line.target_is_symbol_start


def test_mid_instruction_address_is_reported_misaligned_with_fallback_start() -> None:
    view = build_disasm_view(CODE, BASE, 0x1005, SYMBOLS)

    assert not view.aligned
    assert view.fallback
    assert not view.context_verified
    assert view.anchor_address == BASE
    assert view.decode_start == 0x1005
    assert view.misaligned_instruction is not None
    assert view.misaligned_instruction.address == 0x1004
    assert view.note is not None
    assert "misaligned" in view.note
    assert view.lines
    assert view.lines[0].address == 0x1005


def test_breakpoint_original_bytes_are_overlaid_not_shown_as_int3() -> None:
    live = bytearray(CODE)
    live[0x1000 - BASE] = 0xCC
    view = build_disasm_view(
        bytes(live),
        BASE,
        0x1000,
        SYMBOLS,
        originals={0x1000: 0x85},
        breakpoints={0x1000},
    )

    assert view.aligned
    assert view.lines[0].text == "test edi, edi"
    assert view.lines[0].breakpoint is True
    assert view.lines[0].instruction.raw == b"\x85\xff"


def test_unanchored_view_decodes_from_requested_address_or_window() -> None:
    raw = bytes.fromhex("9090c3")
    view = build_disasm_view(raw, 0x4000, 0x4001, SYMBOLS)
    assert view.anchor_kind == "address"
    assert not view.context_verified
    assert view.decode_start == 0x4001
    assert view.lines[0].address == 0x4001
    assert "no containing symbol" in (view.note or "")

    windowed = build_disasm_view(
        raw, 0x4000, 0x4001, SYMBOLS, window_start=0x4000
    )
    assert windowed.anchor_kind == "window"
    assert windowed.anchor_address == 0x4000
    assert windowed.decode_start == 0x4000
    assert windowed.context_verified
    assert "caller-supplied window start" in (windowed.note or "")


def test_view_rejects_out_of_range_address_and_bad_window_start() -> None:
    outside = build_disasm_view(CODE, BASE, 0x2000, SYMBOLS)
    assert outside.lines == ()
    assert outside.decode is None
    assert outside.note is not None and "outside provided bytes" in outside.note

    ignored = build_disasm_view(
        CODE, BASE, 0x1004, SYMBOLS, window_start=0x9999
    )
    # A containing symbol still anchors the decode; the bad window is ignored.
    assert ignored.aligned
    assert ignored.anchor_kind == "symbol"


def test_incomplete_symbol_bytes_are_flagged() -> None:
    short = CODE[:4]
    view = build_disasm_view(short, BASE, 0x1002, SYMBOLS)
    assert view.aligned
    assert view.note is not None
    assert "not fully available" in view.note


def test_symbol_start_missing_from_buffer_falls_back_without_backward_decode() -> None:
    # Buffer starts mid-function, so the symbol start cannot be decoded.
    view = build_disasm_view(CODE[4:], BASE + 4, 0x1009, SYMBOLS)
    assert view.anchor_kind == "address"
    assert not view.context_verified
    assert view.decode_start == 0x1009
    assert view.lines[0].address == 0x1009
    assert view.note is not None
    assert "not available" in view.note


def test_empty_bytes_and_negative_window_counts_are_handled() -> None:
    empty = build_disasm_view(b"", BASE, BASE, SYMBOLS)
    assert empty.lines == ()
    assert "no bytes provided" in (empty.note or "")

    with pytest.raises(ValueError):
        build_disasm_view(CODE, BASE, BASE, before=-1)
    with pytest.raises(ValueError):
        build_disasm_view(CODE, BASE, BASE, after=-1)


def test_overlay_original_bytes_validates_range_and_overlap() -> None:
    raw = bytes(CODE)
    assert overlay_original_bytes(raw, BASE, {BASE: 0x90})[0] == 0x90
    assert overlay_original_bytes(raw, BASE, [(BASE, b"\x90\x90")])[:2] == b"\x90\x90"
    with pytest.raises(ValueError, match="outside"):
        overlay_original_bytes(raw, BASE, {BASE - 1: 0x90})
    with pytest.raises(ValueError, match="overlap"):
        overlay_original_bytes(raw, BASE, {BASE: b"\x90\x90", BASE + 1: 0x90})
    with pytest.raises(ValueError, match="out of range"):
        overlay_original_bytes(raw, BASE, {BASE: 0x1FF})
    with pytest.raises(TypeError):
        overlay_original_bytes(raw, BASE, {BASE: True})
    with pytest.raises(ValueError, match="empty"):
        overlay_original_bytes(raw, BASE, {BASE: b""})
    with pytest.raises(TypeError):
        overlay_original_bytes(raw, BASE, [("x", 0)])


def test_view_window_before_and_after_limit_lines() -> None:
    view = build_disasm_view(CODE, BASE, 0x1004, SYMBOLS, before=1, after=1)
    assert [line.address for line in view.lines] == [0x1002, 0x1004, 0x1009]
    assert view.current_index == 1
    full = build_disasm_view(CODE, BASE, 0x1004, SYMBOLS, before=None, after=None)
    assert len(full.lines) == len(decode_range(CODE, BASE).instructions)
