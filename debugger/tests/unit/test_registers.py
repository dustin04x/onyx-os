from __future__ import annotations

import pytest

from baremetal_onyx.registers import (
    RegisterError,
    RegisterLayout,
    RegisterSet,
    RegisterSpec,
    decode_registers,
    encode_register_value,
    encode_registers,
    fetch_register_layout,
    parse_target_xml,
    replace_register_bytes,
)


BASE_XML = b'''<target xmlns:xi="http://www.w3.org/2001/XInclude">
  <architecture>i386:x86-64</architecture>
  <xi:include href="core.xml"/>
  <feature name="org.gnu.gdb.i386.core">
    <reg name="rip" bitsize="64" regnum="16" type="code_ptr"/>
    <reg name="eflags" bitsize="32" regnum="17" type="i386_eflags"/>
  </feature>
</target>'''
CORE_XML = b'''<feature name="org.gnu.gdb.i386.core">
  <reg name="rax" bitsize="64" regnum="0" type="int"/>
  <reg name="rbx" bitsize="64" regnum="1" type="int"/>
</feature>'''


def test_parse_target_xml_recurses_include_and_preserves_target_register_order() -> None:
    layout = parse_target_xml(BASE_XML, include_loader=lambda path: CORE_XML if path == "core.xml" else None)

    assert isinstance(layout, RegisterLayout)
    assert [spec.name for spec in layout.registers] == ["rax", "rbx", "rip", "eflags"]
    assert [spec.offset for spec in layout.registers] == [0, 8, 16, 24]
    assert layout.byte_size == 28


def test_parse_target_xml_rejects_missing_includes_bad_xml_and_invalid_registers() -> None:
    with pytest.raises(RegisterError, match="include"):
        parse_target_xml(BASE_XML)
    with pytest.raises(RegisterError, match="XML"):
        parse_target_xml(b"<target>")
    with pytest.raises(RegisterError, match="bitsize"):
        parse_target_xml(b'<target><feature><reg name="rax" bitsize="0"/></feature></target>')
    with pytest.raises(RegisterError, match="duplicate"):
        parse_target_xml(b'<target><feature><reg name="rax" bitsize="64"/><reg name="rax" bitsize="64"/></feature></target>')


def test_decode_g_packet_uses_target_endianness_and_named_registers() -> None:
    layout = RegisterLayout((RegisterSpec("rax", 64, 0), RegisterSpec("rip", 64, 8)))
    registers = decode_registers(layout, bytes.fromhex("887766554433221100ffeeddccbbaa99"))

    assert isinstance(registers, RegisterSet)
    assert registers["rax"] == 0x1122334455667788
    assert registers.rip == 0x99AABBCCDDEEFF00
    assert registers.as_dict() == {"rax": 0x1122334455667788, "rip": 0x99AABBCCDDEEFF00}


@pytest.mark.parametrize("blob", [b"", b"00", "zz" * 16, b"00" * 17])
def test_decode_g_packet_rejects_wrong_length_and_non_hex(blob: bytes) -> None:
    layout = RegisterLayout((RegisterSpec("rax", 64, 0), RegisterSpec("rip", 64, 8)))
    with pytest.raises(RegisterError):
        decode_registers(layout, blob)


def test_layout_rejects_bad_specs_and_include_cycles() -> None:
    with pytest.raises(RegisterError):
        RegisterSpec("", 64, 0)
    cycle = b'<target xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include href="loop.xml"/></target>'
    with pytest.raises(RegisterError, match="cycle"):
        parse_target_xml(cycle, include_loader=lambda _: cycle)


def test_parse_target_xml_enforces_total_size_limit() -> None:
    with pytest.raises(RegisterError, match="byte limit"):
        parse_target_xml(BASE_XML, include_loader=lambda _: CORE_XML, max_bytes=8)


def test_parse_target_xml_rejects_entity_declarations_and_custom_entities() -> None:
    doctype = (
        b'<!DOCTYPE target [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<target><feature><reg name="rax" bitsize="64"/></feature></target>'
    )
    with pytest.raises(RegisterError, match="ENTITY"):
        parse_target_xml(doctype)
    custom = b'<target><feature name="&xxe;"><reg name="rax" bitsize="64"/></feature></target>'
    with pytest.raises(RegisterError, match="ENTITY"):
        parse_target_xml(custom)


