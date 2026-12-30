"""Pure DWARF parsing and variable evaluation for the ONYX debugger.

The module reads ELF DWARF sections with pyelftools, resolves variables in
lexical scope for a PC, and evaluates their location expressions against a
caller-supplied register map and memory-read callback. It never invents target
bytes: missing data, unsupported expressions, and malformed debug info become
clear errors instead of fabricated values.
"""

from __future__ import annotations

import math
import re
import struct
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from elftools.common.exceptions import ELFError
from elftools.dwarf.dwarf_expr import DWARFExprParser
from elftools.dwarf.locationlists import (
    BaseAddressEntry,
    LocationEntry,
    LocationParser,
)
from elftools.elf.elffile import ELFFile


class DwarfError(RuntimeError):
    """Malformed DWARF data or an unsupported variable expression."""


MemoryReader = Callable[[int, int], Awaitable[bytes]]

# Never issue an unbounded target memory read from malformed debug info.
MAX_VARIABLE_BYTES = 1 << 16

# Keep UI snapshots bounded when debug info describes huge arrays.
MAX_ARRAY_ELEMENTS = 256

# Bound malformed or hostile location expressions.
MAX_EXPRESSION_OPS = 4096
MAX_EXPRESSION_STACK = 256

_DWARF_CONST_OPS = frozenset(
    {
        "DW_OP_const",
        "DW_OP_constu",
        "DW_OP_consts",
        "DW_OP_const1u",
        "DW_OP_const1s",
        "DW_OP_const2u",
        "DW_OP_const2s",
        "DW_OP_const4u",
        "DW_OP_const4s",
        "DW_OP_const8u",
        "DW_OP_const8s",
    }
)

# x86-64 System V / DWARF register numbering used by GCC and QEMU.
_DWARF_REGISTER_NAMES: dict[int, str] = {
    0: "rax",
    1: "rdx",
    2: "rcx",
    3: "rbx",
    4: "rsi",
    5: "rdi",
    6: "rbp",
    7: "rsp",
    8: "r8",
    9: "r9",
    10: "r10",
    11: "r11",
    12: "r12",
    13: "r13",
    14: "r14",
    15: "r15",
    16: "rip",
    49: "rflags",
}
for _xmm in range(16):
    _DWARF_REGISTER_NAMES[17 + _xmm] = f"xmm{_xmm}"


@dataclass(frozen=True)
class ExprOp:
    """One decoded DWARF expression operation."""

    name: str
    args: tuple[int, ...] = ()


@dataclass(frozen=True)
class LocationRange:
    """Absolute PC range where a location expression is active."""

    begin: int
    end: int
    ops: tuple[ExprOp, ...]


@dataclass(frozen=True)
class VariableLocation:
    """A location expression, optionally restricted to PC ranges."""

    ops: tuple[ExprOp, ...]
    ranges: tuple[tuple[int, int], ...] | None = None


@dataclass(frozen=True)
class MemberInfo:
    name: str
    type: TypeInfo
    offset: int = 0
    bit_size: int | None = None


@dataclass(frozen=True)
class TypeInfo:
    """Resolved DWARF type description used for display and formatting."""

    kind: str
    name: str
    byte_size: int | None = None
    signed: bool | None = None
    encoding: int | None = None
    pointee: TypeInfo | None = None
    element: TypeInfo | None = None
    dimensions: tuple[int | None, ...] = ()
    members: tuple[MemberInfo, ...] = ()


@dataclass(frozen=True)
class VariableSpec:
    """A parsed variable DIE ready for expression evaluation."""

    name: str
    type: TypeInfo
    scope: str
    locations: tuple[VariableLocation, ...] = ()
    frame_base_ops: tuple[ExprOp, ...] | None = None
    range_filters: tuple[tuple[tuple[int, int], ...], ...] = ()
    location_error: str | None = None


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    ranges: tuple[tuple[int, int], ...]
    frame_base_ops: tuple[ExprOp, ...] | None
    variables: tuple[VariableSpec, ...]


@dataclass(frozen=True)
class EvaluatedVariable:
    """A variable value read from the live target, or a clear error."""

    name: str
    type_name: str
    scope: str
    value: str | None = None
    address: int | None = None
    byte_size: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class EvalResult:
    """Result of evaluating one DWARF location expression."""

    kind: str  # "address", "value", or "register"
    value: int
    address: int | None = None


@dataclass(frozen=True)
class CfaRow:
    start_pc: int
    cfa_reg: int | None
    cfa_offset: int | None
    unsupported: bool = False


@dataclass(frozen=True)
class CfiFunction:
    start: int
    end: int
    rows: tuple[CfaRow, ...]


@dataclass(frozen=True)
class _TargetFunction:
    ranges: tuple[tuple[int, int], ...]
    variables: tuple[VariableSpec, ...]
    frame_base_ops: tuple[ExprOp, ...] | None


def _attr_name(die: object, attr_name: str = "DW_AT_name") -> str | None:
    attrs = getattr(die, "attributes", {})
    attr = attrs.get(attr_name)
    if attr is None:
        return None
    value = attr.value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    return None


def _attr_int(die: object, attr_name: str) -> int | None:
    attr = getattr(die, "attributes", {}).get(attr_name)
    if attr is None:
        return None
    value = attr.value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return None


def _die_ranges(
    die: object,
    cu_low: int,
    cu: object | None = None,
    range_lists: object | None = None,
) -> tuple[tuple[int, int], ...]:
    attrs = getattr(die, "attributes", {})
    ranges_attr = attrs.get("DW_AT_ranges")
    if ranges_attr is not None and range_lists is not None:
        try:
            entries = range_lists.get_range_list_at_offset(  # type: ignore[attr-defined]
                int(ranges_attr.value), cu
            )
        except Exception:
            entries = ()
        base = cu_low
        parsed: list[tuple[int, int]] = []
        for entry in entries:
            if isinstance(entry, BaseAddressEntry):
                base = int(entry.base_address)
                continue
            begin = getattr(entry, "begin_offset", None)
            end = getattr(entry, "end_offset", None)
            if begin is None or end is None:
                continue
            begin_int = int(begin)
            end_int = int(end)
            if not getattr(entry, "is_absolute", False):
                begin_int += base
                end_int += base
            if end_int > begin_int:
                parsed.append((begin_int, end_int))
        return tuple(parsed)
    low_attr = attrs.get("DW_AT_low_pc")
    high_attr = attrs.get("DW_AT_high_pc")
    if low_attr is None or high_attr is None:
        return ()
    low = _attr_int(die, "DW_AT_low_pc")
    if low is None:
        return ()
    if high_attr.form == "DW_FORM_addr":
        end = _attr_int(die, "DW_AT_high_pc")
        if end is None:
            return ()
    else:
        offset = _attr_int(die, "DW_AT_high_pc")
        if offset is None:
            return ()
        end = low + offset
    if end <= low:
        return ()
    return ((low, end),)


