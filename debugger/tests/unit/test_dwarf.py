"""Unit tests for the pure DWARF parser and variable evaluator.

The fixture ELF is compiled by the host C compiler in ``conftest.py``. No
kernel image and no QEMU are required; every target read is supplied by the
test at the memory-reader boundary.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from baremetal_onyx.dwarf import (
    CfaRow,
    CfiFunction,
    DwarfError,
    DwarfInfo,
    ExprOp,
    MemberInfo,
    TypeInfo,
    VariableLocation,
    VariableSpec,
    evaluate_expression,
    format_value,
)
from elftools.elf.elffile import ELFFile

FIXTURE_GLOBALS = {
    "g_point": "{x = 3, y = -4}",
    "g_union": "{i = 9}",
    "g_signed": "-12345",
    "g_unsigned": "4000000000",
    "g_bool": "true",
    "g_char": "65",
    "g_array": "[1, 2, 3, 4]",
    "g_matrix": "[[1, 2, 3], [4, 5, 6]]",
    "g_static": "77",
}


def elf_reader(path: Path):  # type: ignore[no-untyped-def]
    """Return an async reader backed by the ELF's file-backed load segments."""
    stream = BytesIO(path.read_bytes())
    elf = ELFFile(stream)
    segments: list[tuple[int, int, int]] = []
    for segment in elf.iter_segments():
        if segment["p_type"] != "PT_LOAD":
            continue
        segments.append(
            (
                int(segment["p_vaddr"]),
                int(segment["p_filesz"]),
                int(segment["p_offset"]),
            )
        )

    async def read(address: int, length: int) -> bytes:
        for start, size, offset in segments:
            if start <= address and address + length <= start + size:
                stream.seek(offset + (address - start))
                data = stream.read(length)
                if len(data) != length:
                    raise OSError("short fixture ELF read")
                return data
        raise OSError(f"address 0x{address:x} is not file-backed")

    return read


def ops(*items: tuple[str, tuple[int, ...] | int]) -> tuple[ExprOp, ...]:
    result: list[ExprOp] = []
    for name, args in items:
        if isinstance(args, int):
            args = (args,)
        result.append(ExprOp(name, tuple(args)))
    return tuple(result)


def signed32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - (1 << 32) if value >= (1 << 31) else value


@pytest.mark.parametrize(("name", "version"), [("v4", 4), ("v5", 5)])
@pytest.mark.asyncio
async def test_dwarf_parses_globals_and_formats_fixture_values(  # type: ignore[no-untyped-def]
    dwarf_fixture_factory, name: str, version: int
) -> None:
    path = dwarf_fixture_factory(name, dwarf_version=version)
    info = DwarfInfo.from_elf(path)
    assert info.address_size == 8
    read = elf_reader(path)

    evaluated = {
        item.name: item for item in await info.inspect_at(0, {}, read, include_globals=True)
    }
    for variable_name, expected in FIXTURE_GLOBALS.items():
        row = evaluated[variable_name]
        assert row.error is None, (variable_name, row.error)
        assert row.value == expected, (variable_name, row.value, expected)
        assert row.scope == "global"

    by_name = {variable.name: variable for variable in info.global_variables()}
    signed_addr = by_name["g_signed"].locations[0].ops[0].args[0]
    point_addr = by_name["g_point"].locations[0].ops[0].args[0]
    ptr = evaluated["g_ptr"]
    assert ptr.error is None and ptr.type_name == "int *"
    assert ptr.value == f"0x{signed_addr:x}"
    point_ptr = evaluated["g_point_ptr"]
    assert point_ptr.error is None
    assert point_ptr.value == f"0x{point_addr:x}"
    assert evaluated["g_matrix"].address is not None
    assert evaluated["g_array"].byte_size == 16


