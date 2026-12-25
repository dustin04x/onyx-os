from __future__ import annotations

import pytest

from ironcore_debugger.rsp import (
    RSPError,
    StopReply,
    checksum,
    decode_packet,
    decode_hex,
    encode_packet,
    encode_hex,
    parse_stop_reply,
)


def test_packet_round_trip_escapes_reserved_bytes_and_checks_escaped_checksum() -> None:
    payload = b"$#}*\x00\xff"
    packet = encode_packet(payload)

    assert packet.startswith(b"$") and packet.endswith(b"#" + f"{checksum(packet[1:packet.index(b'#')]):02x}".encode())
    assert decode_packet(packet) == payload


@pytest.mark.parametrize("packet", [b"", b"+", b"$abc#00", b"$x#zz", b"$a#00junk"])
def test_decode_packet_rejects_malformed_or_bad_checksum(packet: bytes) -> None:
    with pytest.raises(RSPError):
        decode_packet(packet)


def test_hex_helpers_round_trip_and_reject_bad_input() -> None:
    assert encode_hex(b"\x00\xff") == b"00ff"
    assert decode_hex(b"00FF") == b"\x00\xff"
    with pytest.raises(RSPError):
        decode_hex(b"0xz")
    with pytest.raises(RSPError):
        decode_hex(b"f")
    with pytest.raises(RSPError):
        decode_hex(b"00  11")


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"T05thread:1;core:0;", StopReply(signal=5, reason="signal", thread="1", fields={"thread": "1", "core": "0"})),
        (b"S02", StopReply(signal=2, reason="signal", thread=None, fields={})),
        (b"W00", StopReply(signal=None, reason="exited", exit_code=0)),
        (b"X0b", StopReply(signal=11, reason="exited")),
    ],
)
def test_parse_stop_reply(payload: bytes, expected: StopReply) -> None:
    assert parse_stop_reply(payload) == expected


def test_parse_stop_reply_rejects_unknown_or_malformed_reply() -> None:
    for payload in (b"", b"OK", b"Txx", b"W0"):
        with pytest.raises(RSPError):
            parse_stop_reply(payload)