def test_parse_target_xml_allows_standard_predefined_entities() -> None:
    xml = (
        b'<target><feature name="A &amp; B &lt;x&gt; &quot;q&quot; &apos;a&apos;">'
        b'<reg name="rax" bitsize="64"/></feature></target>'
    )
    layout = parse_target_xml(xml)
    assert layout.names == ("rax",)


def test_parse_target_xml_rejects_excessive_element_nesting() -> None:
    depth = 2048
    xml = (
        "<target>"
        + "<unknown>" * depth
        + '<reg name="rax" bitsize="64"/>'
        + "</unknown>" * depth
        + "</target>"
    )
    with pytest.raises(RegisterError, match="element depth"):
        parse_target_xml(xml)


def test_parse_target_xml_rejects_missing_href_duplicate_include_and_bad_limits() -> None:
    no_href = b'<target xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include/></target>'
    with pytest.raises(RegisterError, match="no href"):
        parse_target_xml(no_href)
    with pytest.raises(RegisterError, match="include depth"):
        parse_target_xml(BASE_XML, include_loader=lambda _: CORE_XML, max_depth=0)
    with pytest.raises(ValueError, match="limits"):
        parse_target_xml(BASE_XML, max_bytes=0)
    with pytest.raises(ValueError, match="limits"):
        parse_target_xml(BASE_XML, max_depth=-1)


@pytest.mark.asyncio
async def test_fetch_layout_loads_target_and_nested_include_in_bounded_chunks() -> None:
    class XmlRemote:
        def __init__(self) -> None:
            self.commands: list[bytes] = []
            self.resources = {"target.xml": BASE_XML, "core.xml": CORE_XML}

        async def request(self, command: bytes) -> bytes:
            self.commands.append(command)
            prefix, path, span = command.rsplit(b":", 2)[0], command.rsplit(b":", 2)[1], command.rsplit(b":", 2)[2]
            offset_text, length_text = span.split(b",", 1)
            offset, length = int(offset_text, 16), int(length_text, 16)
            data = self.resources[path.decode()][offset : offset + length]
            final = offset + len(data) >= len(self.resources[path.decode()])
            return (b"l" if final else b"m") + data

    remote = XmlRemote()
    layout = await fetch_register_layout(remote, packet_size=96)

    assert layout.names == ("rax", "rbx", "rip", "eflags")
    assert any(b":core.xml:" in command for command in remote.commands)
    assert all(len(command) <= 96 for command in remote.commands)


def test_parse_target_xml_accepts_unbound_xi_prefix_like_qemu() -> None:
    xml = (
        b'<target version="1.0">'
        b'<xi:include href="core.xml"/>'
        b'<feature name="f"><reg name="rip" bitsize="64"/></feature>'
        b'</target>'
    )
    layout = parse_target_xml(
        xml, include_loader=lambda path: CORE_XML if path == "core.xml" else None
    )
    assert layout.names == ("rax", "rbx", "rip")


def test_register_layout_validation_and_mapping_helpers() -> None:
    rax = RegisterSpec("rax", 64, 0)
    assert list(RegisterSet({"rax": 1, "rip": 2})) == ["rax", "rip"]
    values = RegisterSet({"rax": 1})
    assert len(values) == 1
    assert values.rax == 1
    with pytest.raises(AttributeError):
        _ = values.missing
    with pytest.raises(RegisterError, match="no rip"):
        _ = values.rip
    with pytest.raises(RegisterError, match="negative"):
        RegisterSpec("rax", 64, -1)
    with pytest.raises(RegisterError, match="duplicate"):
        RegisterLayout((rax, RegisterSpec("rax", 64, 8)))
    with pytest.raises(RegisterError, match="contiguous"):
        RegisterLayout((rax, RegisterSpec("rip", 64, 16)))
    with pytest.raises(RegisterError, match="empty"):
        RegisterLayout(())