def _ranges_cover(ranges: Sequence[tuple[int, int]], pc: int) -> bool:
    return any(begin <= pc < end for begin, end in ranges)


def _parse_expr_ops(
    expr: Sequence[int], expr_parser: DWARFExprParser
) -> tuple[ExprOp, ...]:
    try:
        parsed = expr_parser.parse_expr(list(expr))
    except Exception as exc:
        raise DwarfError(f"cannot decode DWARF expression: {exc}") from exc
    ops: list[ExprOp] = []
    for item in parsed:
        args: list[int] = []
        for arg in getattr(item, "args", ()):
            if isinstance(arg, bool):
                args.append(int(arg))
            elif isinstance(arg, int):
                args.append(arg)
            else:
                # Non-integer args only belong to unsupported operations;
                # keep a sentinel so evaluation reports the operation name.
                args.append(0)
        ops.append(ExprOp(str(item.op_name), tuple(args)))
    return tuple(ops)


def _parse_location_attr(
    attr: object,
    cu: object,
    die: object,
    location_parser: LocationParser,
    expr_parser: DWARFExprParser,
    cu_low: int,
) -> tuple[tuple[VariableLocation, ...], str | None]:
    if attr is None:
        return (), "variable has no DW_AT_location attribute"
    try:
        parsed = location_parser.parse_from_attribute(
            attr, cu["version"], die  # type: ignore[index, arg-type]
        )
    except Exception as exc:
        return (), f"unsupported DWARF location attribute: {exc}"
    try:
        if hasattr(parsed, "loc_expr"):
            ops = _parse_expr_ops(parsed.loc_expr, expr_parser)
            return (VariableLocation(ops, None),), None
        if isinstance(parsed, list | tuple):
            base = cu_low
            locations: list[VariableLocation] = []
            for entry in parsed:
                if isinstance(entry, BaseAddressEntry):
                    base = int(entry.base_address)
                    continue
                if not isinstance(entry, LocationEntry):
                    raise DwarfError(
                        f"unsupported DWARF location-list entry: {type(entry).__name__}"
                    )
                if entry.is_absolute:
                    begin = int(entry.begin_offset)
                    end = int(entry.end_offset)
                else:
                    begin = base + int(entry.begin_offset)
                    end = base + int(entry.end_offset)
                if end <= begin:
                    continue
                ops = _parse_expr_ops(entry.loc_expr, expr_parser)
                locations.append(VariableLocation(ops, ((begin, end),)))
            return tuple(locations), None
        raise DwarfError(
            f"unsupported DWARF location representation: {type(parsed).__name__}"
        )
    except DwarfError as exc:
        return (), str(exc)
    except Exception as exc:
        return (), f"cannot parse DWARF location: {exc}"