@pytest.mark.parametrize(("name", "version"), [("v4", 4), ("v5", 5)])
@pytest.mark.asyncio
async def test_dwarf_locals_use_lexical_scope_cfi_and_frame_base(  # type: ignore[no-untyped-def]
    dwarf_fixture_factory, name: str, version: int
) -> None:
    path = dwarf_fixture_factory(name, dwarf_version=version)
    info = DwarfInfo.from_elf(path)
    function = next(function for function in info._functions if function.name == "compute")
    entry_pc = function.ranges[0][0]
    inner = next(variable for variable in function.variables if variable.name == "inner")
    assert inner.range_filters
    begin, end = inner.range_filters[0][0]
    pc_inside = begin + 1
    assert pc_inside < end

    assert info.function_at(entry_pc) is function
    assert info.function_at(end + 1000) is None
    assert info.find_variable("inner", entry_pc, include_globals=False) is None
    assert info.find_variable("inner", pc_inside, include_globals=False) is inner
    assert info.find_variable("a", entry_pc, include_globals=False) is not None
    assert info.find_variable("g_signed", entry_pc) is not None
    assert info.find_variable("g_signed", entry_pc, include_globals=False) is None

    entry_names = [variable.name for variable in info.variables_at(entry_pc, include_globals=False)]
    assert "inner" not in entry_names
    inside_names = [
        variable.name for variable in info.variables_at(pc_inside, include_globals=False)
    ]
    assert inside_names == ["a", "b", "local", "arr", "inner"]

    assert info.compute_cfa(entry_pc, {"rsp": 0x7000}) == 0x7008
    assert info.compute_cfa(pc_inside, {"rbp": 0x7000, "rsp": 0x6F00}) == 0x7010
    with pytest.raises(DwarfError, match="rbp"):
        info.compute_cfa(pc_inside, {"rsp": 0x6F00})
    with pytest.raises(DwarfError, match="no CFI"):
        info.compute_cfa(0x1234, {"rsp": 0x7000})

    reads: list[tuple[int, int]] = []

    async def stack_reader(address: int, length: int) -> bytes:
        reads.append((address, length))
        if 0x6F00 <= address and address + length <= 0x7200:
            return bytes([0x20]) * length
        raise OSError(f"unmapped stack address 0x{address:x}")

    registers = {"rbp": 0x7000, "rsp": 0x6F00, "rip": pc_inside}
    evaluated = {
        item.name: item
        for item in await info.inspect_at(pc_inside, registers, stack_reader, include_globals=False)
    }
    for variable_name in ("a", "b", "local", "inner"):
        row = evaluated[variable_name]
        assert row.error is None, (variable_name, row.error)
        assert row.value == "538976288"
        assert row.address is not None
        assert (row.address, 4) in reads
    array_row = evaluated["arr"]
    assert array_row.error is None
    assert array_row.value == "[538976288, 538976288, 538976288]"
    assert array_row.byte_size == 12
    assert array_row.address is not None

    elf_read = elf_reader(path)

    async def combined_reader(address: int, length: int) -> bytes:
        if 0x6F00 <= address and address + length <= 0x7200:
            return bytes([0x20]) * length
        return bytes(await elf_read(address, length))

    all_rows = await info.inspect_at(pc_inside, registers, combined_reader)
    assert any(row.name == "g_signed" and row.value == "-12345" for row in all_rows)


@pytest.mark.asyncio
async def test_compute_cfa_handles_unsupported_rows(  # type: ignore[no-untyped-def]
    dwarf_fixture_factory,
) -> None:
    path = dwarf_fixture_factory("v5")
    real = DwarfInfo.from_elf(path)
    info = DwarfInfo(
        address_size=8,
        globals=real.global_variables(),
        functions=(),
        target_functions=(),
        cfi=(
            CfiFunction(
                0x1000,
                0x2000,
                (
                    CfaRow(0x1000, 7, 8),
                    CfaRow(0x1100, None, None, True),
                    CfaRow(0x1200, None, 8),
                    CfaRow(0x1300, 99, 8),
                ),
            ),
        ),
    )
    assert info.compute_cfa(0x1000, {"rsp": 0x8000}) == 0x8008
    with pytest.raises(DwarfError, match="unsupported CFA expression"):
        info.compute_cfa(0x1100, {"rsp": 0x8000})
    with pytest.raises(DwarfError, match="no CFA register"):
        info.compute_cfa(0x1200, {"rsp": 0x8000})
    with pytest.raises(DwarfError, match="unsupported CFA register"):
        info.compute_cfa(0x1300, {"rsp": 0x8000})


