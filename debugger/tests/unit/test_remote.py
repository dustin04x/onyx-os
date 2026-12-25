from __future__ import annotations

import asyncio

import pytest

from ironcore_debugger.remote import RemoteError, RemoteSession
from ironcore_debugger.rsp import decode_packet, encode_packet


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
        writer.write(encode_packet(b"PacketSize=100" )[:3])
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