class _TypeResolver:
    """Resolve pyelftools DIEs into immutable :class:`TypeInfo` trees."""

    def __init__(self, cu: object) -> None:
        self.cu = cu
        self._memo: dict[tuple[int, int], TypeInfo] = {}
        self._active: set[tuple[int, int]] = set()

    def resolve_die(self, die: object | None, depth: int = 0) -> TypeInfo:
        if die is None:
            return TypeInfo("unknown", "void")
        if depth > 32:
            return TypeInfo("opaque", _attr_name(die) or "<recursive>")
        key = (int(self.cu.cu_offset), int(die.offset))  # type: ignore[attr-defined]
        cached = self._memo.get(key)
        if cached is not None:
            return cached
        if key in self._active:
            name = _attr_name(die) or die.tag.removeprefix("DW_TAG_")  # type: ignore[attr-defined]
            if die.tag in ("DW_TAG_structure_type", "DW_TAG_class_type"):  # type: ignore[attr-defined]
                name = f"struct {name}"
            elif die.tag == "DW_TAG_union_type":  # type: ignore[attr-defined]
                name = f"union {name}"
            return TypeInfo(
                "opaque",
                name,
                _attr_int(die, "DW_AT_byte_size"),
            )
        self._active.add(key)
        try:
            info = self._resolve_uncached(die, depth)
        finally:
            self._active.discard(key)
        self._memo[key] = info
        return info

    def _type_ref(self, die: object, depth: int) -> TypeInfo | None:
        attr = getattr(die, "attributes", {}).get("DW_AT_type")
        if attr is None:
            return None
        try:
            target = die.get_DIE_from_attribute("DW_AT_type")  # type: ignore[attr-defined]
        except Exception as exc:
            raise DwarfError(f"cannot resolve DW_AT_type: {exc}") from exc
        return self.resolve_die(target, depth + 1)

    def _resolve_uncached(self, die: object, depth: int) -> TypeInfo:
        tag = die.tag  # type: ignore[attr-defined]
        name = _attr_name(die)
        if tag == "DW_TAG_base_type":
            encoding = _attr_int(die, "DW_AT_encoding")
            signed: bool | None = None
            if encoding in (5, 6, 13):
                signed = True
            elif encoding in (7, 8):
                signed = False
            return TypeInfo(
                "base",
                name or "<base>",
                _attr_int(die, "DW_AT_byte_size"),
                signed=signed,
                encoding=encoding,
            )
        if tag in ("DW_TAG_typedef", "DW_TAG_const_type", "DW_TAG_volatile_type",
                   "DW_TAG_restrict_type", "DW_TAG_atomic_type"):
            underlying = self._type_ref(die, depth)
            if underlying is None:
                qualifier = {
                    "DW_TAG_const_type": "const ",
                    "DW_TAG_volatile_type": "volatile ",
                    "DW_TAG_restrict_type": "restrict ",
                    "DW_TAG_atomic_type": "_Atomic ",
                }.get(tag, "")
                return TypeInfo("unknown", qualifier + (name or "void"))
            if tag == "DW_TAG_typedef" and name:
                return replace(underlying, name=name)
            qualifier = {
                "DW_TAG_const_type": "const ",
                "DW_TAG_volatile_type": "volatile ",
                "DW_TAG_restrict_type": "restrict ",
                "DW_TAG_atomic_type": "_Atomic ",
            }.get(tag, "")
            if qualifier and not underlying.name.startswith(qualifier):
                return replace(underlying, name=qualifier + underlying.name)
            return underlying
        if tag == "DW_TAG_pointer_type":
            pointee = self._type_ref(die, depth)
            size = _attr_int(die, "DW_AT_byte_size") or 8
            if pointee is None or pointee.name == "void":
                display = "void *"
            else:
                display = f"{pointee.name} *"
            return TypeInfo("pointer", display, size, pointee=pointee)
        if tag == "DW_TAG_array_type":
            element = self._type_ref(die, depth) or TypeInfo("unknown", "void")
            dims: list[int | None] = []
            for child in die.iter_children():  # type: ignore[attr-defined]
                if child.tag != "DW_TAG_subrange_type":
                    continue
                count = _attr_int(child, "DW_AT_count")
                if count is not None:
                    dims.append(count)
                    continue
                upper = _attr_int(child, "DW_AT_upper_bound")
                if upper is not None:
                    dims.append(upper + 1)
                else:
                    dims.append(None)
            if not dims:
                dims.append(None)
            suffix = "".join(
                f"[{dim if dim is not None else ''}]" for dim in dims
            )
            array_size: int | None
            if element.byte_size is None or any(dim is None for dim in dims):
                array_size = None
            else:
                array_size = element.byte_size
                for dim in dims:
                    array_size *= int(dim)  # type: ignore[arg-type]
            return TypeInfo(
                "array",
                f"{element.name}{suffix}",
                array_size,
                element=element,
                dimensions=tuple(dims),
            )
        if tag in ("DW_TAG_structure_type", "DW_TAG_class_type", "DW_TAG_union_type"):
            kind = "union" if tag == "DW_TAG_union_type" else "struct"
            prefix = "union" if kind == "union" else "struct"
            display = name or "<anonymous>"
            if not display.startswith(f"{prefix} "):
                display = f"{prefix} {display}"
            members: list[MemberInfo] = []
            for child in die.iter_children():  # type: ignore[attr-defined]
                if child.tag != "DW_TAG_member":
                    continue
                member_name = _attr_name(child) or "<anonymous>"
                member_type = self._type_ref(child, depth) or TypeInfo("unknown", "void")
                location_attr = child.attributes.get("DW_AT_data_member_location")
                offset = 0
                if location_attr is not None:
                    value = location_attr.value
                    if isinstance(value, int):
                        offset = value
                    elif isinstance(value, list | tuple):
                        # Common expression: DW_OP_plus_uconst <offset>.
                        if len(value) >= 2 and value[0] in (0x23, 0x24):
                            offset = int(value[1])
                members.append(
                    MemberInfo(
                        member_name,
                        member_type,
                        offset,
                        _attr_int(child, "DW_AT_bit_size"),
                    )
                )
            return TypeInfo(
                kind,
                display,
                _attr_int(die, "DW_AT_byte_size"),
                members=tuple(members),
            )
        if tag == "DW_TAG_enumeration_type":
            return TypeInfo(
                "enum",
                f"enum {name}" if name else "enum <anonymous>",
                _attr_int(die, "DW_AT_byte_size"),
                signed=False,
            )
        if tag == "DW_TAG_subroutine_type":
            return TypeInfo("unknown", "function")
        underlying = self._type_ref(die, depth)
        if underlying is not None:
            return underlying
        return TypeInfo("unknown", tag.removeprefix("DW_TAG_"))


def _register_value(registers: Mapping[str, int], regnum: int) -> int:
    name = _DWARF_REGISTER_NAMES.get(regnum)
    if name is None:
        raise DwarfError(f"unsupported DWARF register number {regnum}")
    if name in registers:
        return int(registers[name])
    for key, value in registers.items():
        if isinstance(key, str) and key.casefold() == name.casefold():
            return int(value)
    raise DwarfError(f"register {name} is unavailable for DWARF expression")


def _pop_stack(stack: list[int], count: int, op_name: str) -> list[int]:
    if len(stack) < count:
        raise DwarfError(
            f"DWARF expression stack underflow in {op_name} "
            f"(needed {count}, have {len(stack)})"
        )
    values = [stack.pop() for _ in range(count)]
    values.reverse()
    return values


def _truncating_div(a: int, b: int) -> int:
    if b == 0:
        raise DwarfError("division by zero in DWARF expression")
    quotient = abs(a) // abs(b)
    return -quotient if (a < 0) != (b < 0) else quotient


def _bounded(value: int, bits: int, op_name: str) -> int:
    """Reject expression values that cannot fit the target address width."""
    if value < -(1 << (bits - 1)) or value > (1 << bits) - 1:
        raise DwarfError(f"arithmetic overflow in {op_name}")
    return value


