"""Property tests for the pure DWARF expression evaluator."""

from __future__ import annotations

import asyncio

import pytest
from baremetal_onyx.dwarf import (
    MAX_EXPRESSION_STACK,
    DwarfError,
    ExprOp,
    evaluate_expression,
)
from hypothesis import given
from hypothesis import strategies as st

pytestmark = [pytest.mark.property, pytest.mark.fuzz]

VALUE_BOUND = 1 << 20
BINARY_OPS = [
    "DW_OP_plus",
    "DW_OP_minus",
    "DW_OP_and",
    "DW_OP_or",
    "DW_OP_xor",
    "DW_OP_eq",
    "DW_OP_ne",
    "DW_OP_lt",
    "DW_OP_le",
    "DW_OP_gt",
    "DW_OP_ge",
]
EXPRESSION_OP_NAMES = [
    "DW_OP_nop",
    "DW_OP_addr",
    "DW_OP_lit3",
    "DW_OP_constu",
    "DW_OP_consts",
    "DW_OP_plus_uconst",
    "DW_OP_reg5",
    "DW_OP_regx",
    "DW_OP_breg5",
    "DW_OP_bregx",
    "DW_OP_call_frame_cfa",
    "DW_OP_fbreg",
    "DW_OP_stack_value",
    "DW_OP_deref",
    "DW_OP_deref_size",
    "DW_OP_dup",
    "DW_OP_drop",
    "DW_OP_over",
    "DW_OP_swap",
    "DW_OP_rot",
    "DW_OP_pick",
    "DW_OP_plus",
    "DW_OP_minus",
    "DW_OP_mul",
    "DW_OP_div",
    "DW_OP_mod",
    "DW_OP_and",
    "DW_OP_or",
    "DW_OP_xor",
    "DW_OP_shl",
    "DW_OP_shr",
    "DW_OP_shra",
    "DW_OP_eq",
    "DW_OP_ne",
    "DW_OP_lt",
    "DW_OP_le",
    "DW_OP_gt",
    "DW_OP_ge",
    "DW_OP_neg",
    "DW_OP_not",
    "DW_OP_abs",
    "DW_OP_unknown",
]


def ops(*items: tuple[str, tuple[int, ...] | int]) -> tuple[ExprOp, ...]:
    result: list[ExprOp] = []
    for name, args in items:
        if isinstance(args, int):
            args = (args,)
        result.append(ExprOp(name, tuple(args)))
    return tuple(result)


def evaluate_sync(  # type: ignore[no-untyped-def]
    expression: tuple[ExprOp, ...],
    *,
    registers: dict[str, int] | None = None,
    cfa: int | None = None,
    frame_base: int | None = None,
    read_memory: object | None = None,
    pointer_size: int = 8,
):
    return asyncio.run(
        evaluate_expression(
            expression,
            registers=registers or {},
            cfa=cfa,
            frame_base=frame_base,
            read_memory=read_memory,
            pointer_size=pointer_size,
        )
    )


@given(
    st.integers(-VALUE_BOUND, VALUE_BOUND),
    st.integers(-VALUE_BOUND, VALUE_BOUND),
    st.sampled_from(BINARY_OPS),
)
def test_binary_operations_match_python_semantics(left: int, right: int, name: str) -> None:
    expression = ops(
        ("DW_OP_consts", left),
        ("DW_OP_consts", right),
        (name, ()),
        ("DW_OP_stack_value", ()),
    )

    result = evaluate_sync(expression)

    expected = {
        "DW_OP_plus": left + right,
        "DW_OP_minus": left - right,
        "DW_OP_and": left & right,
        "DW_OP_or": left | right,
        "DW_OP_xor": left ^ right,
        "DW_OP_eq": int(left == right),
        "DW_OP_ne": int(left != right),
        "DW_OP_lt": int(left < right),
        "DW_OP_le": int(left <= right),
        "DW_OP_gt": int(left > right),
        "DW_OP_ge": int(left >= right),
    }[name]
    assert result.kind == "value"
    assert result.value == expected


@given(
    st.integers(-VALUE_BOUND, VALUE_BOUND),
    st.integers(-VALUE_BOUND, VALUE_BOUND).filter(lambda value: value != 0),
)
def test_div_mod_identities_with_truncating_quotient(left: int, right: int) -> None:
    quotient = evaluate_sync(
        ops(
            ("DW_OP_consts", left),
            ("DW_OP_consts", right),
            ("DW_OP_div", ()),
            ("DW_OP_stack_value", ()),
        )
    ).value
    remainder = evaluate_sync(
        ops(
            ("DW_OP_consts", left),
            ("DW_OP_consts", right),
            ("DW_OP_mod", ()),
            ("DW_OP_stack_value", ()),
        )
    ).value

    assert left == right * quotient + remainder
    assert abs(remainder) < abs(right)
    assert abs(quotient) == abs(left) // abs(right)
    assert remainder == 0 or (remainder < 0) == (left < 0)