def test_parse_target_xml_rejects_bad_inputs_and_missing_include() -> None:
    with pytest.raises(RegisterError, match="not found"):
        parse_target_xml(BASE_XML, include_loader=lambda _: None)
    with pytest.raises(RegisterError, match="bitsize"):
        parse_target_xml(
            b'<target><feature><reg name="rax"/></feature></target>'
        )
    with pytest.raises(RegisterError, match="no registers"):
        parse_target_xml(b"<target><feature/></target>")
    with pytest.raises(RegisterError, match="invalid target XML input"):
        parse_target_xml(123)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_fetch_layout_rejects_bad_limits_and_invalid_qxfer_responses() -> None:
    class EmptyRemote:
        def __init__(self, replies: list[bytes]) -> None:
            self.replies = replies
            self.commands: list[bytes] = []

        async def request(self, command: bytes) -> bytes:
            self.commands.append(command)
            if isinstance(self.replies[0], Exception):
                raise self.replies.pop(0)
            return self.replies.pop(0)

    with pytest.raises(RegisterError, match="PacketSize is too small"):
        await fetch_register_layout(EmptyRemote([]), packet_size=16)
    with pytest.raises(ValueError, match="max_bytes"):
        await fetch_register_layout(EmptyRemote([]), max_bytes=0)
    with pytest.raises(ValueError, match="max_depth"):
        await fetch_register_layout(EmptyRemote([]), max_depth=-1)

    with pytest.raises(RegisterError, match="invalid qXfer XML response"):
        await fetch_register_layout(EmptyRemote([b"x"]))
    with pytest.raises(RegisterError, match="empty non-final"):
        await fetch_register_layout(EmptyRemote([b"m"]))
    with pytest.raises(RegisterError, match="cannot fetch"):
        await fetch_register_layout(EmptyRemote([RuntimeError("boom")]))
    with pytest.raises(RegisterError, match="byte limit"):
        await fetch_register_layout(EmptyRemote([b"m" + b"a" * 100]), max_bytes=8)


@pytest.mark.asyncio
async def test_fetch_layout_rejects_include_cycle_and_missing_nested_href() -> None:
    class Remote:
        def __init__(self, resources: dict[str, bytes]) -> None:
            self.resources = resources

        async def request(self, command: bytes) -> bytes:
            _, _, _, path, span = command.decode().split(":", 4)
            offset, length = (int(part, 16) for part in span.split(",", 1))
            data = self.resources[path][offset : offset + length]
            final = offset + len(data) >= len(self.resources[path])
            return (b"l" if final else b"m") + data

    root = b'<target xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include href="a.xml"/></target>'
    cyclic = Remote({"target.xml": root, "a.xml": root})
    with pytest.raises(RegisterError, match="cycle"):
        await fetch_register_layout(cyclic)

    nested_no_href = b'<target xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include href="a.xml"/></target>'
    missing_nested = Remote(
        {
            "target.xml": nested_no_href,
            "a.xml": b'<feature xmlns:xi="http://www.w3.org/2001/XInclude"><xi:include/></feature>',
        }
    )
    with pytest.raises(RegisterError, match="no href"):
        await fetch_register_layout(missing_nested)

    bad_inner = Remote(
        {
            "target.xml": nested_no_href,
            "a.xml": b"<feature>",
        }
    )
    with pytest.raises(RegisterError, match="invalid target XML in a.xml"):
        await fetch_register_layout(bad_inner)

    bad_root = Remote({"target.xml": b"<target>"})
    with pytest.raises(RegisterError, match="invalid target XML in target.xml"):
        await fetch_register_layout(bad_root)


