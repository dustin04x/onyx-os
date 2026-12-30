"""Property tests for target.xml include and DTD/entity handling."""

from __future__ import annotations

import pytest
from baremetal_onyx.registers import RegisterError, parse_target_xml
from hypothesis import given
from hypothesis import strategies as st

pytestmark = [pytest.mark.property, pytest.mark.fuzz]

REGISTER_NAME = st.from_regex(r"[a-zA-Z][a-zA-Z0-9_.]{0,15}", fullmatch=True)
BITSIZE = st.sampled_from([8, 16, 32, 64, 128])
REGISTER_LIST = st.lists(
    st.tuples(REGISTER_NAME, BITSIZE),
    min_size=1,
    max_size=10,
    unique_by=lambda item: item[0],
)
ENTITY_NAME = st.from_regex(r"[a-zA-Z][a-zA-Z0-9]{0,10}", fullmatch=True)


def _regs_xml(registers: list[tuple[str, int]], *, prefix: str = "") -> str:
    return "".join(
        f'<reg name="{prefix}{name}" bitsize="{bitsize}"/>'
        for name, bitsize in registers
    )


def _expected_layout(
    registers: list[tuple[str, int]], *, prefix: str = ""
) -> tuple[tuple[str, ...], tuple[int, ...], int]:
    names = tuple(f"{prefix}{name}" for name, _ in registers)
    bitsizes = tuple(bitsize for _, bitsize in registers)
    return names, bitsizes, sum(bitsize // 8 for bitsize in bitsizes)


@given(REGISTER_LIST)
def test_parse_target_xml_preserves_register_order_bitsizes_and_offsets(
    registers: list[tuple[str, int]],
) -> None:
    xml = (
        '<target version="1.0"><architecture>i386:x86-64</architecture>'
        f"<feature name=\"core\">{_regs_xml(registers)}</feature></target>"
    ).encode("ascii")

    layout = parse_target_xml(xml)
    names, bitsizes, total_bytes = _expected_layout(registers)

    assert layout.names == names
    assert tuple(spec.bitsize for spec in layout.registers) == bitsizes
    offset = 0
    for spec in layout.registers:
        assert spec.offset == offset
        offset += spec.bitsize // 8
    assert layout.byte_size == total_bytes
    with pytest.raises(RegisterError, match="no register"):
        layout.spec("__missing__")


@given(REGISTER_LIST, REGISTER_LIST, REGISTER_LIST)
def test_parse_target_xml_recursively_inlines_unbound_xi_includes(
    nested_registers: list[tuple[str, int]],
    included_registers: list[tuple[str, int]],
    root_registers: list[tuple[str, int]],
) -> None:
    nested_xml = (
        f"<feature>{_regs_xml(nested_registers, prefix='n_')}</feature>"
    ).encode("ascii")
    included_xml = (
        '<feature xmlns:xi="http://www.w3.org/2001/XInclude">'
        '<xi:include href="nested.xml"/>'
        f"{_regs_xml(included_registers, prefix='i_')}</feature>"
    ).encode("ascii")
    root_xml = (
        '<target version="1.0">'
        '<xi:include href="included.xml"/>'
        f"<feature>{_regs_xml(root_registers, prefix='r_')}</feature>"
        "</target>"
    ).encode("ascii")

    resources = {"included.xml": included_xml, "nested.xml": nested_xml}
    layout = parse_target_xml(root_xml, include_loader=resources.get)

    expected_names = (
        _expected_layout(nested_registers, prefix="n_")[0]
        + _expected_layout(included_registers, prefix="i_")[0]
        + _expected_layout(root_registers, prefix="r_")[0]
    )
    assert layout.names == expected_names


@given(REGISTER_LIST)
def test_parse_target_xml_rejects_duplicate_register_names_across_includes(
    registers: list[tuple[str, int]],
) -> None:
    included_xml = f"<feature>{_regs_xml(registers)}</feature>".encode("ascii")
    root_xml = (
        '<target xmlns:xi="http://www.w3.org/2001/XInclude">'
        '<xi:include href="included.xml"/>'
        f'<feature><reg name="{registers[0][0]}" bitsize="64"/></feature>'
        "</target>"
    ).encode("ascii")

    with pytest.raises(RegisterError, match="duplicate"):
        parse_target_xml(root_xml, include_loader=lambda path: (
            included_xml if path == "included.xml" else None
        ))


@given(ENTITY_NAME)
def test_parse_target_xml_rejects_entity_declarations(entity_name: str) -> None:
    literal = (
        f'<!DOCTYPE target [<!ENTITY {entity_name} "value">]>'
        f'<target><feature name="&{entity_name};">'
        '<reg name="rax" bitsize="64"/></feature></target>'
    ).encode("ascii")
    external = (
        f'<!DOCTYPE target [<!ENTITY {entity_name} SYSTEM "file:///etc/passwd">]>'
        '<target><feature><reg name="rax" bitsize="64"/></feature></target>'
    ).encode("ascii")

    for document in (literal, external):
        with pytest.raises(RegisterError, match="ENTITY"):
            parse_target_xml(document)


@given(ENTITY_NAME)
def test_parse_target_xml_rejects_undeclared_custom_entity_references(
    entity_name: str,
) -> None:
    if entity_name in {"amp", "lt", "gt", "quot", "apos"}:
        return
    xml = (
        f'<target><feature name="&{entity_name};">'
        '<reg name="rax" bitsize="64"/></feature></target>'
    ).encode("ascii")

    with pytest.raises(RegisterError, match="ENTITY"):
        parse_target_xml(xml)


@given(
    st.sampled_from(["amp", "lt", "gt", "quot", "apos"]),
    st.one_of(
        st.integers(min_value=0x20, max_value=0xD7FF),
        st.integers(min_value=0xE000, max_value=0xFFFD),
        st.integers(min_value=0x10000, max_value=0x10FFFF),
    ),
)
def test_parse_target_xml_allows_predefined_and_numeric_references(
    entity: str, codepoint: int
) -> None:
    xml = (
        f'<target><feature name="&{entity};&#x{codepoint:X};">'
        '<reg name="rax" bitsize="64"/></feature></target>'
    ).encode("ascii")

    layout = parse_target_xml(xml)
    assert layout.names == ("rax",)


@given(st.integers(min_value=0, max_value=16), st.integers(min_value=1, max_value=8))
def test_parse_target_xml_enforces_element_depth_boundary(
    depth: int, limit: int
) -> None:
    xml = (
        "<target>"
        + "<wrap>" * depth
        + '<reg name="rax" bitsize="64"/>'
        + "</wrap>" * depth
        + "</target>"
    ).encode("ascii")

    if depth + 1 > limit:
        with pytest.raises(RegisterError, match="element depth"):
            parse_target_xml(xml, max_element_depth=limit)
    else:
        layout = parse_target_xml(xml, max_element_depth=limit)
        assert layout.names == ("rax",)


@given(
    st.integers(min_value=-1000, max_value=1000).filter(
        lambda value: value <= 0 or value % 8 != 0
    )
)
def test_parse_target_xml_rejects_invalid_bitsizes(bitsize: int) -> None:
    xml = (
        f'<target><feature><reg name="rax" bitsize="{bitsize}"/>'
        "</feature></target>"
    ).encode("ascii")

    with pytest.raises(RegisterError):
        parse_target_xml(xml)


@given(st.binary(max_size=256))
def test_parse_target_xml_fails_closed_on_arbitrary_bytes(raw: bytes) -> None:
    try:
        layout = parse_target_xml(raw)
    except RegisterError:
        return

    assert layout.names
    assert layout.byte_size > 0


@given(REGISTER_LIST, st.integers(min_value=1, max_value=1024))
def test_parse_target_xml_enforces_total_byte_limit(
    registers: list[tuple[str, int]], limit: int
) -> None:
    xml = f"<target><feature>{_regs_xml(registers)}</feature></target>"
    document = xml.encode("ascii")
    if len(document) > limit:
        with pytest.raises(RegisterError, match="byte limit"):
            parse_target_xml(document, max_bytes=limit)
    else:
        assert parse_target_xml(document, max_bytes=limit).names == _expected_layout(
            registers
        )[0]
