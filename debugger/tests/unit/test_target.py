from __future__ import annotations

import asyncio
import contextlib

import pytest
from baremetal_onyx.registers import (
    RegisterLayout,
    RegisterSet,
    RegisterSpec,
    encode_registers,
)
from baremetal_onyx.remote import RemoteError
from baremetal_onyx.rsp import StopReasonKind, StopReply
from baremetal_onyx.target import Target, TargetError, TargetState, UnsupportedError

TARGET_XML = b'<target><architecture>i386:x86-64</architecture><feature name="core"><reg name="rip" bitsize="64"/><reg name="rsp" bitsize="64"/></feature></target>'


class FakeRemote:
    def __init__(self) -> None:
        self.commands: list[bytes] = []
        self.memory = {0x1000 + offset: (offset + 0x90) & 0xFF for offset in range(256)}
        self.next_stop = b"T05thread:1;"
        self.register_rip = 0x1234
        self.fail_memory = False
        self.closed = False
        self.timeout = 3.0
        self.z0_reply = b"OK"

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
            address_bytes, length_bytes = command[1:].split(b",", 1)
            address, length = int(address_bytes, 16), int(length_bytes, 16)
            return bytes(self.memory.get(address + i, 0) for i in range(length)).hex().encode()
        if command.startswith((b"Z0,", b"z0,")):
            return self.z0_reply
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

    monkeypatch.setattr("baremetal_onyx.target.RemoteSession.connect", classmethod(connect))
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


def _stopped_target(remote: FakeRemote | None = None, *, packet_size: int = 0x40) -> Target:
    target = Target(remote or FakeRemote(), packet_size=packet_size)
    target.state = TargetState.STOPPED
    target.layout = RegisterLayout((RegisterSpec("rip", 64, 0), RegisterSpec("rsp", 64, 8)))
    target.registers = RegisterSet({"rip": 0x1234, "rsp": 0x8000})
    return target


def _patch_connect(monkeypatch: pytest.MonkeyPatch, remote: FakeRemote) -> None:
    async def connect(cls: type, host: str, port: int, *, timeout: float = 3.0) -> FakeRemote:
        return remote

    monkeypatch.setattr("baremetal_onyx.target.RemoteSession.connect", classmethod(connect))


class RunningRemote(FakeRemote):
    """Fake remote whose continue request blocks until interrupted."""

    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()

    async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
        if command == b"c":
            self.commands.append(command)
            await self.release.wait()
            return b"T02thread:1;"
        return await super().request(command, timeout=timeout)

    async def interrupt(self) -> None:
        self.commands.append(b"<interrupt>")
        self.release.set()


@pytest.mark.asyncio
async def test_pause_interrupts_running_target_and_when_stopped_is_noop() -> None:
    remote = RunningRemote()
    target = _stopped_target(remote)
    target.stop_reply = StopReply(signal=5, reason="signal", thread="1", fields={})

    assert (await target.pause()) is target.stop_reply
    assert b"<interrupt>" not in remote.commands

    running = asyncio.create_task(target.continue_())
    await asyncio.sleep(0)
    assert target.state is TargetState.RUNNING
    stopped = await target.pause()
    assert stopped.reason == "paused" and stopped.signal == 2
    assert target.state is TargetState.STOPPED
    await running
    assert b"<interrupt>" in remote.commands


@pytest.mark.asyncio
async def test_pause_timeout_closes_transport_and_raises() -> None:
    remote = RunningRemote()
    remote.timeout = 0.01
    target = _stopped_target(remote)

    async def never() -> None:
        await asyncio.Event().wait()

    # Replace the blocking continue request with one that ignores interrupt.
    async def request(command: bytes, *, timeout: float | None = None) -> bytes:
        if command == b"c":
            remote.commands.append(command)
            await never()
        return await FakeRemote.request(remote, command, timeout=timeout)

    async def interrupt_no_release() -> None:
        remote.commands.append(b"<interrupt>")

    remote.request = request  # type: ignore[method-assign]
    remote.interrupt = interrupt_no_release  # type: ignore[method-assign]

    running = asyncio.create_task(target.continue_())
    await asyncio.sleep(0)
    with pytest.raises(TargetError, match="timed out"):
        await target.pause()
    assert remote.closed
    running.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await running