@pytest.mark.asyncio
async def test_evaluate_expression_location_forms() -> None:
    assert (await evaluate_expression(ops(("DW_OP_addr", 0x1234)), registers={})).value == 0x1234

    result = await evaluate_expression(ops(("DW_OP_reg5", ())), registers={"rdi": 0x55})
    assert result.kind == "register" and result.value == 0x55
    result = await evaluate_expression(ops(("DW_OP_regx", 7)), registers={"RSP": 0x8000})
    assert result.kind == "register" and result.value == 0x8000
    with pytest.raises(DwarfError, match="trailing"):
        await evaluate_expression(ops(("DW_OP_reg5", ()), ("DW_OP_nop", ())), registers={"rdi": 1})
    with pytest.raises(DwarfError, match="unsupported DWARF register"):
        await evaluate_expression(ops(("DW_OP_reg99", ())), registers={})
    with pytest.raises(DwarfError, match="unavailable"):
        await evaluate_expression(ops(("DW_OP_reg5", ())), registers={})

    result = await evaluate_expression(ops(("DW_OP_breg5", 16)), registers={"rdi": 0x100})
    assert result.kind == "address" and result.address == 0x110
    result = await evaluate_expression(ops(("DW_OP_bregx", (7, -8))), registers={"rsp": 0x8000})
    assert result.address == 0x7FF8
    with pytest.raises(DwarfError, match="missing operands"):
        await evaluate_expression(ops(("DW_OP_bregx", (7,))), registers={"rsp": 0x8000})

    result = await evaluate_expression(ops(("DW_OP_call_frame_cfa", ())), registers={}, cfa=0x5000)
    assert result.address == 0x5000
    with pytest.raises(DwarfError, match="requires CFI"):
        await evaluate_expression(ops(("DW_OP_call_frame_cfa", ())), registers={})

    result = await evaluate_expression(
        ops(("DW_OP_fbreg", -16)),
        registers={},
        frame_base=0x4000,
        cfa=0x5000,
    )
    assert result.address == 0x3FF0
    result = await evaluate_expression(ops(("DW_OP_fbreg", -16)), registers={}, cfa=0x5000)
    assert result.address == 0x4FF0
    with pytest.raises(DwarfError, match="requires a frame base or CFA"):
        await evaluate_expression(ops(("DW_OP_fbreg", -16)), registers={})
    with pytest.raises(DwarfError, match="missing its offset"):
        await evaluate_expression(ops(("DW_OP_fbreg", ())), registers={})


@pytest.mark.parametrize(
    ("name", "left", "right", "expected"),
    [
        ("DW_OP_plus", 7, 5, 12),
        ("DW_OP_minus", 7, 5, 2),
        ("DW_OP_minus", 5, 7, -2),
        ("DW_OP_mul", 6, 7, 42),
        ("DW_OP_div", 7, 2, 3),
        ("DW_OP_div", -7, 2, -3),
        ("DW_OP_mod", 7, 2, 1),
        ("DW_OP_mod", -7, 2, -1),
        ("DW_OP_and", 6, 3, 2),
        ("DW_OP_or", 6, 3, 7),
        ("DW_OP_xor", 6, 3, 5),
        ("DW_OP_shl", 3, 4, 48),
        ("DW_OP_shr", 48, 4, 3),
        ("DW_OP_shra", -16, 2, -4),
        ("DW_OP_eq", 5, 5, 1),
        ("DW_OP_ne", 5, 6, 1),
        ("DW_OP_lt", 5, 6, 1),
        ("DW_OP_le", 6, 6, 1),
        ("DW_OP_gt", 7, 6, 1),
        ("DW_OP_ge", 6, 6, 1),
    ],
)
@pytest.mark.asyncio
async def test_evaluate_expression_binary_math(
    name: str, left: int, right: int, expected: int
) -> None:
    result = await evaluate_expression(
        ops(
            ("DW_OP_consts", left),
            ("DW_OP_consts", right),
            (name, ()),
            ("DW_OP_stack_value", ()),
        ),
        registers={},
    )
    assert result.kind == "value"
    assert result.value == expected