def test_encode_register_value_and_blob_helpers_use_target_byte_order() -> None:
    layout = RegisterLayout(
        (
            RegisterSpec("rax", 64, 0),
            RegisterSpec("rip", 64, 8),
            RegisterSpec("eflags", 32, 16),
        )
    )
    assert encode_register_value(layout.spec("rax"), 0x1122334455667788) == (
        b"\x88\x77\x66\x55\x44\x33\x22\x11"
    )
    assert encode_register_value(layout.spec("eflags"), 0x46) == b"\x46\x00\x00\x00"

    base = RegisterSet({"rax": 1, "rip": 2, "eflags": 3})
    blob = encode_registers(layout, {"rip": 0x99}, base=base)
    assert blob == (
        (1).to_bytes(8, "little")
        + (0x99).to_bytes(8, "little")
        + (3).to_bytes(4, "little")
    )
    assert encode_registers(
        layout, {"rax": 1, "rip": 0x99, "eflags": 3}
    ) == blob

    replaced = replace_register_bytes(layout, blob, "rip", 0xAABB)
    assert replaced[8:16] == (0xAABB).to_bytes(8, "little")
    assert replaced[:8] == blob[:8]
    assert replaced[16:] == blob[16:]


def test_register_encoding_rejects_bad_values_and_missing_registers() -> None:
    layout = RegisterLayout((RegisterSpec("rax", 64, 0), RegisterSpec("rip", 64, 8)))
    with pytest.raises(RegisterError, match="does not fit"):
        encode_register_value(layout.spec("rax"), 1 << 64)
    with pytest.raises(RegisterError, match="does not fit"):
        encode_register_value(layout.spec("rax"), -1)
    with pytest.raises(RegisterError, match="integer"):
        encode_register_value(layout.spec("rax"), True)
    with pytest.raises(RegisterError, match="no register"):
        layout.spec("missing")
    with pytest.raises(RegisterError, match="no register"):
        layout.index_of("missing")
    assert layout.index_of("rip") == 1
    with pytest.raises(RegisterError, match="missing value"):
        encode_registers(layout, {"rax": 1})
    with pytest.raises(RegisterError, match="no register"):
        encode_registers(layout, {"nope": 1})
    with pytest.raises(RegisterError, match="string"):
        encode_registers(layout, {123: 1})  # type: ignore[dict-item]
    with pytest.raises(RegisterError, match="mapping"):
        encode_registers(layout, [(("rax", 1))])  # type: ignore[arg-type]
    with pytest.raises(RegisterError, match="length mismatch"):
        replace_register_bytes(layout, b"00", "rax", 1)


def test_parse_target_xml_allows_numeric_character_references() -> None:
    layout = parse_target_xml(
        b'<target><feature><reg name="rax" bitsize="64">line&#10;two</reg></feature></target>'
    )
    assert layout.names == ("rax",)


def test_parse_target_xml_allows_comment_containing_ampersand() -> None:
    layout = parse_target_xml(
        b'<target><!-- registers & more -->'
        b'<feature><reg name="rax" bitsize="64"/></feature></target>'
    )
    assert layout.names == ("rax",)


def test_parse_target_xml_allows_cdata_containing_ampersand_and_lt() -> None:
    layout = parse_target_xml(
        b'<target><feature>'
        b'<reg name="rax" bitsize="64"><![CDATA[a & b < c]]></reg>'
        b'</feature></target>'
    )
    assert layout.names == ("rax",)


def test_parse_target_xml_allows_gt_in_quoted_attribute() -> None:
    layout = parse_target_xml(
        b'<target><feature><reg name="a>b" bitsize="64"/></feature></target>'
    )
    assert layout.names == ("a>b",)


def test_parse_target_xml_normalizes_unbound_xi_prefix_with_quoted_gt() -> None:
    xml = (
        b'<target version="x>y">'
        b'<xi:include href="core.xml"/>'
        b'<feature name="f"><reg name="rip" bitsize="64"/></feature>'
        b'</target>'
    )
    layout = parse_target_xml(
        xml, include_loader=lambda path: CORE_XML if path == "core.xml" else None
    )
    assert layout.names == ("rax", "rbx", "rip")


def test_parse_target_xml_error_names_source_for_invalid_include() -> None:
    with pytest.raises(RegisterError, match="invalid target XML in a.xml"):
        parse_target_xml(
            b'<target xmlns:xi="http://www.w3.org/2001/XInclude">'
            b'<xi:include href="a.xml"/></target>',
            include_loader=lambda path: b"<feature>" if path == "a.xml" else None,
        )