async def evaluate_expression(
    ops: Sequence[ExprOp],
    *,
    registers: Mapping[str, int],
    cfa: int | None = None,
    frame_base: int | None = None,
    read_memory: MemoryReader | None = None,
    pointer_size: int = 8,
) -> EvalResult:
    """Evaluate a DWARF expression to an address, immediate, or register value."""
    if pointer_size < 1 or pointer_size > 8:
        raise DwarfError(f"unsupported target pointer size: {pointer_size}")
    bits = pointer_size * 8
    address_mask = (1 << bits) - 1
    if len(ops) > MAX_EXPRESSION_OPS:
        raise DwarfError(
            f"DWARF expression has too many operations ({len(ops)} > {MAX_EXPRESSION_OPS})"
        )
    stack: list[int] = []
    stack_value = False
    total = len(ops)
    for index, op in enumerate(ops):
        name = op.name
        args = op.args
        if len(stack) > MAX_EXPRESSION_STACK:
            raise DwarfError(
                f"DWARF expression stack too deep (limit {MAX_EXPRESSION_STACK})"
            )
        if name == "DW_OP_nop":
            continue
        if name == "DW_OP_addr":
            if not args:
                raise DwarfError("DW_OP_addr is missing its address operand")
            stack.append(
                _bounded(int(args[0]), bits, name)
                & address_mask
            )
            continue
        if name == "DW_OP_lit" or name.startswith("DW_OP_lit"):
            match = re.fullmatch(r"DW_OP_lit(\d+)", name)
            if match:
                stack.append(int(match.group(1)))
                continue
        if name in _DWARF_CONST_OPS:
            if not args:
                raise DwarfError(f"{name} is missing its constant operand")
            stack.append(_bounded(int(args[0]), bits, name))
            continue
        if name == "DW_OP_plus_uconst":
            if not args:
                raise DwarfError("DW_OP_plus_uconst is missing its operand")
            (value,) = _pop_stack(stack, 1, name)
            stack.append(
                _bounded(value + int(args[0]), bits, name)
            )
            continue
        reg_match = re.fullmatch(r"DW_OP_reg(\d+)", name)
        if reg_match or name == "DW_OP_regx":
            if reg_match:
                regnum = int(reg_match.group(1))
            else:
                if not args:
                    raise DwarfError("DW_OP_regx is missing its register operand")
                regnum = int(args[0])
            if index != total - 1:
                raise DwarfError(
                    "DWARF register location has trailing expression operations"
                )
            return EvalResult(
                "register", _register_value(registers, regnum), address=None
            )
        breg_match = re.fullmatch(r"DW_OP_breg(\d+)", name)
        if breg_match or name == "DW_OP_bregx":
            if breg_match:
                regnum = int(breg_match.group(1))
                if not args:
                    raise DwarfError(f"{name} is missing its offset operand")
                offset = int(args[0])
            else:
                if len(args) < 2:
                    raise DwarfError("DW_OP_bregx is missing operands")
                regnum, offset = int(args[0]), int(args[1])
            stack.append(
                _bounded(_register_value(registers, regnum) + offset, bits, name)
            )
            continue
        if name == "DW_OP_call_frame_cfa":
            if cfa is None:
                raise DwarfError(
                    "DW_OP_call_frame_cfa requires CFI frame information for this PC"
                )
            stack.append(_bounded(int(cfa), bits, name) & address_mask)
            continue
        if name == "DW_OP_fbreg":
            if not args:
                raise DwarfError("DW_OP_fbreg is missing its offset operand")
            if frame_base is None:
                if cfa is None:
                    raise DwarfError(
                        "DW_OP_fbreg requires a frame base or CFA for this PC"
                    )
                base = int(cfa)
            else:
                base = int(frame_base)
            stack.append(_bounded(base + int(args[0]), bits, name))
            continue
        if name == "DW_OP_stack_value":
            if not stack:
                raise DwarfError("DW_OP_stack_value has an empty stack")
            stack_value = True
            continue
        if name in ("DW_OP_deref", "DW_OP_deref_size"):
            size = pointer_size
            if name == "DW_OP_deref_size":
                if not args:
                    raise DwarfError("DW_OP_deref_size is missing its size operand")
                size = int(args[0])
            if size <= 0 or size > 8:
                raise DwarfError(
                    f"DWARF dereference size must be between 1 and 8: {size}"
                )
            if read_memory is None:
                raise DwarfError("DWARF dereference requires a memory reader")
            (address,) = _pop_stack(stack, 1, name)
            if address < 0 or address + size > 1 << 64:
                raise DwarfError(
                    f"DWARF dereference address out of range: 0x{address:x}"
                )
            try:
                data = await read_memory(address, size)
            except Exception as exc:
                raise DwarfError(
                    f"cannot read target memory at 0x{address:x}: {exc}"
                ) from exc
            if len(data) != size:
                raise DwarfError(
                    f"short read at 0x{address:x}: expected {size} bytes, got {len(data)}"
                )
            stack.append(int.from_bytes(data, "little"))
            continue
        if name in (
            "DW_OP_dup",
            "DW_OP_drop",
            "DW_OP_over",
            "DW_OP_swap",
            "DW_OP_rot",
            "DW_OP_pick",
        ):
            if name == "DW_OP_dup":
                (value,) = _pop_stack(stack, 1, name)
                stack.extend((value, value))
            elif name == "DW_OP_drop":
                _pop_stack(stack, 1, name)
            elif name == "DW_OP_over":
                if len(stack) < 2:
                    raise DwarfError("DWARF expression stack underflow in DW_OP_over")
                stack.append(stack[-2])
            elif name == "DW_OP_swap":
                a, b = _pop_stack(stack, 2, name)
                stack.extend((b, a))
            elif name == "DW_OP_rot":
                # [a, b, c] (top c) -> [c, a, b] (top b)
                a, b, c = _pop_stack(stack, 3, name)
                stack.extend((c, a, b))
            else:
                if not args:
                    raise DwarfError("DW_OP_pick is missing its operand")
                if args[0] < 0 or len(stack) <= args[0]:
                    raise DwarfError("DWARF expression stack underflow in DW_OP_pick")
                stack.append(stack[-1 - int(args[0])])
            continue
        if name in (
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
        ):
            a, b = _pop_stack(stack, 2, name)
            if name == "DW_OP_plus":
                result = a + b
            elif name == "DW_OP_minus":
                result = a - b
            elif name == "DW_OP_mul":
                result = a * b
            elif name == "DW_OP_div":
                result = _truncating_div(a, b)
            elif name == "DW_OP_mod":
                result = a - _truncating_div(a, b) * b
            elif name == "DW_OP_and":
                result = a & b
            elif name == "DW_OP_or":
                result = a | b
            elif name == "DW_OP_xor":
                result = a ^ b
            elif name in ("DW_OP_shl", "DW_OP_shr", "DW_OP_shra"):
                if b < 0 or b >= bits:
                    raise DwarfError(
                        f"shift count {b} out of range in {name} (width {bits})"
                    )
                if name == "DW_OP_shl":
                    result = ((a & address_mask) << b) & address_mask
                elif name == "DW_OP_shr":
                    result = (a & address_mask) >> b
                else:
                    signed_a = a & address_mask
                    if signed_a >= (1 << (bits - 1)):
                        signed_a -= 1 << bits
                    result = signed_a >> b
            elif name == "DW_OP_eq":
                result = int(a == b)
            elif name == "DW_OP_ne":
                result = int(a != b)
            elif name == "DW_OP_lt":
                result = int(a < b)
            elif name == "DW_OP_le":
                result = int(a <= b)
            elif name == "DW_OP_gt":
                result = int(a > b)
            else:
                result = int(a >= b)
            stack.append(_bounded(result, bits, name))
            continue
        if name in ("DW_OP_neg", "DW_OP_not", "DW_OP_abs"):
            (value,) = _pop_stack(stack, 1, name)
            if name == "DW_OP_neg":
                result = -value
            elif name == "DW_OP_not":
                result = ~value
            else:
                result = abs(value)
            stack.append(_bounded(result, bits, name))
            continue
        raise DwarfError(f"unsupported DWARF expression operation: {name}")

    if len(stack) > MAX_EXPRESSION_STACK:
        raise DwarfError(
            f"DWARF expression stack too deep (limit {MAX_EXPRESSION_STACK})"
        )
    if stack_value:
        if not stack:
            raise DwarfError("DW_OP_stack_value has an empty stack")
        return EvalResult("value", int(stack[-1]), address=None)
    if not stack:
        raise DwarfError("DWARF expression produced no location")
    if len(stack) != 1:
        raise DwarfError("DWARF expression left extra values on the stack")
    return EvalResult("address", int(stack[-1]), address=int(stack[-1]))