@pytest.mark.asyncio
async def test_detach_from_running_removes_breakpoints_and_sends_detach() -> None:
    remote = RunningRemote()
    target = _stopped_target(remote)
    target.registers = RegisterSet({"rip": 0x2000, "rsp": 0x8000})
    await target.add_breakpoint(0x1005)
    remote.commands.clear()

    running = asyncio.create_task(target.continue_())
    await asyncio.sleep(0)
    assert target.state is TargetState.RUNNING
    await target.detach()
    await running

    assert b"<interrupt>" in remote.commands
    assert b"z0,1005,1" in remote.commands
    assert b"D" in remote.commands
    assert target.breakpoints == {}
    assert target.state is TargetState.DETACHED
    assert remote.closed


@pytest.mark.asyncio
async def test_detach_survives_breakpoint_and_detach_request_failures() -> None:
    class FailingDetachRemote(FakeRemote):
        async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
            if command.startswith(b"z0,") or command == b"D":
                raise RemoteError("peer gone")
            return await super().request(command, timeout=timeout)

    remote = FailingDetachRemote()
    target = _stopped_target(remote)
    await target.add_breakpoint(0x1005)
    # add_breakpoint only uses Z0; z0 cleanup below fails.
    await target.detach()
    assert target.state is TargetState.DETACHED
    assert target.breakpoints == {}
    assert remote.closed


@pytest.mark.asyncio
async def test_resume_failure_reports_error_and_returns_to_stopped() -> None:
    class FailingContinueRemote(FakeRemote):
        async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
            if command == b"c":
                raise RemoteError("transport dropped")
            return await super().request(command, timeout=timeout)

    remote = FailingContinueRemote()
    target = _stopped_target(remote)
    with pytest.raises(TargetError, match="resume failed"):
        await target.continue_()
    assert target.state is TargetState.STOPPED


def test_classify_stop_handles_swbreak_and_detached_target() -> None:
    target = _stopped_target()
    reply = StopReply(signal=5, reason="signal", thread="1", fields={"swbreak": ""})
    classified = target._classify_stop(reply)
    assert classified.reason == "breakpoint"
    target.state = TargetState.DETACHED
    assert target._classify_stop(reply) is reply


@pytest.mark.asyncio
async def test_continue_skip_breakpoint_returns_non_sigtrap_stop_without_continuing() -> None:
    remote = FakeRemote()
    target = _stopped_target(remote)
    await target.add_breakpoint(0x1234)
    remote.commands.clear()
    remote.next_stop = b"W03"

    reply = await target.continue_()

    assert reply.reason == "exited" and reply.exit_code == 3
    assert b"c" not in remote.commands
    assert target.state is TargetState.EXITED
    assert 0x1234 not in target.breakpoints


@pytest.mark.asyncio
async def test_step_failure_still_reinserts_breakpoint() -> None:
    class FailingStepRemote(FakeRemote):
        async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
            if command == b"s":
                self.commands.append(command)
                raise RemoteError("step failed")
            return await super().request(command, timeout=timeout)

    remote = FailingStepRemote()
    target = _stopped_target(remote)
    await target.add_breakpoint(0x1234)
    remote.commands.clear()

    with pytest.raises(TargetError, match="resume failed"):
        await target.step()
    assert 0x1234 in target.breakpoints
    assert [command for command in remote.commands if command in (b"z0,1234,1", b"s", b"Z0,1234,1")] == [b"z0,1234,1", b"s", b"Z0,1234,1"]


@pytest.mark.asyncio
async def test_step_reinsert_failure_raises_and_drops_cached_breakpoint() -> None:
    class ReinsertFailingRemote(FakeRemote):
        fail_z0 = False

        async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
            if self.fail_z0 and command.startswith(b"Z0,"):
                raise RemoteError("reinsert failed")
            return await super().request(command, timeout=timeout)

    remote = ReinsertFailingRemote()
    target = _stopped_target(remote)
    await target.add_breakpoint(0x1234)
    remote.fail_z0 = True

    with pytest.raises(TargetError, match="reinsert failed"):
        await target.step()
    assert 0x1234 not in target.breakpoints


@pytest.mark.asyncio
async def test_breakpoint_add_is_idempotent_and_remove_missing_is_noop() -> None:
    remote = FakeRemote()
    target = _stopped_target(remote)
    await target.add_breakpoint(0x1005)
    remote.commands.clear()
    await target.add_breakpoint(0x1005)
    assert remote.commands == []
    await target.remove_breakpoint(0x9999)
    assert remote.commands == []
    with pytest.raises(ValueError):
        await target.add_breakpoint(-1)
    with pytest.raises(ValueError):
        await target.add_breakpoint(True)


