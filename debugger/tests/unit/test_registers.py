from __future__ import annotations

import pytest

from ironcore_debugger.registers import (
    RegisterError,
    RegisterLayout,
    RegisterSet,
    RegisterSpec,
    decode_registers,
    fetch_register_layout,
    parse_target_xml,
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