def _require_bytes(data: bytes, size: int | None, what: str) -> bytes:
    if size is None or size <= 0:
        raise DwarfError(f"{what} has no known byte size")
    if len(data) < size:
        raise DwarfError(
            f"truncated target data for {what}: need {size} bytes, got {len(data)}"
        )
    return data[:size]


def _format_float(raw: bytes) -> str:
    if len(raw) == 4:
        value = struct.unpack("<f", raw)[0]
    elif len(raw) == 8:
        value = struct.unpack("<d", raw)[0]
    else:
        raise DwarfError(
            f"unsupported floating-point width: {len(raw)} bytes "
            "(only IEEE-754 32/64-bit values are supported)"
        )
    return repr(value)


def _format_complex_float(raw: bytes) -> str:
    if len(raw) == 8:
        real, imag = struct.unpack("<ff", raw)
    elif len(raw) == 16:
        real, imag = struct.unpack("<dd", raw)
    else:
        raise DwarfError(
            f"unsupported complex floating-point width: {len(raw)} bytes "
            "(only pairs of IEEE-754 32/64-bit values are supported)"
        )
    sign = "-" if math.copysign(1.0, imag) < 0 else "+"
    return f"{real!r}{sign}{abs(imag)!r}i"


def _format_scalar_encoding(
    encoding: int | None, raw: bytes
) -> str | None:
    if encoding == 2:
        return "true" if int.from_bytes(raw, "little") else "false"
    if encoding == 4:
        return _format_float(raw)
    if encoding == 3:
        return _format_complex_float(raw)
    return None


def _format_immediate(type_info: TypeInfo, value: int) -> str:
    kind = type_info.kind
    if kind == "pointer":
        bits = (type_info.byte_size or 8) * 8
        return f"0x{value & ((1 << bits) - 1):x}"
    if kind in ("base", "enum"):
        size = type_info.byte_size
        if size is None or size <= 0:
            if type_info.encoding in (3, 4):
                raise DwarfError(f"{type_info.name} has no known byte size")
            return str(value)
        bits = size * 8
        masked = value & ((1 << bits) - 1)
        if type_info.encoding in (2, 3, 4):
            raw = masked.to_bytes(size, "little")
            formatted = _format_scalar_encoding(type_info.encoding, raw)
            if formatted is not None:
                return formatted
        if type_info.signed:
            if masked >= (1 << (bits - 1)):
                masked -= 1 << bits
        return str(masked)
    if kind in ("array", "struct", "union"):
        raise DwarfError(
            f"{type_info.name} cannot be formatted from an immediate value"
        )
    raise DwarfError(f"cannot format value of unsupported type {type_info.name!r}")