@pytest.mark.asyncio
async def test_evaluate_expression_stack_and_immediate_ops() -> None:
    cases = [
        (ops(("DW_OP_constu", 7), ("DW_OP_stack_value", ())), 7),
        (ops(("DW_OP_const", 9), ("DW_OP_stack_value", ())), 9),
        (ops(("DW_OP_lit3", ()), ("DW_OP_plus_uconst", 4), ("DW_OP_stack_value", ())), 7),
        (
            ops(
                ("DW_OP_lit5", ()), ("DW_OP_dup", ()), ("DW_OP_plus", ()), ("DW_OP_stack_value", ())
            ),
            10,
        ),
        (
            ops(
                ("DW_OP_lit5", ()),
                ("DW_OP_lit9", ()),
                ("DW_OP_drop", ()),
                ("DW_OP_stack_value", ()),
            ),
            5,
        ),
        (
            ops(
                ("DW_OP_lit2", ()),
                ("DW_OP_lit9", ()),
                ("DW_OP_over", ()),
                ("DW_OP_plus", ()),
                ("DW_OP_stack_value", ()),
            ),
            11,
        ),
        (
            ops(
                ("DW_OP_lit2", ()),
                ("DW_OP_lit9", ()),
                ("DW_OP_swap", ()),
                ("DW_OP_minus", ()),
                ("DW_OP_stack_value", ()),
            ),
            7,
        ),
        (
            ops(
                ("DW_OP_lit1", ()),
                ("DW_OP_lit2", ()),
                ("DW_OP_lit3", ()),
                ("DW_OP_rot", ()),
                ("DW_OP_stack_value", ()),
            ),
            2,
        ),
        (
            ops(
                ("DW_OP_lit1", ()),
                ("DW_OP_lit2", ()),
                ("DW_OP_lit3", ()),
                ("DW_OP_rot", ()),
                ("DW_OP_drop", ()),
                ("DW_OP_drop", ()),
                ("DW_OP_stack_value", ()),
            ),
            3,
        ),
        (
            ops(
                ("DW_OP_lit10", ()),
                ("DW_OP_lit20", ()),
                ("DW_OP_lit30", ()),
                ("DW_OP_pick", 2),
                ("DW_OP_stack_value", ()),
            ),
            10,
        ),
        (
            ops(
                ("DW_OP_lit4", ()), ("DW_OP_neg", ()), ("DW_OP_abs", ()), ("DW_OP_stack_value", ())
            ),
            4,
        ),
        (ops(("DW_OP_lit0", ()), ("DW_OP_not", ()), ("DW_OP_stack_value", ())), -1),
    ]
    for expression, expected in cases:
        result = await evaluate_expression(expression, registers={})
        assert result.kind == "value"
        assert result.value == expected, expression


@pytest.mark.asyncio
async def test_evaluate_expression_deref_reads_exact_bytes() -> None:
    reads: list[tuple[int, int]] = []

    async def reader(address: int, length: int) -> bytes:
        reads.append((address, length))
        return (0x1122334455667788).to_bytes(8, "little")[:length]

    expression = ops(
        ("DW_OP_addr", 0x2000),
        ("DW_OP_deref", ()),
        ("DW_OP_stack_value", ()),
    )
    result = await evaluate_expression(expression, registers={}, read_memory=reader)
    assert result.value == 0x1122334455667788
    assert reads == [(0x2000, 8)]

    reads.clear()
    result = await evaluate_expression(
        ops(
            ("DW_OP_addr", 0x2000),
            ("DW_OP_deref_size", 4),
            ("DW_OP_stack_value", ()),
        ),
        registers={},
        read_memory=reader,
    )
    assert result.value == 0x55667788
    assert reads == [(0x2000, 4)]

    with pytest.raises(DwarfError, match="between 1 and 8"):
        await evaluate_expression(
            ops(
                ("DW_OP_addr", 0x2000),
                ("DW_OP_deref_size", 0),
                ("DW_OP_stack_value", ()),
            ),
            registers={},
            read_memory=reader,
        )
    with pytest.raises(DwarfError, match="requires a memory reader"):
        await evaluate_expression(ops(("DW_OP_addr", 0x2000), ("DW_OP_deref", ())), registers={})
    with pytest.raises(DwarfError, match="out of range"):
        await evaluate_expression(
            ops(
                ("DW_OP_addr", (1 << 64) - 2),
                ("DW_OP_deref", ()),
                ("DW_OP_stack_value", ()),
            ),
            registers={},
            read_memory=reader,
        )
    with pytest.raises(DwarfError, match="cannot read target memory"):
        await evaluate_expression(
            ops(("DW_OP_addr", 0x2000), ("DW_OP_deref", ())),
            registers={},
            read_memory=lambda address, length: (_ for _ in ()).throw(
                OSError("unreachable")
            ),
        )

    async def short_reader(address: int, length: int) -> bytes:
        return b"\x00"

    with pytest.raises(DwarfError, match="short read"):
        await evaluate_expression(
            ops(("DW_OP_addr", 0x2000), ("DW_OP_deref", ())),
            registers={},
            read_memory=short_reader,
        )


