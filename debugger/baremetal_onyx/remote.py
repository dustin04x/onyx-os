"""Async TCP transport for a single GDB Remote Serial Protocol session."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from .rsp import RSPError, decode_packet, encode_packet


class RemoteError(ConnectionError):
    """Transport, timeout, or peer-protocol failure."""


_DEFAULT_TIMEOUT = object()
MAX_PACKET_BYTES = 1 << 20


class RemoteSession:
    """Serialized request/reply transport with an out-of-band interrupt path."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        timeout: float = 3.0,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self.timeout = timeout
        self._request_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._closed = False

    @classmethod
    async def connect(
        cls,
        host: str,
        port: int,
        *,
        timeout: float = 3.0,
    ) -> "RemoteSession":
        """Open a TCP connection, failing clearly when connect times out."""
        if not isinstance(host, str) or not host:
            raise RemoteError("invalid target host")
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise RemoteError(f"invalid target port: {port!r}")
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=timeout
            )
        except asyncio.TimeoutError as exc:
            raise RemoteError(f"connection timed out connecting to {host}:{port}") from exc
        except (OSError, ValueError, OverflowError) as exc:
            raise RemoteError(f"cannot connect to {host}:{port}: {exc}") from exc
        return cls(reader, writer, timeout=timeout)

    async def _read_byte(self) -> bytes:
        try:
            data = await self._reader.readexactly(1)
        except asyncio.IncompleteReadError as exc:
            raise RemoteError("target disconnected while reading RSP response") from exc
        except OSError as exc:
            raise RemoteError(f"RSP read failed: {exc}") from exc
        return data

    async def _read_packet(self) -> bytes:
        while True:
            first = await self._read_byte()
            if first == b"$":
                break
            if first == b"+":
                # A peer ACK can be received before its response packet.
                continue
            if first == b"-":
                raise RemoteError("target sent negative acknowledgment")
            # Ignore asynchronous console/notification data only when framed as
            # a packet; an unknown raw byte is a protocol error, not a retry.
            if first != b"$":
                raise RemoteError(f"unexpected RSP stream byte: {first!r}")

        packet = bytearray(b"$")
        while True:
            byte = await self._read_byte()
            if len(packet) + 1 > MAX_PACKET_BYTES:
                raise RemoteError(
                    f"RSP packet exceeds {MAX_PACKET_BYTES} byte limit"
                )
            packet.extend(byte)
            if byte == b"#":
                packet.extend(await self._read_byte())
                packet.extend(await self._read_byte())
                break
        try:
            payload = decode_packet(packet)
        except RSPError as exc:
            raise RemoteError(f"invalid RSP response: {exc}") from exc
        await self._write(b"+")
        return payload

    async def _mark_closed(self) -> None:
        """Close the transport and remember that this session is unusable."""
        self._closed = True
        self._writer.close()
        with suppress(Exception):
            await self._writer.wait_closed()

    async def _write(self, data: bytes) -> None:
        if self._closed:
            raise RemoteError("RSP session is closed")
        try:
            async with self._write_lock:
                self._writer.write(data)
                await self._writer.drain()
        except (ConnectionError, OSError) as exc:
            raise RemoteError(f"RSP write failed: {exc}") from exc

    async def request(
        self,
        command: bytes | bytearray | memoryview | str,
        *,
        timeout: float | None | object = _DEFAULT_TIMEOUT,
    ) -> bytes:
        """Send one request; explicit ``None`` disables the response timeout."""
        payload = command.encode("ascii") if isinstance(command, str) else bytes(command)
        if not payload:
            raise ValueError("RSP command must not be empty")
        effective_timeout = self.timeout if timeout is _DEFAULT_TIMEOUT else timeout
        async with self._request_lock:
            if self._closed:
                raise RemoteError("RSP session is closed")
            try:
                await self._write(encode_packet(payload))
                ack = await self._read_byte() if effective_timeout is None else await asyncio.wait_for(self._read_byte(), effective_timeout)
                if ack == b"-":
                    raise RemoteError("target sent negative acknowledgment")
                if ack not in (b"+", b"$"):
                    raise RemoteError(f"unexpected RSP acknowledgment: {ack!r}")
                if ack == b"$":
                    # Packet arrived without an explicit ACK; finish framing and
                    # validate it without losing the first byte.
                    packet = bytearray(b"$")
                    while True:
                        byte = await self._read_byte() if effective_timeout is None else await asyncio.wait_for(self._read_byte(), effective_timeout)
                        if len(packet) + 1 > MAX_PACKET_BYTES:
                            raise RemoteError(
                                f"RSP packet exceeds {MAX_PACKET_BYTES} byte limit"
                            )
                        packet.extend(byte)
                        if byte == b"#":
                            packet.extend(await self._read_byte() if effective_timeout is None else await asyncio.wait_for(self._read_byte(), effective_timeout))
                            packet.extend(await self._read_byte() if effective_timeout is None else await asyncio.wait_for(self._read_byte(), effective_timeout))
                            break
                    try:
                        response = decode_packet(packet)
                    except RSPError as exc:
                        raise RemoteError(f"invalid RSP response: {exc}") from exc
                    await self._write(b"+")
                    return response
                if effective_timeout is None:
                    return await self._read_packet()
                return await asyncio.wait_for(self._read_packet(), effective_timeout)
            except asyncio.TimeoutError as exc:
                # A partially consumed frame cannot be safely resynchronized;
                # fail closed instead of letting the next request misread it.
                await self._mark_closed()
                raise RemoteError("RSP request timed out; session closed") from exc
            except RemoteError:
                # Any framing, checksum, NACK, or stream error leaves the
                # session at an unknown packet boundary; close it so later
                # requests cannot misread stale bytes as a fresh reply.
                await self._mark_closed()
                raise
            except (asyncio.IncompleteReadError, OSError) as exc:
                await self._mark_closed()
                raise RemoteError(f"RSP request failed: {exc}") from exc

    async def interrupt(self) -> None:
        """Send the unframed Ctrl-C interrupt without waiting for a stop reply."""
        try:
            await self._write(b"\x03")
        except RemoteError:
            await self._mark_closed()
            raise

    async def close(self) -> None:
        """Close the TCP stream idempotently."""
        if self._closed:
            return
        await self._mark_closed()

    async def __aenter__(self) -> "RemoteSession":
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()