def format_value(
    type_info: TypeInfo | None,
    data: bytes,
    *,
    depth: int = 0,
    budget: list[int] | None = None,
) -> str:
    """Format target bytes according to a resolved DWARF type."""
    if type_info is None:
        raise DwarfError("variable has no DWARF type information")
    if depth > 16:
        return "<...>"
    if budget is None:
        budget = [MAX_ARRAY_ELEMENTS]
    kind = type_info.kind
    if kind == "pointer":
        pointer_size = type_info.byte_size or 8
        raw = _require_bytes(data, pointer_size, type_info.name)
        return f"0x{int.from_bytes(raw, 'little'):x}"
    if kind in ("base", "enum"):
        scalar_size = type_info.byte_size
        raw = _require_bytes(data, scalar_size, type_info.name)
        formatted = _format_scalar_encoding(type_info.encoding, raw)
        if formatted is not None:
            return formatted
        signed = bool(type_info.signed)
        value = int.from_bytes(raw, "little", signed=signed)
        return str(value)
    if kind == "array":
        element = type_info.element
        if element is None or element.byte_size is None or element.byte_size <= 0:
            raise DwarfError(f"array {type_info.name} has an unknown element size")
        element_size = element.byte_size
        if type_info.byte_size is None:
            raw = data
        elif type_info.byte_size <= 0:
            raise DwarfError(f"array {type_info.name} has no element data")
        else:
            raw = _require_bytes(data, type_info.byte_size, type_info.name)
        dimensions = type_info.dimensions or (None,)
        total = len(raw) // element_size
        if total <= 0:
            raise DwarfError(f"array {type_info.name} has no element data")
        truncated = total > MAX_ARRAY_ELEMENTS
        if truncated:
            shown = min(MAX_ARRAY_ELEMENTS, budget[0])
            budget[0] -= shown
            if shown <= 0:
                return f"[... ({total} elements)]"
            parts = [
                format_value(
                    element,
                    raw[index * element_size : (index + 1) * element_size],
                    depth=depth + 1,
                    budget=budget,
                )
                for index in range(shown)
            ]
            suffix = f", ... ({total} elements)]"
            if shown < MAX_ARRAY_ELEMENTS:
                suffix = f", ... ({total} elements, truncated)]"
            return "[" + ", ".join(parts) + suffix

        def render(offset: int, dim_index: int, count: int) -> tuple[str, int]:
            dim = dimensions[dim_index] if dim_index < len(dimensions) else None
            if dim is not None:
                count = min(count, dim)
            if dim_index == len(dimensions) - 1 or dim is None:
                items: list[str] = []
                for index in range(count):
                    if budget[0] <= 0:
                        items.append("...")
                        break
                    budget[0] -= 1
                    start = offset + index * element_size
                    items.append(
                        format_value(
                            element,
                            raw[start : start + element_size],
                            depth=depth + 1,
                            budget=budget,
                        )
                    )
                return "[" + ", ".join(items) + "]", offset + count * element_size
            sub_count = 1
            for next_dim in dimensions[dim_index + 1 :]:
                if next_dim is None:
                    sub_count = 0
                    break
                sub_count *= int(next_dim)
            if sub_count <= 0:
                sub_count = count
            groups: list[str] = []
            cursor = offset
            for _ in range(count):
                if budget[0] <= 0:
                    groups.append("...")
                    break
                text, cursor = render(cursor, dim_index + 1, sub_count)
                groups.append(text)
            return "[" + ", ".join(groups) + "]", cursor

        text, _ = render(0, 0, total)
        return text
    if kind in ("struct", "union"):
        struct_size = type_info.byte_size
        raw = (
            _require_bytes(data, struct_size, type_info.name)
            if struct_size is not None
            else data
        )
        if not type_info.members:
            return "{}"
        selected = type_info.members[:1] if kind == "union" else type_info.members
        member_parts: list[str] = []
        for member in selected:
            if member.bit_size is not None:
                member_parts.append(f"{member.name}=<bitfield>")
                continue
            member_size = member.type.byte_size
            if member.offset < 0 or member_size is None:
                member_parts.append(f"{member.name}=<unavailable>")
                continue
            end = member.offset + member_size
            if end > len(raw):
                member_parts.append(f"{member.name}=<truncated>")
                continue
            try:
                text = format_value(
                    member.type,
                    raw[member.offset:end],
                    depth=depth + 1,
                    budget=budget,
                )
            except DwarfError as exc:
                text = f"<{exc}>"
            member_parts.append(f"{member.name} = {text}")
        return "{" + ", ".join(member_parts) + "}"
    if kind == "opaque":
        opaque_size = type_info.byte_size
        if opaque_size is None:
            raise DwarfError(f"opaque type {type_info.name} has no byte size")
        raw = _require_bytes(data, opaque_size, type_info.name)
        return f"<{type_info.name} 0x{int.from_bytes(raw, 'little'):x}>"
    raise DwarfError(f"cannot format value of unsupported type {type_info.name!r}")


def _parse_cfi(dwarfinfo: object) -> tuple[CfiFunction, ...]:
    entries: list[object] = []
    try:
        if dwarfinfo.has_CFI():  # type: ignore[attr-defined]
            entries = list(dwarfinfo.CFI_entries())  # type: ignore[attr-defined]
    except Exception:
        entries = []
    if not entries:
        try:
            if dwarfinfo.has_EH_CFI():  # type: ignore[attr-defined]
                entries = list(dwarfinfo.EH_CFI_entries())  # type: ignore[attr-defined]
        except Exception:
            entries = []
    functions: list[CfiFunction] = []
    for entry in entries:
        header = getattr(entry, "header", None)
        if header is None or "initial_location" not in header:
            continue
        start = int(header["initial_location"])
        address_range = int(header.get("address_range", 0))
        if address_range <= 0:
            continue
        try:
            decoded = entry.get_decoded()  # type: ignore[attr-defined]
        except Exception:
            continue
        rows: list[CfaRow] = []
        for line in getattr(decoded, "table", ()):
            pc = line.get("pc")
            cfa = line.get("cfa")
            if pc is None or cfa is None:
                continue
            try:
                row_pc = int(pc)
            except (TypeError, ValueError):
                continue
            reg = getattr(cfa, "reg", None)
            offset = getattr(cfa, "offset", None)
            unsupported = getattr(cfa, "expr", None) is not None
            rows.append(
                CfaRow(
                    row_pc,
                    int(reg) if reg is not None else None,
                    int(offset) if offset is not None else None,
                    unsupported,
                )
            )
        if not rows:
            continue
        rows.sort(key=lambda row: row.start_pc)
        functions.append(CfiFunction(start, start + address_range, tuple(rows)))
    functions.sort(key=lambda item: item.start)
    return tuple(functions)