@pytest.mark.asyncio
async def test_evaluate_expression_errors_are_explicit() -> None:
    cases = [
        (ops(), "produced no location"),
        (ops(("DW_OP_lit1", ()), ("DW_OP_lit2", ())), "left extra values"),
        (ops(("DW_OP_plus", ())), "underflow"),
        (ops(("DW_OP_constu", 1), ("DW_OP_constu", 0), ("DW_OP_div", ())), "division by zero"),
        (ops(("DW_OP_stack_value", ())), "empty stack"),
        (ops(("DW_OP_implicit_pointer", 0)), "unsupported DWARF expression"),
        (ops(("DW_OP_addr", ())), "missing its address"),
        (ops(("DW_OP_constu", ())), "missing its constant"),
        (ops(("DW_OP_constu", 1), ("DW_OP_plus_uconst", ())), "missing its operand"),
        (ops(("DW_OP_lit1", ()), ("DW_OP_pick", 4)), "underflow"),
        (ops(("DW_OP_breg5", ())), "missing its offset"),
        (ops(("DW_OP_const_type", 0)), "unsupported DWARF expression"),
        (ops(("DW_OP_constu", 1), ("DW_OP_constu", 64), ("DW_OP_shl", ())), "shift count"),
        (ops(("DW_OP_constu", 1 << 63), ("DW_OP_constu", 2), ("DW_OP_mul", ())), "overflow"),
        (ops(*(((("DW_OP_lit1", ())),) * 257)), "too deep"),
        (ops(*(((("DW_OP_nop", ())),) * 4097)), "too many operations"),
    ]
    for expression, message in cases:
        with pytest.raises(DwarfError, match=message):
            await evaluate_expression(expression, registers={"rdi": 1}, pointer_size=8)


@pytest.mark.asyncio
async def test_evaluate_variable_immediate_errors_and_limits() -> None:
    int_type = TypeInfo("base", "int", 4, signed=True, encoding=5)

    async def reader(address: int, length: int) -> bytes:
        return b"\x01\x00\x00\x00"

    immediate = VariableSpec(
        "imm",
        int_type,
        "local",
        locations=(VariableLocation(ops(("DW_OP_lit1", ()), ("DW_OP_stack_value", ()))),),
    )
    info = DwarfInfo(
        address_size=8,
        globals=(),
        functions=(),
        target_functions=(),
        cfi=(),
    )
    result = await info.evaluate_variable(immediate, 0, {}, reader)
    assert result.value == "1"
    assert result.address is None
    assert result.error is None

    unsupported = VariableSpec(
        "bad",
        int_type,
        "local",
        locations=(
            VariableLocation(
                ops(
                    ("DW_OP_implicit_pointer", 0),
                )
            ),
        ),
    )
    result = await info.evaluate_variable(unsupported, 0, {}, reader)
    assert result.value is None
    assert result.error is not None and "implicit_pointer" in result.error

    location_error = VariableSpec(
        "bad_location", int_type, "local", location_error="unsupported location"
    )
    result = await info.evaluate_variable(location_error, 0, {}, reader)
    assert result.value is None and "unsupported location" in (result.error or "")

    ranged = VariableSpec(
        "ranged",
        int_type,
        "local",
        locations=(VariableLocation(ops(("DW_OP_addr", 0x1000)), ranges=((0, 10),)),),
    )
    result = await info.evaluate_variable(ranged, 20, {}, reader)
    assert result.value is None and "unavailable at this PC" in (result.error or "")

    huge = VariableSpec(
        "huge",
        TypeInfo("array", "unsigned char[131072]", 1 << 17, encoding=7),
        "global",
        locations=(VariableLocation(ops(("DW_OP_addr", 0x1000))),),
    )

    async def forbidden_reader(address: int, length: int) -> bytes:
        raise AssertionError("oversized variable must not read target memory")

    result = await info.evaluate_variable(huge, 0, {}, forbidden_reader)
    assert result.value is None and "too large" in (result.error or "")

    zero_size = VariableSpec(
        "zero",
        TypeInfo("unknown", "void", None),
        "global",
        locations=(VariableLocation(ops(("DW_OP_addr", 0x1000))),),
    )
    result = await info.evaluate_variable(zero_size, 0, {}, reader)
    assert result.value is None and "no known byte size" in (result.error or "")

    async def short_reader(address: int, length: int) -> bytes:
        return b"\x01"

    addressed = VariableSpec(
        "addressed",
        int_type,
        "global",
        locations=(VariableLocation(ops(("DW_OP_addr", 0x1000))),),
    )
    result = await info.evaluate_variable(addressed, 0, {}, short_reader)
    assert result.value is None and "expected 4 bytes, got 1" in (result.error or "")

    array_type = TypeInfo("array", "int[2]", 8, element=int_type, dimensions=(2,))
    immediate_array = VariableSpec(
        "arr",
        array_type,
        "local",
        locations=(VariableLocation(ops(("DW_OP_lit1", ()), ("DW_OP_stack_value", ()))),),
    )
    result = await info.evaluate_variable(immediate_array, 0, {}, reader)
    assert result.value is None and "cannot be formatted from an immediate" in (result.error or "")

    out_of_range = VariableSpec(
        "range",
        int_type,
        "global",
        locations=(VariableLocation(ops(("DW_OP_addr", (1 << 64) - 2))),),
    )
    result = await info.evaluate_variable(out_of_range, 0, {}, reader)
    assert result.value is None and "out of range" in (result.error or "")


