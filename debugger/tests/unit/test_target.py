from __future__ import annotations

import asyncio
import contextlib

import pytest

from baremetal_onyx.registers import RegisterLayout, RegisterSet, RegisterSpec
from baremetal_onyx.remote import RemoteError
from baremetal_onyx.rsp import StopReply
from baremetal_onyx.target import Target, TargetError, TargetState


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
            address_text, length_text = command[1:].split(b",", 1)
            address, length = int(address_text, 16), int(length_text, 16)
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