@pytest.mark.asyncio
async def test_breakpoint_request_rejections_and_unexpected_replies() -> None:
    remote = FakeRemote()
    target = _stopped_target(remote)
    remote.z0_reply = b"E01"
    with pytest.raises(TargetError, match="rejected"):
        await target.add_breakpoint(0x1005)
    remote.z0_reply = b"weird"
    with pytest.raises(TargetError, match="unexpected"):
        await target.add_breakpoint(0x1005)
    assert target.breakpoints == {}


@pytest.mark.asyncio
async def test_memory_short_read_error_reply_and_bounds() -> None:
    class ConfigRemote(FakeRemote):
        memory_reply: bytes | None = None

        async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
            if command.startswith(b"m") and self.memory_reply is not None:
                self.commands.append(command)
                return self.memory_reply
            return await super().request(command, timeout=timeout)

    remote = ConfigRemote()
    target = _stopped_target(remote)
    remote.memory_reply = b"90"
    with pytest.raises(TargetError, match="short target memory read"):
        await target.read_memory(0x1000, 4)
    remote.memory_reply = b"E01"
    with pytest.raises(TargetError, match="memory read failed"):
        await target.read_memory(0x1000, 4)
    with pytest.raises(ValueError, match="64-bit"):
        await target.read_memory((1 << 64) - 1, 2)
    with pytest.raises(ValueError):
        await target.read_memory(True, 1)
    with pytest.raises(ValueError):
        await target.read_memory(0x1000, 0)
    tiny = _stopped_target(FakeRemote(), packet_size=1)
    with pytest.raises(TargetError, match="PacketSize too small"):
        await tiny.read_memory(0, 1)


@pytest.mark.asyncio
async def test_refresh_registers_requires_layout_and_wraps_remote_errors() -> None:
    target = _stopped_target()
    target.layout = None
    with pytest.raises(TargetError, match="layout is unavailable"):
        await target.refresh_registers()

    class FailingG(FakeRemote):
        async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
            if command == b"g":
                raise RemoteError("g failed")
            return await super().request(command, timeout=timeout)

    broken = _stopped_target(FailingG())
    with pytest.raises(TargetError, match="cannot read target registers"):
        await broken.refresh_registers()


@pytest.mark.asyncio
async def test_connect_rejects_bad_qsupported_and_closes_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ConfigRemote(FakeRemote):
        supported = b"PacketSize=40;swbreak+;qXfer:features:read+"
        question_error: Exception | None = None

        async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
            if command == b"?" and self.question_error is not None:
                raise self.question_error
            if command.startswith(b"qSupported"):
                return self.supported
            return await super().request(command, timeout=timeout)

    no_feature = ConfigRemote()
    no_feature.supported = b"PacketSize=40;swbreak+"
    _patch_connect(monkeypatch, no_feature)
    with pytest.raises(TargetError, match="does not support qXfer"):
        await Target.connect()
    assert no_feature.closed

    zero_size = ConfigRemote()
    zero_size.supported = b"PacketSize=0;qXfer:features:read+"
    _patch_connect(monkeypatch, zero_size)
    with pytest.raises(TargetError, match="zero PacketSize"):
        await Target.connect()
    assert zero_size.closed

    failed_question = ConfigRemote()
    failed_question.question_error = RemoteError("peer dropped")
    _patch_connect(monkeypatch, failed_question)
    with pytest.raises(TargetError, match="negotiation failed"):
        await Target.connect()
    assert failed_question.closed