def test_format_value_supports_common_types() -> None:
    int_type = TypeInfo("base", "int", 4, signed=True, encoding=5)
    unsigned_type = TypeInfo("base", "unsigned int", 4, signed=False, encoding=7)
    bool_type = TypeInfo("base", "_Bool", 1, signed=False, encoding=2)
    pointer_type = TypeInfo("pointer", "int *", 8, pointee=int_type)
    array_type = TypeInfo("array", "int[3]", 12, element=int_type, dimensions=(3,))
    matrix_type = TypeInfo("array", "int[2][2]", 16, element=int_type, dimensions=(2, 2))
    struct_type = TypeInfo(
        "struct",
        "struct Pair",
        8,
        members=(
            MemberInfo("x", int_type, 0),
            MemberInfo("y", int_type, 4),
        ),
    )
    union_type = TypeInfo(
        "union",
        "union Value",
        4,
        members=(
            MemberInfo("i", int_type, 0),
            MemberInfo("u", unsigned_type, 0),
        ),
    )
    opaque_type = TypeInfo("opaque", "struct Hidden", 2)

    assert format_value(int_type, (-12345).to_bytes(4, "little", signed=True)) == "-12345"
    assert format_value(unsigned_type, (4000000000).to_bytes(4, "little")) == "4000000000"
    assert format_value(bool_type, b"\x01") == "true"
    assert format_value(bool_type, b"\x00") == "false"
    assert format_value(pointer_type, (0x1234).to_bytes(8, "little")) == "0x1234"
    assert (
        format_value(
            array_type,
            (1).to_bytes(4, "little") + (2).to_bytes(4, "little") + (3).to_bytes(4, "little"),
        )
        == "[1, 2, 3]"
    )
    assert (
        format_value(
            matrix_type,
            b"".join(value.to_bytes(4, "little") for value in (1, 2, 3, 4)),
        )
        == "[[1, 2], [3, 4]]"
    )
    assert (
        format_value(
            struct_type,
            (3).to_bytes(4, "little") + (-4).to_bytes(4, "little", signed=True),
        )
        == "{x = 3, y = -4}"
    )
    assert format_value(union_type, (9).to_bytes(4, "little")) == "{i = 9}"
    assert format_value(opaque_type, b"\x01\x02") == "<struct Hidden 0x201>"
    assert format_value(int_type, b"\x00\x00\x00\x00", depth=17) == "<...>"

    float_type = TypeInfo("base", "float", 4, signed=True, encoding=4)
    double_type = TypeInfo("base", "double", 8, signed=True, encoding=4)
    complex_float = TypeInfo("base", "float _Complex", 8, signed=True, encoding=3)
    complex_double = TypeInfo("base", "double _Complex", 16, signed=True, encoding=3)
    assert format_value(float_type, b"\x00\x00\xc0\x3f") == "1.5"
    assert format_value(double_type, b"\x00\x00\x00\x00\x00\x00\xf0\x3f") == "1.0"
    assert (
        format_value(
            complex_float,
            b"\x00\x00\x80\x3f\x00\x00\x00\x40",
        )
        == "1.0+2.0i"
    )
    assert (
        format_value(
            complex_double,
            b"\x00\x00\x00\x00\x00\x00\xf0\x3f" + b"\x00\x00\x00\x00\x00\x00\xf0\xbf",
        )
        == "1.0-1.0i"
    )

    big_array = TypeInfo("array", "int[300]", 1200, element=int_type, dimensions=(300,))
    rendered = format_value(big_array, b"\x01\x00\x00\x00" * 300)
    assert rendered.startswith("[1, 1, 1")
    assert rendered.endswith("... (300 elements)]")

    nested = TypeInfo(
        "array",
        "int[20][20]",
        1600,
        element=TypeInfo("array", "int[20]", 80, element=int_type, dimensions=(20,)),
        dimensions=(20,),
    )
    nested_text = format_value(nested, b"\x01\x00\x00\x00" * 400)
    assert nested_text.count("1") <= 256
    assert "..." in nested_text

    bitfield = TypeInfo(
        "struct",
        "struct Bits",
        4,
        members=(MemberInfo("flag", int_type, 0, bit_size=1),),
    )
    assert format_value(bitfield, b"\x00" * 4) == "{flag=<bitfield>}"
    truncated_member = TypeInfo(
        "struct",
        "struct Truncated",
        4,
        members=(MemberInfo("value", int_type, 2),),
    )
    assert format_value(truncated_member, b"\x00" * 4) == "{value=<truncated>}"


