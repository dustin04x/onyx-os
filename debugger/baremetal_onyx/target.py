"""High-level target operations (reads, writes, breakpoints, watchpoints) over RSP."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum

from .errors import UnsupportedError
from .registers import (
    RegisterError,
    RegisterLayout,
    RegisterSet,
    decode_registers,
    encode_register_value,
    encode_registers,
    fetch_register_layout,
)
from .remote import RemoteError, RemoteSession
from .rsp import (
    RSPError,
    StopReason,
    StopReasonKind,
    StopReply,
    classify_stop_reply,
    decode_hex,
    encode_hex,
    parse_stop_reply,
)


class TargetError(RuntimeError):
    """Invalid target operation or target-side RSP error."""


@dataclass(frozen=True)
class Watchpoint:
    """An active hardware watchpoint registered with the target."""

    address: int
    kind: str = "write"
    length: int = 8


_WATCHPOINT_CODES = {"write": 2, "read": 3, "access": 4}
_WATCHPOINT_ALIASES = {
    "write": "write",
    "w": "write",
    "watch": "write",
    "read": "read",
    "r": "read",
    "rwatch": "read",
    "access": "access",
    "a": "access",
    "awatch": "access",
}
_STOP_WATCHPOINT_FIELDS = (
    ("watch", "watchpoint"),
    ("rwatch", "rwatchpoint"),
    ("awatch", "awatchpoint"),
)


def _coalesce_ranges(
    ranges: list[tuple[int, int]], capacity: int
) -> list[tuple[int, int]]:
    """Coalesce validated ranges into chunks bounded by ``capacity`` bytes.

    Overlapping or adjacent ranges merge into one chunk; a disjoint range is
    absorbed into the current chunk when the combined span fits ``capacity``,
    so several nearby ranges can be read with a single ``m`` packet.
    """
    if not ranges:
        return []
    ordered = sorted(ranges, key=lambda item: (item[0], item[1]))
    chunks: list[list[int]] = []
    for address, length in ordered:
        end = address + length
        if not chunks:
            chunks.append([address, end])
            continue
        chunk = chunks[-1]
        chunk_start, chunk_end = chunk[0], chunk[1]
        if address <= chunk_end:
            if end > chunk_end:
                chunk[1] = end
        elif end - chunk_start <= capacity:
            chunk[1] = end
        else:
            chunks.append([address, end])
    return [(start, end) for start, end in chunks]


def normalize_watchpoint_kind(kind: str) -> str:
    """Return the canonical watchpoint kind (write/read/access)."""
    if not isinstance(kind, str):
        raise ValueError("watchpoint kind must be one of: write, read, access")
    normalized = _WATCHPOINT_ALIASES.get(kind.casefold())
    if normalized is None:
        raise ValueError(f"unknown watchpoint kind: {kind!r}")
    return normalized


class TargetState(str, Enum):
    CONNECTING = "connecting"
    STOPPED = "stopped"
    RUNNING = "running"
    EXITED = "exited"
    DETACHED = "detached"


class Target:
    """A connected target with negotiated register, memory, and breakpoint state.

    The class never synthesizes target values. Register and memory snapshots are
    populated only from successful responses returned by the connected target.
    """

    def __init__(
        self,
        remote: RemoteSession,
        *,
        packet_size: int = 0x4000,
        features: frozenset[str] = frozenset(),
    ) -> None:
        if packet_size < 1:
            raise ValueError("packet_size must be positive")
        self.remote = remote
        self.packet_size = packet_size
        self.features = features
        self.layout: RegisterLayout | None = None
        self.registers: RegisterSet | None = None
        self.stop_reply: StopReply | None = None
        self.state = TargetState.CONNECTING
        self._breakpoints: dict[int, bytes] = {}
        self._watchpoints: dict[tuple[int, str], Watchpoint] = {}
        self._run_done = asyncio.Event()
        self._run_done.set()

    @classmethod
    async def connect(
        cls,
        host: str = "127.0.0.1",
        port: int = 1234,
        *,
        timeout: float = 3.0,
    ) -> Target:
        """Connect and negotiate initial stop, QEMU features, XML and registers."""
        remote = await RemoteSession.connect(host, port, timeout=timeout)
        target = cls(remote)
        try:
            initial = await remote.request(b"?")
            target.stop_reply = parse_stop_reply(initial)
            if target.stop_reply.reason in ("exited", "terminated"):
                target.state = TargetState.EXITED
                return target
            target.state = TargetState.STOPPED

            supported = await remote.request(
                b"qSupported:multiprocess+;swbreak+;hwbreak+;qXfer:features:read+"
            )
            packet_match = re.search(rb"(?:^|;)PacketSize=([0-9a-fA-F]+)(?:;|$)", supported)
            if packet_match is not None:
                try:
                    target.packet_size = int(packet_match.group(1), 16)
                except ValueError as exc:
                    raise TargetError("invalid PacketSize in qSupported reply") from exc
                if target.packet_size < 1:
                    raise TargetError("invalid zero PacketSize in qSupported reply")
            target.features = frozenset(
                item.decode("ascii", errors="replace")
                for item in supported.split(b";")
                if item
            )
            if b"qXfer:features:read+" not in supported.split(b";"):
                raise TargetError("target does not support qXfer:features:read")
            target.layout = await fetch_register_layout(
                remote, packet_size=target.packet_size
            )
            await target.refresh_registers()
            target.state = TargetState.STOPPED
            return target
        except (
            RemoteError,
            RSPError,
            RegisterError,
            TargetError,
            RecursionError,
            ValueError,
            OverflowError,
        ) as exc:
            await remote.close()
            if isinstance(exc, TargetError):
                raise
            raise TargetError(f"target connection negotiation failed: {exc}") from exc

    @property
    def breakpoints(self) -> dict[int, bytes]:
        """A copy of active software breakpoints and their original target bytes."""
        return dict(self._breakpoints)

    @property
    def original_bytes(self) -> dict[int, bytes]:
        """Original instruction bytes cached beneath active software breakpoints."""
        return dict(self._breakpoints)

    @property
    def watchpoints(self) -> tuple[Watchpoint, ...]:
        """Active hardware watchpoints in registration order."""
        return tuple(self._watchpoints.values())

    @property
    def stop_reason(self) -> StopReason | None:
        """Structured classification of the most recent stop, if one was recorded."""
        if self.stop_reply is None:
            return None
        return classify_stop_reply(self.stop_reply)

    def _require_connected(self) -> None:
        if self.state is TargetState.DETACHED:
            raise TargetError("target is not connected")

    def _require_stopped(self) -> None:
        self._require_connected()
        if self.state is not TargetState.STOPPED:
            raise TargetError(f"target must be stopped (state: {self.state.value})")

    async def _request_ok(self, command: bytes) -> None:
        try:
            response = await self.remote.request(command)
        except RemoteError as exc:
            raise TargetError(f"target request failed: {exc}") from exc
        if response == b"OK":
            return
        if response.startswith(b"E"):
            raise TargetError(f"target rejected {command[:1].decode('ascii', 'replace')} request: {response.decode('ascii', 'replace')}")
        raise TargetError(f"unexpected target response to {command[:1]!r}: {response!r}")

    async def refresh_registers(self) -> RegisterSet:
        """Read and decode the real ``g`` register packet while stopped."""
        self._require_stopped()
        if self.layout is None:
            raise TargetError("target register layout is unavailable")
        try:
            reply = await self.remote.request(b"g")
            self.registers = decode_registers(self.layout, decode_hex(reply))
        except (RemoteError, RSPError, RegisterError) as exc:
            raise TargetError(f"cannot read target registers: {exc}") from exc
        return self.registers

    async def read_memory(self, address: int, length: int) -> bytes:
        """Read exact target bytes in bounded ``m`` packets; never zero-fill."""
        self._require_stopped()
        if not isinstance(address, int) or isinstance(address, bool) or address < 0:
            raise ValueError("address must be a non-negative integer")
        if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
            raise ValueError("length must be a positive integer")
        if address + length > 1 << 64:
            raise ValueError("memory range exceeds the 64-bit address space")
        output = bytearray()
        cursor = address
        remaining = length
        while remaining:
            prefix = f"m{cursor:x},".encode("ascii")
            available_hex = self.packet_size - len(prefix) - 1
            count = min(remaining, max(1, available_hex // 2))
            command = prefix + f"{count:x}".encode("ascii")
            if len(command) > self.packet_size:
                raise TargetError("PacketSize too small for a memory-read request")
            try:
                reply = await self.remote.request(command)
                if reply.startswith(b"E"):
                    raise TargetError(f"target memory read failed at 0x{cursor:x}: {reply!r}")
                data = decode_hex(reply)
            except (RemoteError, RSPError) as exc:
                raise TargetError(f"target memory read failed at 0x{cursor:x}: {exc}") from exc
            if len(data) != count:
                raise TargetError(
                    f"short target memory read at 0x{cursor:x}: expected {count} bytes, got {len(data)}"
                )
            output.extend(data)
            cursor += count
            remaining -= count
        return bytes(output)

    def _packet_data_capacity(self) -> int:
        """Data bytes that fit in one ``m`` packet, conservatively bounded."""
        return max(8, (self.packet_size - 32) // 2)

    async def read_memory_batched(self, ranges: Sequence[tuple[int, int]]) -> dict[int, bytes]:
        """Read several disjoint target ranges in the fewest ``m`` packets.

        Validated ranges are coalesced: overlapping or adjacent ranges merge,
        and a disjoint range is absorbed into the current packet when the
        combined span fits the packet data cap. Each coalesced chunk is read
        with a single ``m`` request (further chunked by :meth:`read_memory`
        only when a single range exceeds the cap). Per-chunk failures
        propagate; nothing is zero-filled and partial results are not returned.

        Returns a mapping from each requested start address to the bytes read
        for that range.
        """
        self._require_stopped()
        if isinstance(ranges, str | bytes) or not isinstance(ranges, Sequence):
            raise ValueError("ranges must be a sequence of (address, length) pairs")
        validated: list[tuple[int, int]] = []
        for address, length in ranges:
            if not isinstance(address, int) or isinstance(address, bool) or address < 0:
                raise ValueError("batched read address must be a non-negative integer")
            if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
                raise ValueError("batched read length must be a positive integer")
            if address + length > 1 << 64:
                raise ValueError("batched memory range exceeds the 64-bit address space")
            validated.append((address, length))
        if not validated:
            return {}
        capacity = self._packet_data_capacity()
        result: dict[int, bytes] = {}
        for chunk_start, chunk_end in _coalesce_ranges(validated, capacity):
            data = await self.read_memory(chunk_start, chunk_end - chunk_start)
            for address, length in validated:
                if chunk_start <= address and address + length <= chunk_end:
                    offset = address - chunk_start
                    result[address] = data[offset : offset + length]
        return result

    async def write_memory(self, address: int, data: bytes) -> None:
        """Write exact target bytes in bounded ``M`` packets.

        The hex form is used because QEMU's gdbstub reliably accepts it and RSP
        packet escaping is handled by the transport for any payload. A write is
        reported successful only after the target acknowledges every chunk.
        """
        self._require_stopped()
        if not isinstance(address, int) or isinstance(address, bool) or address < 0:
            raise ValueError("address must be a non-negative integer")
        if not isinstance(data, bytes | bytearray | memoryview):
            raise ValueError("memory data must be bytes-like")
        payload = bytes(data)
        if not payload:
            raise ValueError("memory data must be non-empty")
        if address + len(payload) > 1 << 64:
            raise ValueError("memory range exceeds the 64-bit address space")
        cursor = address
        offset = 0
        while offset < len(payload):
            remaining = len(payload) - offset
            prefix = f"M{cursor:x},".encode("ascii")
            # command = prefix + "<count-hex>:<2*count hex>" plus framing room.
            max_count = (
                self.packet_size - len(prefix) - len(f"{remaining:x}") - 1
            ) // 2
            if max_count < 1:
                raise TargetError("PacketSize too small for a memory-write request")
            count = min(remaining, max_count)
            chunk = payload[offset : offset + count]
            command = (
                prefix
                + f"{count:x}:".encode("ascii")
                + encode_hex(chunk)
            )
            if len(command) > self.packet_size:
                raise TargetError("PacketSize too small for a memory-write request")
            try:
                response = await self.remote.request(command)
            except RemoteError as exc:
                raise TargetError(
                    f"target memory write failed at 0x{cursor:x}: {exc}"
                ) from exc
            if response != b"OK":
                if response.startswith(b"E"):
                    raise TargetError(
                        f"target memory write failed at 0x{cursor:x}: {response.decode('ascii', 'replace')}"
                    )
                raise TargetError(
                    f"target memory write failed at 0x{cursor:x}: unexpected response {response!r}"
                )
            cursor += count
            offset += count

    async def write_register(self, name: str, value: int) -> None:
        """Write one register with ``P`` and verify it from a fresh ``g`` read."""
        self._require_stopped()
        layout = self.layout
        if layout is None:
            raise TargetError("target register layout is unavailable")
        try:
            spec = layout.spec(name)
            index = layout.index_of(name)
            encoded = encode_register_value(spec, value)
        except RegisterError as exc:
            raise TargetError(str(exc)) from exc
        command = f"P{index:x}=".encode("ascii") + encode_hex(encoded)
        if len(command) > self.packet_size:
            raise TargetError("PacketSize too small for a register-write request")
        try:
            await self._request_ok(command)
        except TargetError as exc:
            raise TargetError(f"target register write failed for {name}: {exc}") from exc
        await self.refresh_registers()
        if self.registers is None or self.registers[name] != value:
            actual = self.registers[name] if self.registers is not None and name in self.registers else None
            actual_text = f"0x{actual:x}" if actual is not None else "unavailable"
            raise TargetError(
                f"target did not apply register {name} write: expected 0x{value:x}, read back {actual_text}"
            )

    async def write_registers(self, values: Mapping[str, int]) -> None:
        """Write several registers with ``G`` and verify them from fresh ``g`` read."""
        self._require_stopped()
        layout = self.layout
        if layout is None:
            raise TargetError("target register layout is unavailable")
        if not isinstance(values, Mapping):
            raise TargetError("register values must be a mapping")
        if not values:
            return
        if self.registers is None:
            await self.refresh_registers()
        try:
            blob = encode_registers(layout, values, base=self.registers)
        except RegisterError as exc:
            raise TargetError(str(exc)) from exc
        command = b"G" + encode_hex(blob)
        if len(command) > self.packet_size:
            raise TargetError("PacketSize too small for a register-write request")
        try:
            await self._request_ok(command)
        except TargetError as exc:
            raise TargetError(f"target register write failed: {exc}") from exc
        await self.refresh_registers()
        for name, value in values.items():
            actual = (
                self.registers[name]
                if self.registers is not None and name in self.registers
                else None
            )
            if actual != value:
                actual_text = f"0x{actual:x}" if actual is not None else "unavailable"
                raise TargetError(
                    f"target did not apply register {name} write: expected 0x{value:x}, read back {actual_text}"
                )

    async def add_breakpoint(self, address: int) -> None:
        """Set an RSP software breakpoint, preserving the actual original byte."""
        self._require_stopped()
        if not isinstance(address, int) or isinstance(address, bool) or address < 0:
            raise ValueError("breakpoint address must be a non-negative integer")
        if address in self._breakpoints:
            return
        original = await self.read_memory(address, 1)
        await self._request_ok(f"Z0,{address:x},1".encode("ascii"))
        self._breakpoints[address] = original

    async def remove_breakpoint(self, address: int) -> None:
        """Remove an active software breakpoint."""
        self._require_stopped()
        if address not in self._breakpoints:
            return
        await self._request_ok(f"z0,{address:x},1".encode("ascii"))
        del self._breakpoints[address]

    async def add_watchpoint(
        self, address: int, kind: str = "write", length: int = 8
    ) -> None:
        """Set an RSP hardware watchpoint (``Z2`` write, ``Z3`` read, ``Z4`` access)."""
        self._require_stopped()
        normalized = normalize_watchpoint_kind(kind)
        if not isinstance(address, int) or isinstance(address, bool) or address < 0:
            raise ValueError("watchpoint address must be a non-negative integer")
        if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
            raise ValueError("watchpoint length must be a positive integer")
        if address + length > 1 << 64:
            raise ValueError("watchpoint range exceeds the 64-bit address space")
        key = (address, normalized)
        if key in self._watchpoints:
            return
        code = _WATCHPOINT_CODES[normalized]
        try:
            await self._request_ok(
                f"Z{code},{address:x},{length:x}".encode("ascii")
            )
        except TargetError as exc:
            raise TargetError(
                f"target watchpoint set failed at 0x{address:x}: {exc}"
            ) from exc
        self._watchpoints[key] = Watchpoint(address, normalized, length)

    async def remove_watchpoint(self, address: int, kind: str = "write") -> None:
        """Remove an active hardware watchpoint."""
        self._require_stopped()
        normalized = normalize_watchpoint_kind(kind)
        if not isinstance(address, int) or isinstance(address, bool) or address < 0:
            raise ValueError("watchpoint address must be a non-negative integer")
        key = (address, normalized)
        watchpoint = self._watchpoints.get(key)
        if watchpoint is None:
            return
        code = _WATCHPOINT_CODES[normalized]
        try:
            await self._request_ok(
                f"z{code},{watchpoint.address:x},{watchpoint.length:x}".encode("ascii")
            )
        except TargetError as exc:
            raise TargetError(
                f"target watchpoint clear failed at 0x{watchpoint.address:x}: {exc}"
            ) from exc
        del self._watchpoints[key]

    def _classify_stop(self, reply: StopReply) -> StopReply:
        if self.state is TargetState.DETACHED:
            return reply
        if reply.reason in ("exited", "terminated"):
            self.state = TargetState.EXITED
            return reply
        self.state = TargetState.STOPPED
        structured = classify_stop_reply(reply)
        if structured.kind in (
            StopReasonKind.WATCHPOINT,
            StopReasonKind.RWATCHPOINT,
            StopReasonKind.AWATCHPOINT,
        ):
            return replace(reply, reason=structured.kind.value)
        if structured.kind is StopReasonKind.PAUSED:
            return replace(reply, reason="paused")
        reported_swbreak = "swbreak" in reply.fields
        rip = self.registers.get("rip") if self.registers is not None else None
        if reported_swbreak or (reply.signal == 5 and rip in self._breakpoints):
            return replace(reply, reason="breakpoint")
        return reply

    async def _wait_for_stop(self, command: bytes) -> StopReply:
        self.state = TargetState.RUNNING
        self._run_done.clear()
        try:
            reply = await self.remote.request(command, timeout=None)
            parsed = parse_stop_reply(reply)
            self.stop_reply = parsed
            if parsed.reason not in ("exited", "terminated"):
                self.state = TargetState.STOPPED
                await self.refresh_registers()
            parsed = self._classify_stop(parsed)
            self.stop_reply = parsed
            return parsed
        except (RemoteError, RSPError, TargetError) as exc:
            if self.state is not TargetState.DETACHED:
                self.state = TargetState.STOPPED
            raise TargetError(f"target resume failed: {exc}") from exc
        finally:
            self._run_done.set()

    async def _skip_breakpoint(self, address: int) -> StopReply:
        original = self._breakpoints[address]
        await self._request_ok(f"z0,{address:x},1".encode("ascii"))
        self._breakpoints.pop(address, None)
        primary_failed = True
        try:
            result = await self._wait_for_stop(b"s")
            primary_failed = False
            return result
        finally:
            if self.state is TargetState.STOPPED:
                try:
                    await self._request_ok(f"Z0,{address:x},1".encode("ascii"))
                except TargetError:
                    # The breakpoint is genuinely gone on the target; do not
                    # keep a false cached original. Re-raise only the cleanup
                    # failure when the original step/continue succeeded.
                    if not primary_failed:
                        raise
                else:
                    self._breakpoints[address] = original

    async def continue_(self) -> StopReply:
        """Continue until a real stop reply arrives; running wait is unbounded."""
        self._require_stopped()
        rip = self.registers.get("rip") if self.registers is not None else None
        if rip in self._breakpoints:
            stepped = await self._skip_breakpoint(rip)
            if stepped.reason != "signal" or stepped.signal != 5:
                return stepped
        return await self._wait_for_stop(b"c")

    async def step(self) -> StopReply:
        """Execute one instruction, transparently stepping over an active breakpoint."""
        self._require_stopped()
        rip = self.registers.get("rip") if self.registers is not None else None
        if rip in self._breakpoints:
            return await self._skip_breakpoint(rip)
        return await self._wait_for_stop(b"s")

    async def threads(self) -> list[str]:
        """Query target thread IDs.

        Unsupported: ONYX is single-threaded, so thread queries are a stub.
        """
        self._require_connected()
        raise UnsupportedError(
            "thread queries are unsupported on this single-threaded target"
        )

    async def process_info(self) -> dict[str, str]:
        """Query target process information.

        Unsupported: ONYX is single-threaded, so process queries are a stub.
        """
        self._require_connected()
        raise UnsupportedError(
            "process queries are unsupported on this single-threaded target"
        )

    async def _wait_for_run_done(self) -> bool:
        """Wait for the active resume request, bounded by the session timeout."""
        try:
            await asyncio.wait_for(self._run_done.wait(), timeout=self.remote.timeout)
        except TimeoutError:
            return False
        return True

    async def pause(self) -> StopReply | None:
        """Interrupt a running target and return the stop consumed by continue/step."""
        self._require_connected()
        if self.state is not TargetState.RUNNING:
            return self.stop_reply
        try:
            await self.remote.interrupt()
        except RemoteError as exc:
            raise TargetError(f"cannot interrupt target: {exc}") from exc
        if not await self._wait_for_run_done():
            # Closing the transport wakes the pending continue request instead
            # of leaving both the debugger and the controller task wedged.
            await self.remote.close()
            raise TargetError("timed out waiting for target to stop after interrupt")
        return self.stop_reply

    async def detach(self) -> None:
        """Remove active breakpoints, send ``D`` when possible, and close transport."""
        if self.state is TargetState.DETACHED:
            return
        try:
            if self.state is TargetState.RUNNING:
                try:
                    await self.remote.interrupt()
                    await self._wait_for_run_done()
                except RemoteError:
                    pass
            if self.state is TargetState.STOPPED:
                for address in tuple(self._breakpoints):
                    try:
                        await self.remove_breakpoint(address)
                    except TargetError:
                        # Still close after a dropped peer; the target's actual
                        # disconnect cleanup is outside this host session.
                        self._breakpoints.pop(address, None)
                for watchpoint in tuple(self._watchpoints.values()):
                    try:
                        await self.remove_watchpoint(
                            watchpoint.address, watchpoint.kind
                        )
                    except TargetError:
                        self._watchpoints.pop(
                            (watchpoint.address, watchpoint.kind), None
                        )
                try:
                    await self._request_ok(b"D")
                except TargetError:
                    pass
        finally:
            await self.remote.close()
            self.state = TargetState.DETACHED
