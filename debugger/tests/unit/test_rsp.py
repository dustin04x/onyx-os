from __future__ import annotations

import pytest
from baremetal_onyx.rsp import (
    RSPError,
    StopReason,
    StopReasonKind,
    StopReply,
    checksum,
    classify_stop_reply,
    decode_hex,
    decode_packet,
    encode_hex,
    encode_packet,
    parse_stop_reply,
)


def test_packet_round_trip_escapes_reserved_bytes_and_checks_escaped_checksum() -> None:
    payload = b"$#}*\x00\xff"
    packet = encode_packet(payload)

    assert packet.startswith(b"$") and packet.endswith(
        b"#" + f"{checksum(packet[1:packet.index(b'#')]):02x}".encode()
    )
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
        (
            b"T05thread:1;core:0;",
            StopReply(signal=5, reason="signal", thread="1", fields={"thread": "1", "core": "0"}),
        ),
        (b"S02", StopReply(signal=2, reason="signal", thread=None, fields={})),
        (b"W00", StopReply(signal=None, reason="exited", exit_code=0)),
        (b"X0b", StopReply(signal=11, reason="terminated")),
    ],
)
def test_parse_stop_reply(payload: bytes, expected: StopReply) -> None:
    assert parse_stop_reply(payload) == expected


def test_parse_stop_reply_rejects_unknown_or_malformed_reply() -> None:
    for payload in (b"", b"OK", b"Txx", b"W0"):
        with pytest.raises(RSPError):
            parse_stop_reply(payload)


def test_classify_stop_reply_maps_signal_and_paused() -> None:
    signal_stop = classify_stop_reply(parse_stop_reply(b"T05thread:1;"))
    assert signal_stop.kind is StopReasonKind.SIGNAL
    assert signal_stop.signal == 5
    assert signal_stop.thread == "1"
    assert signal_stop.address is None

    paused = classify_stop_reply(parse_stop_reply(b"T02thread:7;"))
    assert paused.kind is StopReasonKind.PAUSED
    assert paused.signal == 2
    assert paused.thread == "7"


def test_classify_stop_reply_maps_watchpoint_fields_with_address() -> None:
    for field, kind in (
        ("watch", StopReasonKind.WATCHPOINT),
        ("rwatch", StopReasonKind.RWATCHPOINT),
        ("awatch", StopReasonKind.AWATCHPOINT),
    ):
        reply = parse_stop_reply(f"T05thread:1;{field}:1ff;".encode())
        reason = classify_stop_reply(reply)
        assert reason.kind is kind
        assert reason.address == 0x1FF
        assert reason.fields[field] == "1ff"


def test_classify_stop_reply_maps_exit_and_terminated() -> None:
    exited = classify_stop_reply(parse_stop_reply(b"W05"))
    assert exited.kind is StopReasonKind.EXITED
    assert exited.exit_code == 5
    assert exited.signal is None

    # ``X`` means the target terminated (e.g. due to a signal), not cleanly
    # exited.
    terminated_by_signal = classify_stop_reply(parse_stop_reply(b"X06"))
    assert terminated_by_signal.kind is StopReasonKind.TERMINATED
    assert terminated_by_signal.signal == 6
    assert terminated_by_signal.exit_code is None

    terminated = classify_stop_reply(
        StopReply(signal=6, reason="terminated", thread="1", fields={})
    )
    assert terminated.kind is StopReasonKind.TERMINATED
    assert terminated.signal == 6
    assert terminated.exit_code is None


def test_classify_stop_reply_maps_breakpoint() -> None:
    reply = parse_stop_reply(b"T05thread:1;swbreak:1ff;")
    reason = classify_stop_reply(reply)
    assert reason.kind is StopReasonKind.BREAKPOINT
    assert reason.signal == 5
    assert reason.thread == "1"
    assert reason.address == 0x1FF

    # An explicit breakpoint reason classifies even without the swbreak field.
    explicit = classify_stop_reply(StopReply(signal=5, reason="breakpoint", thread="1", fields={}))
    assert explicit.kind is StopReasonKind.BREAKPOINT

    # Negative or malformed hex addresses are rejected, never made negative.
    bad = classify_stop_reply(parse_stop_reply(b"T05swbreak:-1;"))
    assert bad.kind is StopReasonKind.BREAKPOINT
    assert bad.address is None
    garbage = classify_stop_reply(parse_stop_reply(b"T05swbreak:zzz;"))
    assert garbage.address is None


def test_stop_reason_is_frozen_and_equality_works() -> None:
    first = StopReason(StopReasonKind.BREAKPOINT, address=0x1000)
    second = StopReason(StopReasonKind.BREAKPOINT, address=0x1000)
    assert first == second
    assert first.kind.value == "breakpoint"
    assert first.fields == {}
    with pytest.raises(AttributeError):
        first.kind = StopReasonKind.SIGNAL  # type: ignore[misc]