def test_format_value_reports_bad_types_and_short_data() -> None:
    int_type = TypeInfo("base", "int", 4, signed=True, encoding=5)
    with pytest.raises(DwarfError, match="no DWARF type"):
        format_value(None, b"\x00")
    with pytest.raises(DwarfError, match="truncated"):
        format_value(int_type, b"\x00")
    with pytest.raises(DwarfError, match="no known byte size"):
        format_value(TypeInfo("base", "int", None), b"\x00")
    with pytest.raises(DwarfError, match="unknown element size"):
        format_value(
            TypeInfo("array", "int[]", 4, element=TypeInfo("base", "int", None)),
            b"\x00" * 4,
        )
    with pytest.raises(DwarfError, match="no element data"):
        format_value(
            TypeInfo("array", "int[0]", 0, element=int_type, dimensions=(0,)),
            b"",
        )
    with pytest.raises(DwarfError, match="unsupported type"):
        format_value(TypeInfo("unknown", "mystery"), b"\x00")
    with pytest.raises(DwarfError, match="no byte size"):
        format_value(TypeInfo("opaque", "opaque"), b"\x00")
    with pytest.raises(DwarfError, match="floating-point width"):
        format_value(
            TypeInfo("base", "long double", 16, encoding=4),
            b"\x00" * 16,
        )
    with pytest.raises(DwarfError, match="complex floating-point width"):
        format_value(
            TypeInfo("base", "float _Complex", 12, encoding=3),
            b"\x00" * 12,
        )


def test_dwarf_rejects_missing_stripped_and_invalid_files(  # type: ignore[no-untyped-def]
    tmp_path: Path, dwarf_fixture_factory
) -> None:
    missing = tmp_path / "missing.elf"
    with pytest.raises(DwarfError, match="cannot load DWARF"):
        DwarfInfo.from_elf(missing)

    invalid = tmp_path / "not-an-elf"
    invalid.write_text("not an ELF file")
    with pytest.raises(DwarfError, match="cannot parse ELF"):
        DwarfInfo.from_elf(invalid)

    stripped = dwarf_fixture_factory("stripped", strip=True)
    with pytest.raises(DwarfError, match="no DWARF debug information"):
        DwarfInfo.from_elf(stripped)

    truncated = tmp_path / "truncated.elf"
    truncated.write_bytes(b"\x7fELF" + b"\x00" * 16)
    with pytest.raises(DwarfError):
        DwarfInfo.from_elf(truncated)