class DwarfInfo:
    """Parsed DWARF variables, types, functions, and CFI for one ELF."""

    def __init__(
        self,
        *,
        address_size: int,
        globals: tuple[VariableSpec, ...],
        functions: tuple[FunctionSpec, ...],
        cfi: tuple[CfiFunction, ...],
        target_functions: tuple[_TargetFunction, ...],
    ) -> None:
        self.address_size = address_size
        self._globals = globals
        self._functions = functions
        self._cfi = cfi
        self._target_functions = target_functions

    @classmethod
    def from_elf(cls, path: str | Path) -> DwarfInfo:
        try:
            with open(path, "rb") as stream:
                try:
                    elf = ELFFile(stream)
                except Exception as exc:
                    raise DwarfError(f"cannot parse ELF file {path}: {exc}") from exc
                if not elf.has_dwarf_info():
                    raise DwarfError(f"ELF has no DWARF debug information: {path}")
                try:
                    dwarfinfo = elf.get_dwarf_info()
                except Exception as exc:
                    raise DwarfError(f"cannot parse DWARF sections in {path}: {exc}") from exc
                if not dwarfinfo.has_debug_info:
                    raise DwarfError(
                        f"ELF has no DWARF debug information (.debug_info missing): {path}"
                    )
                return cls._from_dwarfinfo(dwarfinfo, path)
        except DwarfError:
            raise
        except (OSError, ELFError, ValueError, TypeError, RecursionError) as exc:
            raise DwarfError(f"cannot load DWARF from {path}: {exc}") from exc
        except Exception as exc:
            raise DwarfError(f"malformed DWARF data in {path}: {exc}") from exc

    @classmethod
    def _from_dwarfinfo(cls, dwarfinfo: object, path: object) -> DwarfInfo:
        try:
            expr_parser = DWARFExprParser(dwarfinfo.structs)  # type: ignore[attr-defined]
            location_lists = None
            try:
                if (
                    getattr(dwarfinfo, "debug_loc_sec", None) is not None
                    or getattr(dwarfinfo, "debug_loclists_sec", None) is not None
                ):
                    location_lists = dwarfinfo.location_lists()  # type: ignore[attr-defined]
            except Exception:
                location_lists = None
            location_parser = LocationParser(location_lists)
            range_lists = None
            try:
                if (
                    getattr(dwarfinfo, "debug_ranges_sec", None) is not None
                    or getattr(dwarfinfo, "debug_rnglists_sec", None) is not None
                ):
                    range_lists = dwarfinfo.range_lists()  # type: ignore[attr-defined]
            except Exception:
                range_lists = None
            address_size = int(getattr(dwarfinfo.structs, "address_size", 8))  # type: ignore[attr-defined]
            cfi = _parse_cfi(dwarfinfo)
        except DwarfError:
            raise
        except Exception as exc:
            raise DwarfError(f"cannot initialize DWARF parser for {path}: {exc}") from exc

        globals_list: list[VariableSpec] = []
        functions: list[FunctionSpec] = []
        target_functions: list[_TargetFunction] = []

        try:
            cus = list(dwarfinfo.iter_CUs())  # type: ignore[attr-defined]
        except Exception as exc:
            raise DwarfError(f"cannot iterate DWARF compilation units: {exc}") from exc
        if not cus:
            raise DwarfError(f"ELF has no DWARF compilation units: {path}")

        def parse_cu(cu: Any) -> None:
            try:
                top = cu.get_top_DIE()
                cu_low = _attr_int(top, "DW_AT_low_pc") or 0
                resolver = _TypeResolver(cu)

                def make_variable(
                    die: object,
                    scope: str,
                    frame_base_ops: tuple[ExprOp, ...] | None,
                    range_filters: tuple[tuple[tuple[int, int], ...], ...],
                ) -> VariableSpec | None:
                    name = _attr_name(die)
                    if not name:
                        return None
                    type_attr = getattr(die, "attributes", {}).get("DW_AT_type")
                    if type_attr is None:
                        resolved_type = TypeInfo("unknown", "void")
                    else:
                        try:
                            target_die = die.get_DIE_from_attribute("DW_AT_type")  # type: ignore[attr-defined]
                            resolved_type = resolver.resolve_die(target_die)
                        except Exception:
                            resolved_type = TypeInfo("unknown", "unavailable")
                    location_attr = getattr(die, "attributes", {}).get("DW_AT_location")
                    if location_attr is None:
                        # Declaration-only variables have no inspectable value.
                        return None
                    locations, location_error = _parse_location_attr(
                        location_attr,
                        cu,
                        die,
                        location_parser,
                        expr_parser,
                        cu_low,
                    )
                    return VariableSpec(
                        name=name,
                        type=resolved_type,
                        scope=scope,
                        locations=locations,
                        frame_base_ops=frame_base_ops,
                        range_filters=range_filters,
                        location_error=location_error,
                    )

                def parse_frame_base(die: object) -> tuple[ExprOp, ...] | None:
                    attr = getattr(die, "attributes", {}).get("DW_AT_frame_base")
                    if attr is None:
                        return None
                    locations, _ = _parse_location_attr(
                        attr, cu, die, location_parser, expr_parser, cu_low
                    )
                    if len(locations) == 1 and locations[0].ranges is None:
                        return locations[0].ops
                    return None

                def parse_function(die: object) -> None:
                    ranges = _die_ranges(die, cu_low, cu, range_lists)
                    if not ranges:
                        # Declaration-only or empty-range DIEs carry no
                        # executable PC scope.
                        return
                    frame_base_ops = parse_frame_base(die)
                    variables: list[VariableSpec] = []

                    def walk(parent: object, filters: tuple[tuple[tuple[int, int], ...], ...]) -> None:
                        for child in parent.iter_children():  # type: ignore[attr-defined]
                            tag = child.tag
                            if tag in ("DW_TAG_formal_parameter", "DW_TAG_variable"):
                                spec = make_variable(
                                    child,
                                    "parameter" if tag == "DW_TAG_formal_parameter" else "local",
                                    frame_base_ops,
                                    filters,
                                )
                                if spec is not None:
                                    variables.append(spec)
                            elif tag in ("DW_TAG_lexical_block", "DW_TAG_inlined_subroutine"):
                                child_ranges = _die_ranges(
                                    child, cu_low, cu, range_lists
                                )
                                new_filters = (
                                    filters + (child_ranges,)
                                    if child_ranges
                                    else filters
                                )
                                walk(child, new_filters)

                    walk(die, ())
                    name = _attr_name(die) or "<anonymous>"
                    functions.append(
                        FunctionSpec(name, ranges, frame_base_ops, tuple(variables))
                    )
                    target_functions.append(
                        _TargetFunction(ranges, tuple(variables), frame_base_ops)
                    )

                def walk_top(die: object) -> None:
                    tag = getattr(die, "tag", None)
                    if tag == "DW_TAG_namespace":
                        for child in die.iter_children():  # type: ignore[attr-defined]
                            walk_top(child)
                        return
                    if tag == "DW_TAG_variable":
                        spec = make_variable(die, "global", None, ())
                        if spec is not None:
                            globals_list.append(spec)
                    elif tag == "DW_TAG_subprogram":
                        parse_function(die)

                for child in top.iter_children():
                    walk_top(child)
            except DwarfError:
                raise
            except Exception:
                # Skip one malformed compilation unit but keep whatever valid
                # globals/functions were parsed from the remaining units.
                return

        for cu in cus:
            parse_cu(cu)

        return cls(
            address_size=address_size,
            globals=tuple(globals_list),
            functions=tuple(functions),
            cfi=cfi,
            target_functions=tuple(target_functions),
        )

    # ------------------------------------------------------------------
    # Public inspection API
    # ------------------------------------------------------------------

    def global_variables(self) -> tuple[VariableSpec, ...]:
        return self._globals

    def function_at(self, pc: int) -> FunctionSpec | None:
        for function in self._functions:
            if _ranges_cover(function.ranges, pc):
                return function
        return None

    def find_variable(
        self, name: str, pc: int, *, include_globals: bool = True
    ) -> VariableSpec | None:
        """Find a variable by name in the lexical scope active at ``pc``."""
        for variable in self.variables_at(pc, include_globals=include_globals):
            if variable.name == name:
                return variable
        return None

    def variables_at(
        self, pc: int, *, include_globals: bool = True
    ) -> tuple[VariableSpec, ...]:
        """Return active local/formals for ``pc`` followed by global variables."""
        selected: list[VariableSpec] = []
        for function in self._target_functions:
            if not _ranges_cover(function.ranges, pc):
                continue
            for variable in function.variables:
                if all(_ranges_cover(cond, pc) for cond in variable.range_filters):
                    selected.append(variable)
            break
        if include_globals:
            selected.extend(self._globals)
        return tuple(selected)

    def has_cfi(self) -> bool:
        """Return whether any CFI frame rules are available for this ELF."""
        return bool(self._cfi)

    @property
    def cfi(self) -> tuple[CfiFunction, ...]:
        """Parsed CFI function rules (read-only)."""
        return self._cfi

    def compute_cfa(self, pc: int, registers: Mapping[str, int]) -> int:
        """Compute the canonical frame address for ``pc`` from CFI rules."""
        function = None
        for candidate in self._cfi:
            if candidate.start <= pc < candidate.end:
                function = candidate
                break
        if function is None:
            raise DwarfError(f"no CFI frame information for PC 0x{pc:x}")
        rows = function.rows
        chosen = rows[0]
        for row in rows:
            if row.start_pc <= pc:
                chosen = row
            else:
                break
        if chosen.unsupported:
            raise DwarfError("unsupported CFA expression in CFI")
        if chosen.cfa_reg is None:
            raise DwarfError("CFI row has no CFA register")
        register_name = _DWARF_REGISTER_NAMES.get(chosen.cfa_reg)
        if register_name is None:
            raise DwarfError(
                f"unsupported CFA register number {chosen.cfa_reg}"
            )
        value = None
        if register_name in registers:
            value = registers[register_name]
        else:
            for key, candidate_value in registers.items():
                if isinstance(key, str) and key.casefold() == register_name.casefold():
                    value = candidate_value
                    break
        if value is None:
            raise DwarfError(
                f"register {register_name} needed for CFA is unavailable"
            )
        return int(value) + int(chosen.cfa_offset or 0)

    def _select_location(
        self, variable: VariableSpec, pc: int
    ) -> VariableLocation | None:
        if variable.location_error is not None:
            raise DwarfError(variable.location_error)
        for location in variable.locations:
            if location.ranges is None:
                return location
            if _ranges_cover(location.ranges, pc):
                return location
        return None

    async def evaluate_variable(
        self,
        variable: VariableSpec,
        pc: int,
        registers: Mapping[str, int],
        read_memory: MemoryReader,
    ) -> EvaluatedVariable:
        """Evaluate one variable against real target registers and memory."""
        try:
            location = self._select_location(variable, pc)
            if location is None:
                raise DwarfError("variable location is unavailable at this PC")
            cfa: int | None = None
            try:
                cfa = self.compute_cfa(pc, registers)
            except DwarfError:
                cfa = None
            frame_base: int | None = None
            if variable.frame_base_ops is not None:
                try:
                    fb_result = await evaluate_expression(
                        variable.frame_base_ops,
                        registers=registers,
                        cfa=cfa,
                        frame_base=None,
                        read_memory=read_memory,
                        pointer_size=self.address_size,
                    )
                except DwarfError:
                    fb_result = None
                if fb_result is not None:
                    frame_base = int(fb_result.value)
            result = await evaluate_expression(
                location.ops,
                registers=registers,
                cfa=cfa,
                frame_base=frame_base,
                read_memory=read_memory,
                pointer_size=self.address_size,
            )
            if result.kind == "address":
                address = int(result.address if result.address is not None else result.value)
                size = variable.type.byte_size
                if size is None or size <= 0:
                    raise DwarfError(
                        f"variable type {variable.type.name} has no known byte size"
                    )
                if size > MAX_VARIABLE_BYTES:
                    raise DwarfError(
                        f"variable type {variable.type.name} is too large to read: {size} bytes"
                    )
                if address < 0 or address + size > 1 << 64:
                    raise DwarfError(
                        f"variable address out of range: 0x{address:x}"
                    )
                try:
                    data = await read_memory(address, size)
                except Exception as exc:
                    raise DwarfError(
                        f"cannot read target memory at 0x{address:x}: {exc}"
                    ) from exc
                if len(data) != size:
                    raise DwarfError(
                        f"short read at 0x{address:x}: expected {size} bytes, got {len(data)}"
                    )
                value_text = format_value(variable.type, data)
                return EvaluatedVariable(
                    name=variable.name,
                    type_name=variable.type.name,
                    scope=variable.scope,
                    value=value_text,
                    address=address,
                    byte_size=size,
                )
            value_text = _format_immediate(variable.type, int(result.value))
            return EvaluatedVariable(
                name=variable.name,
                type_name=variable.type.name,
                scope=variable.scope,
                value=value_text,
                address=None,
                byte_size=variable.type.byte_size,
            )
        except DwarfError as exc:
            return EvaluatedVariable(
                name=variable.name,
                type_name=variable.type.name,
                scope=variable.scope,
                error=str(exc),
                byte_size=variable.type.byte_size,
            )
        except Exception as exc:
            return EvaluatedVariable(
                name=variable.name,
                type_name=variable.type.name,
                scope=variable.scope,
                error=f"{type(exc).__name__}: {exc}",
                byte_size=variable.type.byte_size,
            )

    async def inspect_at(
        self,
        pc: int,
        registers: Mapping[str, int],
        read_memory: MemoryReader,
        *,
        include_globals: bool = True,
    ) -> tuple[EvaluatedVariable, ...]:
        """Evaluate all variables in scope at ``pc`` against the live target."""
        results: list[EvaluatedVariable] = []
        for variable in self.variables_at(pc, include_globals=include_globals):
            results.append(
                await self.evaluate_variable(variable, pc, registers, read_memory)
            )
        return tuple(results)
