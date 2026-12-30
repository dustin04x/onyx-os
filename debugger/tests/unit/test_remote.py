from __future__ import annotations

import asyncio

import pytest
from baremetal_onyx import remote as remote_module
from baremetal_onyx.remote import RemoteError, RemoteSession
from baremetal_onyx.rsp import decode_packet, encode_packet


async def _read_packet(reader: asyncio.StreamReader) -> bytes:
    assert await reader.readexactly(1) == b"$"
    body = bytearray()
    while True:
        byte = await reader.readexactly(1)
        if byte == b"#":
            checksum_bytes = await reader.readexactly(2)
            return b"$" + bytes(body) + b"#" + checksum_bytes
        body.extend(byte)


@pytest.mark.asyncio
async def test_request_handles_ack_fragmented_reply_and_sends_packet_ack() -> None:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        packet = await _read_packet(reader)
        assert decode_packet(packet) == b"qSupported"
        writer.write(b"+")
        writer.write(encode_packet(b"PacketSize=100")[:3])
        await writer.drain()
        await asyncio.sleep(0)
        writer.write(encode_packet(b"PacketSize=100")[3:])
        await writer.drain()
        assert await reader.readexactly(1) == b"+"
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        try:
            assert await remote.request(b"qSupported") == b"PacketSize=100"
        finally:
            await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_request_rejects_nack_without_blind_retries() -> None:
    received = 0

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal received
        await _read_packet(reader)
        received += 1
        writer.write(b"-")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        with pytest.raises(RemoteError, match="negative acknowledgment"):
            await remote.request(b"qSupported")
        assert received == 1
        # A NACK leaves the session at an unknown frame boundary; it must be
        # closed instead of being reused.
        with pytest.raises(RemoteError, match="closed"):
            await remote.request(b"qSupported")
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_malformed_response_closes_session_and_refuses_reuse() -> None:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _read_packet(reader)
        writer.write(b"+$bad#00")
        await writer.drain()
        await asyncio.sleep(1)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        with pytest.raises(RemoteError, match="invalid RSP response"):
            await remote.request(b"?")
        with pytest.raises(RemoteError, match="closed"):
            await remote.request(b"?")
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_interrupt_sends_raw_ctrl_c_while_request_is_waiting() -> None:
    interrupted = asyncio.Event()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        packet = await _read_packet(reader)
        assert decode_packet(packet) == b"c"
        writer.write(b"+")
        await writer.drain()
        assert await reader.readexactly(1) == b"\x03"
        interrupted.set()
        writer.write(encode_packet(b"T02thread:1;"))
        await writer.drain()
        assert await reader.readexactly(1) == b"+"
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        waiting = asyncio.create_task(remote.request(b"c", timeout=None))
        await asyncio.sleep(0)
        await remote.interrupt()
        assert await waiting == b"T02thread:1;"
        assert interrupted.is_set()
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_disconnect_and_timeout_are_reported() -> None:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _read_packet(reader)
        writer.write(b"+")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        with pytest.raises(RemoteError, match="disconnected"):
            await remote.request(b"?")
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()

    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _read_packet(reader)
        await reader.read()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        with pytest.raises(RemoteError, match="timed out"):
            await remote.request(b"?", timeout=0.01)
        with pytest.raises(RemoteError, match="closed"):
            await remote.request(b"?")
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_connect_validates_host_and_port() -> None:
    with pytest.raises(RemoteError, match="invalid target host"):
        await RemoteSession.connect("", 1234)
    with pytest.raises(RemoteError, match="invalid target host"):
        await RemoteSession.connect(123, 1234)
    for port in (0, 65536, True, "1234"):
        with pytest.raises(RemoteError, match="invalid target port"):
            await RemoteSession.connect("127.0.0.1", port)


@pytest.mark.asyncio
async def test_connect_refused_is_wrapped() -> None:
    probe = await asyncio.start_server(lambda _r, _w: None, "127.0.0.1", 0)
    port = probe.sockets[0].getsockname()[1]
    probe.close()
    await probe.wait_closed()
    with pytest.raises(RemoteError, match="cannot connect"):
        await RemoteSession.connect("127.0.0.1", port, timeout=0.5)


@pytest.mark.asyncio
async def test_packet_without_ack_and_leading_ack_bytes_are_accepted() -> None:
    async def serve_no_ack(reader, writer) -> None:  # type: ignore[no-untyped-def]
        await _read_packet(reader)
        writer.write(encode_packet(b"direct"))
        await writer.drain()
        assert await reader.readexactly(1) == b"+"
        writer.close()

    server = await asyncio.start_server(serve_no_ack, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        try:
            assert await remote.request(b"?") == b"direct"
        finally:
            await remote.close()
    finally:
        server.close()
        await server.wait_closed()

    async def serve_extra_ack(reader, writer) -> None:  # type: ignore[no-untyped-def]
        await _read_packet(reader)
        writer.write(b"++" + encode_packet(b"ok"))
        await writer.drain()
        assert await reader.readexactly(1) == b"+"
        writer.close()

    server = await asyncio.start_server(serve_extra_ack, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        try:
            assert await remote.request(b"?") == b"ok"
        finally:
            await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_unexpected_stream_byte_and_empty_command_are_rejected() -> None:
    async def serve(reader, writer) -> None:  # type: ignore[no-untyped-def]
        await _read_packet(reader)
        writer.write(b"+X")
        await writer.drain()
        await asyncio.sleep(1)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        with pytest.raises(ValueError, match="must not be empty"):
            await remote.request(b"")
        with pytest.raises(RemoteError, match="unexpected RSP stream byte"):
            await remote.request(b"?")
        with pytest.raises(RemoteError, match="closed"):
            await remote.request(b"?")
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_oversized_packet_is_rejected_and_session_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(remote_module, "MAX_PACKET_BYTES", 8)

    async def serve(reader, writer) -> None:  # type: ignore[no-untyped-def]
        await _read_packet(reader)
        writer.write(b"+$" + b"a" * 32)
        await writer.drain()
        await asyncio.sleep(1)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        with pytest.raises(RemoteError, match="exceeds"):
            await remote.request(b"?")
        with pytest.raises(RemoteError, match="closed"):
            await remote.request(b"?")
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_request_rejects_oversized_outbound_packet_before_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(remote_module, "MAX_PACKET_BYTES", 8)
    received = asyncio.Event()

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        data = await reader.read(64)
        if data:
            received.set()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        try:
            with pytest.raises(ValueError, match="outbound RSP packet exceeds"):
                await remote.request(b"12345")
            assert not remote._closed
            assert not received.is_set()
        finally:
            await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_packet_first_response_uses_one_total_timeout() -> None:
    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _read_packet(reader)
        writer.write(b"$")
        await writer.drain()
        try:
            for byte in encode_packet(b"OK")[1:]:
                await asyncio.sleep(0.03)
                writer.write(bytes([byte]))
                await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=0.05)
        with pytest.raises(RemoteError, match="timed out"):
            await remote.request(b"qSupported")
        assert remote._closed
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_interrupt_and_request_after_close_fail_cleanly() -> None:
    async def serve(reader, writer) -> None:  # type: ignore[no-untyped-def]
        await _read_packet(reader)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        remote = await RemoteSession.connect("127.0.0.1", port, timeout=1)
        await remote.close()
        with pytest.raises(RemoteError, match="closed"):
            await remote.interrupt()
        with pytest.raises(RemoteError, match="closed"):
            await remote.request(b"?")
        await remote.close()
    finally:
        server.close()
        await server.wait_closed()