class WriteRemote(FakeRemote):
    """Fake target implementing memory/register/watchpoint write packets."""

    def __init__(self, layout: RegisterLayout | None = None) -> None:
        super().__init__()
        self.layout = layout or RegisterLayout(
            (
                RegisterSpec("rax", 64, 0),
                RegisterSpec("rip", 64, 8),
                RegisterSpec("rsp", 64, 16),
                RegisterSpec("eflags", 32, 24),
            )
        )
        self.regs = {
            "rax": 0x11,
            "rip": 0x1234,
            "rsp": 0x8000,
            "eflags": 0x46,
        }
        self.m_reply = b"OK"
        self.m_fail_after: int | None = None
        self.m_written_chunks = 0
        self.m_raises: Exception | None = None
        self.p_reply = b"OK"
        self.p_ignore = False
        self.g_reply = b"OK"
        self.g_ignore = False
        self.watch_reply = b"OK"
        self.unwatch_reply = b"OK"
        self.watch_commands: list[bytes] = []

    async def request(self, command: bytes, *, timeout: float | None = None) -> bytes:
        if command.startswith(b"M"):
            self.commands.append(command)
            if self.m_raises is not None:
                raise self.m_raises
            if self.m_fail_after is not None and self.m_written_chunks >= self.m_fail_after:
                return b"E01"
            if self.m_reply != b"OK":
                return self.m_reply
            address_length, data_hex = command[1:].split(b":", 1)
            address_text, length_text = address_length.split(b",", 1)
            address = int(address_text, 16)
            length = int(length_text, 16)
            raw = bytes.fromhex(data_hex.decode("ascii"))
            if len(raw) != length:
                return b"E01"
            for index, byte in enumerate(raw):
                self.memory[address + index] = byte
            self.m_written_chunks += 1
            return b"OK"
        if command.startswith(b"P"):
            self.commands.append(command)
            if self.p_reply != b"OK":
                return self.p_reply
            index_text, value_hex = command[1:].split(b"=", 1)
            spec = self.layout.registers[int(index_text, 16)]
            raw = bytes.fromhex(value_hex.decode("ascii"))
            if len(raw) != spec.byte_size:
                return b"E01"
            if not self.p_ignore:
                self.regs[spec.name] = int.from_bytes(raw, "little")
            return b"OK"
        if command.startswith(b"G"):
            self.commands.append(command)
            if self.g_reply != b"OK":
                return self.g_reply
            raw = bytes.fromhex(command[1:].decode("ascii"))
            if len(raw) != self.layout.byte_size:
                return b"E01"
            if not self.g_ignore:
                for spec in self.layout.registers:
                    self.regs[spec.name] = int.from_bytes(
                        raw[spec.offset : spec.offset + spec.byte_size], "little"
                    )
            return b"OK"
        if command == b"g":
            self.commands.append(command)
            return bytes(encode_registers(self.layout, self.regs).hex().encode("ascii"))
        if command.startswith((b"Z2,", b"Z3,", b"Z4,")):
            self.commands.append(command)
            self.watch_commands.append(command)
            return self.watch_reply
        if command.startswith((b"z2,", b"z3,", b"z4,")):
            self.commands.append(command)
            self.watch_commands.append(command)
            return self.unwatch_reply
        return await super().request(command, timeout=timeout)


def _write_target(
    remote: WriteRemote | None = None, *, packet_size: int = 0x40
) -> tuple[Target, WriteRemote]:
    remote = remote or WriteRemote()
    target = Target(remote, packet_size=packet_size)
    target.state = TargetState.STOPPED
    target.layout = remote.layout
    target.registers = RegisterSet(dict(remote.regs))
    return target, remote


@pytest.mark.asyncio
async def test_write_memory_chunks_to_packet_size_and_reads_back() -> None:
    target, remote = _write_target(packet_size=0x40)
    payload = bytes(range(100))
    await target.write_memory(0x2000, payload)

    commands = [command for command in remote.commands if command.startswith(b"M")]
    assert len(commands) > 1
    assert all(len(command) <= 0x40 for command in commands)
    assert all(command.startswith(b"M") for command in commands)
    total = 0
    for command in commands:
        address_length, _ = command[1:].split(b":", 1)
        _, length_text = address_length.split(b",", 1)
        total += int(length_text, 16)
    assert total == len(payload)
    assert await target.read_memory(0x2000, len(payload)) == payload


