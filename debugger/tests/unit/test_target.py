from __future__ import annotations

import pytest

from ironcore_debugger.registers import RegisterLayout, RegisterSet, RegisterSpec
from ironcore_debugger.remote import RemoteError
from ironcore_debugger.rsp import StopReply
from ironcore_debugger.target import Target, TargetError, TargetState


TARGET_XML = b'<target><architecture>i386:x86-64</architecture><feature name="core"><reg name="rip" bitsize="64"/><reg name="rsp" bitsize="64"/></feature></target>'


class FakeRemote:
    def __init__(self) -> None:
        self.commands: list[bytes] = []
        self.memory = {0x1000 + offset: (offset + 0x90) & 0xFF for offset in range(256)}
        self.next_stop = b"T05thread:1;"
        self.register_rip = 0x1234
        self.fail_memory = False
        self.closed = False

    async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
        self.commands.append(command)
        if command == b"?":
            return b"T05thread:1;"
        if command.startswith(b"qSupported"):
            return b"PacketSize=40;swbreak+;qXfer:features:read+"
        if command.startswith(b"qXfer:features:read:target.xml:"):
            _, _, _, resource, range_text = command.decode().split(":", 4)
            offset_text, length_text = range_text.split(",", 1)
            offset, length = int(offset_text, 16), int(length_text, 16)
            chunk = TARGET_XML[offset : offset + length]
            marker = b"l" if offset + len(chunk) >= len(TARGET_XML) else b"m"
            return marker + chunk
        if command == b"g":
            return self.register_rip.to_bytes(8, "little").hex().encode() + (0x8000).to_bytes(8, "little").hex().encode()
        if command.startswith(b"m"):
            if self.fail_memory:
                raise RemoteError("target rejected memory read")
            address_text, length_text = command[1:].split(b",", 1)
            address, length = int(address_text, 16), int(length_text, 16)
            return bytes(self.memory.get(address + i, 0) for i in range(length)).hex().encode()
        if command.startswith((b"Z0,", b"z0,")):
            return b"OK"
        if command == b"s":
            self.register_rip += 1
            return self.next_stop
        if command == b"c":
            return self.next_stop
        if command == b"D":
            return b"OK"
        raise AssertionError(f"unexpected target command: {command!r}")

    async def interrupt(self) -> None:
        self.commands.append(b"<interrupt>")

    async def close(self) -> None:
        self.closed = True


def test_uninitialized_target_does_not_claim_a_stopped_target() -> None:
    assert Target(FakeRemote()).state is TargetState.CONNECTING


@pytest.mark.asyncio
async def test_connect_negotiates_capabilities_xml_and_registers(monkeypatch: pytest.MonkeyPatch) -> None:
    remote = FakeRemote()

    async def connect(cls: type, host: str, port: int, *, timeout: float = 3.0) -> FakeRemote:
        assert (host, port) == ("127.0.0.1", 1234)
        return remote

    monkeypatch.setattr("ironcore_debugger.target.RemoteSession.connect", classmethod(connect))
    target = await Target.connect("127.0.0.1", 1234)

    assert target.state is TargetState.STOPPED
    assert target.stop_reply == StopReply(signal=5, reason="signal", thread="1", fields={"thread": "1"})
    assert target.registers["rip"] == 0x1234
    assert target.registers["rsp"] == 0x8000
    assert remote.commands[:2] == [b"?", b"qSupported:multiprocess+;swbreak+;hwbreak+;qXfer:features:read+"]
    assert remote.commands[2].startswith(b"qXfer:features:read:target.xml:0,")
    assert b"g" in remote.commands


@pytest.mark.asyncio
async def test_memory_is_chunked_to_packet_limit_and_returns_only_target_bytes() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    memory = await target.read_memory(0x1000, 100)

    assert memory == bytes((offset + 0x90) & 0xFF for offset in range(100))
    commands = [command for command in remote.commands if command.startswith(b"m")]
    assert len(commands) > 1
    assert all(len(command) <= 0x40 for command in commands)
    assert sum(int(command.split(b",", 1)[1], 16) for command in commands) == 100


@pytest.mark.asyncio
async def test_memory_errors_are_not_zero_filled() -> None:
    remote = FakeRemote()
    remote.fail_memory = True
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    with pytest.raises(TargetError, match="memory"):
        await target.read_memory(0x1000, 8)


@pytest.mark.asyncio
async def test_breakpoint_caches_real_original_byte_and_detach_removes_it() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    await target.add_breakpoint(0x1005)

    assert target.breakpoints == {0x1005: b"\x95"}
    assert remote.commands[-1] == b"Z0,1005,1"
    await target.detach()
    assert b"z0,1005,1" in remote.commands
    assert remote.commands[-1] == b"D"
    assert remote.closed


@pytest.mark.asyncio
async def test_continue_and_step_return_structured_real_stop_and_track_state() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    target.layout = RegisterLayout((RegisterSpec("rip", 64, 0), RegisterSpec("rsp", 64, 8)))
    target.registers = RegisterSet({"rip": 0x1234, "rsp": 0x8000})
    remote.next_stop = b"T02thread:1;"
    stopped = await target.continue_()

    assert stopped.signal == 2 and stopped.reason == "paused"
    assert target.state is TargetState.STOPPED
    remote.next_stop = b"W05"
    exited = await target.step()
    assert exited.reason == "exited" and exited.exit_code == 5
    assert target.state is TargetState.EXITED


@pytest.mark.asyncio
async def test_target_rejects_bad_memory_bounds_and_operations_after_detach() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    for address, length in ((-1, 1), (0, -1), (0, 0)):
        with pytest.raises((ValueError, TargetError)):
            await target.read_memory(address, length)
    await target.detach()
    with pytest.raises(TargetError, match="connected"):
        await target.read_memory(0x1000, 1)


@pytest.mark.asyncio
async def test_step_over_breakpoint_orders_remove_step_reinsert_and_reports_post_step_rip() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    target.layout = RegisterLayout((RegisterSpec("rip", 64, 0), RegisterSpec("rsp", 64, 8)))
    target.registers = RegisterSet({"rip": 0x1234, "rsp": 0x8000})
    await target.add_breakpoint(0x1234)
    remote.commands.clear()

    reply = await target.step()

    assert [command for command in remote.commands if command in (b"s", b"Z0,1234,1", b"z0,1234,1")] == [b"z0,1234,1", b"s", b"Z0,1234,1"]
    assert target.registers is not None and target.registers["rip"] == 0x1235
    assert reply.reason == "signal"


@pytest.mark.asyncio
async def test_continue_skips_current_breakpoint_then_resumes_and_preserves_original_byte() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    target.layout = RegisterLayout((RegisterSpec("rip", 64, 0), RegisterSpec("rsp", 64, 8)))
    target.registers = RegisterSet({"rip": 0x1234, "rsp": 0x8000})
    await target.add_breakpoint(0x1234)
    original = target.original_bytes[0x1234]
    remote.commands.clear()

    await target.continue_()

    assert [command for command in remote.commands if command in (b"z0,1234,1", b"s", b"Z0,1234,1", b"c")] == [b"z0,1234,1", b"s", b"Z0,1234,1", b"c"]
    assert target.original_bytes[0x1234] == original