@given(st.integers(-VALUE_BOUND, VALUE_BOUND), st.sampled_from(["DW_OP_div", "DW_OP_mod"]))
def test_div_mod_by_zero_is_rejected(left: int, name: str) -> None:
    expression = ops(
        ("DW_OP_consts", left),
        ("DW_OP_consts", 0),
        (name, ()),
        ("DW_OP_stack_value", ()),
    )
    with pytest.raises(DwarfError, match="division by zero"):
        evaluate_sync(expression)


@given(
    st.integers(-VALUE_BOUND, VALUE_BOUND),
    st.integers(min_value=0, max_value=63),
    st.sampled_from(["DW_OP_shl", "DW_OP_shr", "DW_OP_shra"]),
)
def test_shifts_match_64_bit_model(value: int, shift: int, name: str) -> None:
    expression = ops(
        ("DW_OP_consts", value),
        ("DW_OP_consts", shift),
        (name, ()),
        ("DW_OP_stack_value", ()),
    )

    result = evaluate_sync(expression)

    mask = (1 << 64) - 1
    if name == "DW_OP_shl":
        expected = ((value & mask) << shift) & mask
    elif name == "DW_OP_shr":
        expected = (value & mask) >> shift
    else:
        signed = value & mask
        if signed >= 1 << 63:
            signed -= 1 << 64
        expected = signed >> shift
    assert result.kind == "value"
    assert result.value == expected


@given(
    st.integers(-VALUE_BOUND, VALUE_BOUND),
    st.one_of(st.integers(min_value=-16, max_value=-1), st.integers(min_value=64, max_value=128)),
)
def test_out_of_range_shift_counts_are_rejected(value: int, shift: int) -> None:
    expression = ops(
        ("DW_OP_consts", value),
        ("DW_OP_consts", shift),
        ("DW_OP_shl", ()),
        ("DW_OP_stack_value", ()),
    )
    with pytest.raises(DwarfError, match="shift count"):
        evaluate_sync(expression)


@st.composite
def stack_programs(draw: st.DrawFn) -> tuple[tuple[ExprOp, ...], int]:
    program: list[ExprOp] = []
    model: list[int] = []
    steps = draw(st.integers(min_value=0, max_value=10))
    for _ in range(steps):
        available = ["const", "lit"]
        if model:
            available += ["dup", "drop", "neg", "not", "abs", "plus_uconst", "pick"]
        if len(model) >= 2:
            available += [
                "over",
                "swap",
                "DW_OP_plus",
                "DW_OP_minus",
                "DW_OP_and",
                "DW_OP_or",
                "DW_OP_xor",
            ]
        if len(model) >= 3:
            available += ["rot"]
        choice = draw(st.sampled_from(available))
        if choice == "const":
            value = draw(st.integers(min_value=-500, max_value=500))
            program.append(ExprOp("DW_OP_consts", (value,)))
            model.append(value)
        elif choice == "lit":
            value = draw(st.integers(min_value=0, max_value=31))
            program.append(ExprOp(f"DW_OP_lit{value}"))
            model.append(value)
        elif choice == "plus_uconst":
            value = draw(st.integers(min_value=0, max_value=500))
            program.append(ExprOp("DW_OP_plus_uconst", (value,)))
            model[-1] += value
        elif choice == "dup":
            program.append(ExprOp("DW_OP_dup"))
            model.append(model[-1])
        elif choice == "drop":
            program.append(ExprOp("DW_OP_drop"))
            model.pop()
        elif choice == "over":
            program.append(ExprOp("DW_OP_over"))
            model.append(model[-2])
        elif choice == "swap":
            program.append(ExprOp("DW_OP_swap"))
            model[-2], model[-1] = model[-1], model[-2]
        elif choice == "rot":
            program.append(ExprOp("DW_OP_rot"))
            a, b, c = model[-3], model[-2], model[-1]
            model[-3:] = [c, a, b]
        elif choice == "pick":
            index = draw(st.integers(min_value=0, max_value=len(model) - 1))
            program.append(ExprOp("DW_OP_pick", (index,)))
            model.append(model[-1 - index])
        elif choice == "neg":
            program.append(ExprOp("DW_OP_neg"))
            model[-1] = -model[-1]
        elif choice == "not":
            program.append(ExprOp("DW_OP_not"))
            model[-1] = ~model[-1]
        elif choice == "abs":
            program.append(ExprOp("DW_OP_abs"))
            model[-1] = abs(model[-1])
        else:
            program.append(ExprOp(choice))
            right = model.pop()
            left = model.pop()
            if choice == "DW_OP_plus":
                model.append(left + right)
            elif choice == "DW_OP_minus":
                model.append(left - right)
            elif choice == "DW_OP_and":
                model.append(left & right)
            elif choice == "DW_OP_or":
                model.append(left | right)
            else:
                model.append(left ^ right)
    if not model:
        program.append(ExprOp("DW_OP_lit0"))
        model.append(0)
    program.append(ExprOp("DW_OP_stack_value"))
    return tuple(program), model[-1]