@pytest.mark.asyncio
async def test_write_memory_errors_never_report_success() -> None:
    target, remote = _write_target(packet_size=0x40)
    remote.m_reply = b"E01"
    with pytest.raises(TargetError, match="memory write failed"):
        await target.write_memory(0x2000, b"\x01")
    remote.m_reply = b"OK"
    remote.m_raises = RemoteError("peer dropped")
    with pytest.raises(TargetError, match="memory write failed"):
        await target.write_memory(0x2000, b"\x01")
    remote.m_raises = None
    remote.m_reply = b"weird"
    with pytest.raises(TargetError, match="unexpected response"):
        await target.write_memory(0x2000, b"\x01")

    remote.m_reply = b"OK"
    remote.m_written_chunks = 0
    remote.m_fail_after = 1
    with pytest.raises(TargetError, match="memory write failed"):
        await target.write_memory(0x2000, bytes(range(80)))
    assert remote.m_written_chunks == 1

    for address, data in (
        (-1, b"\x00"),
        (True, b"\x00"),
        (0, b""),
        ((1 << 64) - 1, b"\x00\x00"),
        (0, "not bytes"),  # type: ignore[arg-type]
    ):
        with pytest.raises(ValueError):
            await target.write_memory(address, data)  # type: ignore[arg-type]
    target.state = TargetState.RUNNING
    with pytest.raises(TargetError, match="stopped"):
        await target.write_memory(0x2000, b"\x00")
    tiny, _ = _write_target(packet_size=1)
    with pytest.raises(TargetError, match="PacketSize too small"):
        await tiny.write_memory(0, b"\x00")


@pytest.mark.asyncio
async def test_write_register_uses_p_index_and_verified_readback() -> None:
    target, remote = _write_target()
    await target.write_register("rax", 0x1122334455667788)

    assert b"P0=8877665544332211" in remote.commands
    assert remote.regs["rax"] == 0x1122334455667788
    assert target.registers is not None
    assert target.registers["rax"] == 0x1122334455667788
    assert target.registers["rip"] == 0x1234

    remote.p_ignore = True
    old = remote.regs["rax"]
    with pytest.raises(TargetError, match="did not apply register rax write"):
        await target.write_register("rax", 0x99)
    assert target.registers["rax"] == old

    remote.p_ignore = False
    remote.p_reply = b"E01"
    with pytest.raises(TargetError, match="register write failed"):
        await target.write_register("rax", 0x99)
    remote.p_reply = b"OK"
    with pytest.raises(TargetError, match="does not fit"):
        await target.write_register("eflags", 1 << 32)
    with pytest.raises(TargetError, match="no register"):
        await target.write_register("missing", 1)
    target.state = TargetState.RUNNING
    with pytest.raises(TargetError, match="stopped"):
        await target.write_register("rax", 1)


@pytest.mark.asyncio
async def test_write_registers_builds_full_g_blob_and_verifies_readback() -> None:
    target, remote = _write_target()
    await target.write_registers({"rax": 0xDEAD, "rip": 0x2000})

    expected_blob = encode_registers(
        remote.layout,
        {
            "rax": 0xDEAD,
            "rip": 0x2000,
            "rsp": 0x8000,
            "eflags": 0x46,
        },
    )
    assert b"G" + expected_blob.hex().encode("ascii") in remote.commands
    assert remote.regs == {
        "rax": 0xDEAD,
        "rip": 0x2000,
        "rsp": 0x8000,
        "eflags": 0x46,
    }
    assert target.registers is not None
    assert target.registers["rip"] == 0x2000

    # A one-register update preserves all other live registers from the base.
    await target.write_registers({"eflags": 0x202})
    assert remote.regs["rax"] == 0xDEAD
    assert remote.regs["eflags"] == 0x202

    before = list(remote.commands)
    await target.write_registers({})
    assert remote.commands == before

    remote.g_ignore = True
    with pytest.raises(TargetError, match="did not apply register rax write"):
        await target.write_registers({"rax": 7})
    remote.g_ignore = False
    remote.g_reply = b"E02"
    with pytest.raises(TargetError, match="register write failed"):
        await target.write_registers({"rax": 7})
    with pytest.raises(TargetError, match="mapping"):
        await target.write_registers(["rax"])  # type: ignore[arg-type]
    target.state = TargetState.RUNNING
    with pytest.raises(TargetError, match="stopped"):
        await target.write_registers({"rax": 1})