@given(stack_programs())
def test_stack_programs_match_reference_model(
    program_and_value: tuple[tuple[ExprOp, ...], int],
) -> None:
    program, expected = program_and_value

    result = evaluate_sync(program)

    assert result.kind == "value"
    assert result.value == expected


@given(
    st.sampled_from([(0, "rax"), (5, "rdi"), (7, "rsp"), (16, "rip")]),
    st.integers(min_value=0, max_value=1 << 48),
    st.integers(min_value=-4096, max_value=4096),
)
def test_breg_forms_match_register_plus_offset(
    register: tuple[int, str], value: int, offset: int
) -> None:
    regnum, name = register
    registers = {name: value}

    for expression in (
        ops((f"DW_OP_breg{regnum}", offset)),
        ops(("DW_OP_bregx", (regnum, offset))),
    ):
        result = evaluate_sync(expression, registers=registers)
        assert result.kind == "address"
        assert result.value == value + offset
        assert result.address == value + offset


@given(
    st.sampled_from([(0, "rax"), (5, "rdi"), (7, "rsp"), (16, "rip")]),
    st.integers(min_value=0, max_value=(1 << 64) - 1),
)
def test_reg_forms_return_exact_register_value(register: tuple[int, str], value: int) -> None:
    regnum, name = register
    registers = {name: value}

    for expression in (
        ops((f"DW_OP_reg{regnum}", ())),
        ops(("DW_OP_regx", (regnum,))),
    ):
        result = evaluate_sync(expression, registers=registers)
        assert result.kind == "register"
        assert result.value == value
        assert result.address is None


@given(
    st.integers(min_value=0, max_value=1 << 48),
    st.integers(min_value=-4096, max_value=4096),
    st.one_of(st.none(), st.integers(min_value=0, max_value=1 << 48)),
)
def test_fbreg_uses_frame_base_when_present_and_cfa_otherwise(
    cfa: int, offset: int, frame_base: int | None
) -> None:
    expression = ops(("DW_OP_fbreg", offset))

    result = evaluate_sync(expression, cfa=cfa, frame_base=frame_base)

    expected = (frame_base if frame_base is not None else cfa) + offset
    assert result.kind == "address"
    assert result.value == expected
    assert result.address == expected


@given(
    st.integers(min_value=0, max_value=1 << 48),
    st.integers(min_value=1, max_value=8),
    st.binary(min_size=8, max_size=8),
)
def test_deref_size_reads_exact_little_endian_bytes(address: int, size: int, data: bytes) -> None:
    calls: list[tuple[int, int]] = []

    async def reader(read_address: int, length: int) -> bytes:
        calls.append((read_address, length))
        return data[:length]

    expression = ops(
        ("DW_OP_addr", address),
        ("DW_OP_deref_size", size),
        ("DW_OP_stack_value", ()),
    )

    result = evaluate_sync(expression, read_memory=reader)

    assert result.kind == "value"
    assert result.value == int.from_bytes(data[:size], "little")
    assert calls == [(address, size)]


@given(st.integers(min_value=0, max_value=1 << 48), st.binary(min_size=8, max_size=8))
def test_deref_uses_pointer_width(address: int, data: bytes) -> None:
    async def reader(_address: int, length: int) -> bytes:
        return data[:length]

    result = evaluate_sync(
        ops(("DW_OP_addr", address), ("DW_OP_deref", ()), ("DW_OP_stack_value", ())),
        read_memory=reader,
    )

    assert result.kind == "value"
    assert result.value == int.from_bytes(data[:8], "little")


@given(
    st.lists(
        st.tuples(
            st.sampled_from(EXPRESSION_OP_NAMES),
            st.lists(
                st.integers(min_value=-1000, max_value=1000),
                min_size=0,
                max_size=3,
            ).map(tuple),
        ),
        max_size=8,
    ),
    st.sampled_from([1, 2, 4, 8]),
)
def test_arbitrary_expressions_fail_closed(
    items: list[tuple[str, tuple[int, ...]]], pointer_size: int
) -> None:
    expression = tuple(ExprOp(name, args) for name, args in items)

    async def reader(_address: int, length: int) -> bytes:
        return bytes([0x22]) * length

    try:
        result = evaluate_sync(
            expression,
            registers={"rdi": 0x100, "rsp": 0x8000},
            cfa=0x7000,
            frame_base=0x6000,
            read_memory=reader,
            pointer_size=pointer_size,
        )
    except DwarfError:
        return

    assert result.kind in ("address", "value", "register")


@given(st.integers(min_value=0, max_value=MAX_EXPRESSION_STACK + 44))
def test_stack_depth_boundary(count: int) -> None:
    expression = tuple(ExprOp("DW_OP_lit1") for _ in range(count)) + (ExprOp("DW_OP_stack_value"),)

    if count > MAX_EXPRESSION_STACK:
        with pytest.raises(DwarfError, match="too deep"):
            evaluate_sync(expression)
    elif count == 0:
        with pytest.raises(DwarfError, match="empty stack"):
            evaluate_sync(expression)
    else:
        result = evaluate_sync(expression)
        assert result.kind == "value" and result.value == 1