@pytest.mark.asyncio
async def test_watchpoints_track_codes_aliases_and_detach_cleanup() -> None:
    target, remote = _write_target()
    await target.add_watchpoint(0x2000)
    await target.add_watchpoint(0x3000, "read", 4)
    await target.add_watchpoint(0x4000, "access", 2)
    assert [command for command in remote.watch_commands] == [
        b"Z2,2000,8",
        b"Z3,3000,4",
        b"Z4,4000,2",
    ]
    assert [(wp.address, wp.kind, wp.length) for wp in target.watchpoints] == [
        (0x2000, "write", 8),
        (0x3000, "read", 4),
        (0x4000, "access", 2),
    ]
    remote.watch_commands.clear()
    await target.add_watchpoint(0x2000, "write", 8)
    assert remote.watch_commands == []

    await target.remove_watchpoint(0x3000, "rwatch")
    assert remote.watch_commands == [b"z3,3000,4"]
    assert [wp.address for wp in target.watchpoints] == [0x2000, 0x4000]
    remote.watch_commands.clear()
    await target.remove_watchpoint(0x9999)
    assert remote.watch_commands == []

    with pytest.raises(ValueError, match="unknown watchpoint"):
        await target.add_watchpoint(0x2000, "bogus")
    for address, length in ((-1, 8), (True, 1), (0x1000, 0), (0x1000, True)):
        with pytest.raises(ValueError):
            await target.add_watchpoint(address, "write", length)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="64-bit"):
        await target.add_watchpoint((1 << 64) - 1, "write", 2)
    target.state = TargetState.RUNNING
    with pytest.raises(TargetError, match="stopped"):
        await target.add_watchpoint(0x5000)
    target.state = TargetState.DETACHED
    with pytest.raises(TargetError, match="connected"):
        await target.remove_watchpoint(0x2000)

    target, remote = _write_target()
    await target.add_watchpoint(0x2000, "write", 8)
    await target.add_watchpoint(0x3000, "read", 4)
    remote.watch_commands.clear()
    await target.detach()
    assert remote.watch_commands == [b"z2,2000,8", b"z3,3000,4"]
    assert remote.commands[-1] == b"D"
    assert target.watchpoints == ()
    assert target.state is TargetState.DETACHED


@pytest.mark.asyncio
async def test_watchpoint_rejections_and_failed_detach_cleanup() -> None:
    target, remote = _write_target()
    remote.watch_reply = b"E01"
    with pytest.raises(TargetError, match="watchpoint set failed"):
        await target.add_watchpoint(0x2000)
    assert target.watchpoints == ()

    remote.watch_reply = b"OK"
    await target.add_watchpoint(0x2000)
    remote.unwatch_reply = b"E04"
    with pytest.raises(TargetError, match="watchpoint clear failed"):
        await target.remove_watchpoint(0x2000)
    assert len(target.watchpoints) == 1
    await target.detach()
    assert target.watchpoints == ()
    assert target.state is TargetState.DETACHED


def test_classify_stop_recognizes_watchpoint_replies() -> None:
    target, _ = _write_target()
    for field, reason in (
        ("watch", "watchpoint"),
        ("rwatch", "rwatchpoint"),
        ("awatch", "awatchpoint"),
    ):
        reply = StopReply(
            signal=5,
            reason="signal",
            thread="1",
            fields={"thread": "1", field: "2000"},
        )
        classified = target._classify_stop(reply)
        assert classified.reason == reason
        assert classified.fields[field] == "2000"
        assert target.state is TargetState.STOPPED


def test_normalize_watchpoint_kind_aliases() -> None:
    from baremetal_onyx.target import normalize_watchpoint_kind

    assert normalize_watchpoint_kind("write") == "write"
    assert normalize_watchpoint_kind("w") == "write"
    assert normalize_watchpoint_kind("watch") == "write"
    assert normalize_watchpoint_kind("WRITE") == "write"
    assert normalize_watchpoint_kind("read") == "read"
    assert normalize_watchpoint_kind("r") == "read"
    assert normalize_watchpoint_kind("rwatch") == "read"
    assert normalize_watchpoint_kind("access") == "access"
    assert normalize_watchpoint_kind("a") == "access"
    assert normalize_watchpoint_kind("awatch") == "access"
    for bad in ("bogus", ""):
        with pytest.raises(ValueError, match="unknown watchpoint kind"):
            normalize_watchpoint_kind(bad)
    for non_string in (2, True):
        with pytest.raises(ValueError, match="must be one of"):
            normalize_watchpoint_kind(non_string)  # type: ignore[arg-type]


def test_classify_stop_sigtrap_at_breakpoint_rip_is_breakpoint() -> None:
    target = _stopped_target()
    target._breakpoints[0x1234] = b"\xcc"
    reply = StopReply(signal=5, reason="signal", thread="1", fields={"thread": "1"})
    classified = target._classify_stop(reply)
    assert classified.reason == "breakpoint"
    assert target.state is TargetState.STOPPED


def test_classify_stop_non_sigtrap_signal_at_breakpoint_rip_stays_signal() -> None:
    target = _stopped_target()
    target._breakpoints[0x1234] = b"\xcc"
    reply = StopReply(signal=6, reason="signal", thread="1", fields={"thread": "1"})
    classified = target._classify_stop(reply)
    assert classified.reason == "signal"
    assert classified.signal == 6
    assert target.state is TargetState.STOPPED


@pytest.mark.asyncio
async def test_read_memory_batched_coalesces_adjacent_ranges_into_one_packet() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    data = await target.read_memory_batched([(0x1000, 8), (0x1008, 8)])

    m_commands = [command for command in remote.commands if command.startswith(b"m")]
    assert m_commands == [b"m1000,10"]
    assert data[0x1000] == bytes((offset + 0x90) & 0xFF for offset in range(8))
    assert data[0x1008] == bytes((offset + 0x90) & 0xFF for offset in range(8, 16))


@pytest.mark.asyncio
async def test_read_memory_batched_absorbs_nearby_ranges_within_packet_cap() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x1000)
    target.state = TargetState.STOPPED
    data = await target.read_memory_batched([(0x1000, 64), (0x1040, 64)])

    m_commands = [command for command in remote.commands if command.startswith(b"m")]
    assert m_commands == [b"m1000,80"]
    expected = bytes((offset + 0x90) & 0xFF for offset in range(128))
    assert data[0x1000] == expected[:64]
    assert data[0x1040] == expected[64:]


@pytest.mark.asyncio
async def test_read_memory_batched_issues_one_packet_per_separated_chunk() -> None:
    remote = FakeRemote()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    await target.read_memory_batched([(0x1000, 4), (0x1020, 4)])

    m_commands = [command for command in remote.commands if command.startswith(b"m")]
    assert m_commands == [b"m1000,4", b"m1020,4"]


@pytest.mark.asyncio
async def test_read_memory_batched_propagates_per_chunk_errors() -> None:
    class FailSecondChunk(FakeRemote):
        def __init__(self) -> None:
            super().__init__()
            self.m_count = 0

        async def request(
            self, command: bytes, *, timeout: float | None = None
        ) -> bytes:
            if command.startswith(b"m"):
                self.m_count += 1
                if self.m_count == 2:
                    raise RemoteError("chunk 2 dropped")
                return await super().request(command, timeout=timeout)
            return await super().request(command, timeout=timeout)

    remote = FailSecondChunk()
    target = Target(remote, packet_size=0x40)
    target.state = TargetState.STOPPED
    # (0x1000, 8) then (0x1020, 8): span 40 bytes > 16-byte cap -> two chunks.
    with pytest.raises(TargetError, match="memory"):
        await target.read_memory_batched([(0x1000, 8), (0x1020, 8)])
    assert remote.m_count == 2


@pytest.mark.asyncio
async def test_read_memory_batched_rejects_bad_ranges() -> None:
    target = _stopped_target()
    for bad in (
        [(-1, 1)],
        [(0, 0)],
        [(0, -1)],
        [(True, 1)],
        [(0, True)],
        [((1 << 64) - 1, 2)],
    ):
        with pytest.raises(ValueError):
            await target.read_memory_batched(bad)
    target.state = TargetState.RUNNING
    with pytest.raises(TargetError, match="stopped"):
        await target.read_memory_batched([(0x1000, 1)])
    target.state = TargetState.STOPPED
    assert await target.read_memory_batched([]) == {}


def test_stop_reason_returns_structured_classification() -> None:
    target = _stopped_target()
    assert target.stop_reason is None
    target.stop_reply = StopReply(
        signal=5, reason="signal", thread="1", fields={"thread": "1", "watch": "2000"}
    )
    reason = target.stop_reason
    assert reason is not None
    assert reason.kind is StopReasonKind.WATCHPOINT
    assert reason.address == 0x2000
    assert reason.signal == 5
    assert reason.thread == "1"


@pytest.mark.asyncio
async def test_threads_and_process_info_are_unsupported_stubs() -> None:
    target = _stopped_target()
    with pytest.raises(UnsupportedError, match="thread"):
        await target.threads()
    with pytest.raises(UnsupportedError, match="process"):
        await target.process_info()
