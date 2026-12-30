"""Property tests for the pure RSP packet helpers."""

from __future__ import annotations

import pytest
from baremetal_onyx.rsp import (
    RSPError,
    StopReply,
    checksum,
    decode_hex,
    decode_packet,
    encode_hex,
    encode_packet,
    parse_stop_reply,
)
from hypothesis import given
from hypothesis import strategies as st

pytestmark = [pytest.mark.property, pytest.mark.fuzz]

HEX_DIGITS = b"0123456789abcdef"


@given(st.binary(max_size=64))
def test_encode_packet_decode_packet_round_trip(payload: bytes) -> None:
    packet = encode_packet(payload)

    assert packet[:1] == b"$"
    assert packet[-3:-2] == b"#"
    assert packet[-2:] == f"{checksum(packet[1:-3]):02x}".encode("ascii")
    assert decode_packet(packet) == payload


@given(st.text(max_size=32))
def test_encode_packet_accepts_utf8_text_and_decodes_back(payload: str) -> None:
    packet = encode_packet(payload)

    assert decode_packet(packet) == payload.encode("utf-8")


@given(st.binary(max_size=64))
def test_decode_packet_is_total_over_arbitrary_bytes(raw: bytes) -> None:
    try:
        decoded = decode_packet(raw)
    except RSPError:
        return

    assert raw[:1] == b"$"
    assert raw[-3:-2] == b"#"
    assert decode_packet(encode_packet(decoded)) == decoded


@st.composite
def corrupted_packets(draw: st.DrawFn) -> bytes:
    packet = encode_packet(draw(st.binary(max_size=32)))
    position = draw(st.integers(min_value=0, max_value=1))
    checksum_bytes = bytearray(packet[-2:])
    alternatives = [digit for digit in HEX_DIGITS if digit != checksum_bytes[position]]
    checksum_bytes[position] = int(draw(st.sampled_from(alternatives)))
    return bytes(packet[:-2] + bytes(checksum_bytes))


@given(corrupted_packets())
def test_decode_packet_rejects_corrupted_checksum(packet: bytes) -> None:
    with pytest.raises(RSPError, match="checksum mismatch"):
        decode_packet(packet)


@given(st.binary(max_size=64))
def test_hex_round_trip_both_cases(data: bytes) -> None:
    encoded = encode_hex(data)

    assert len(encoded) == 2 * len(data)
    assert decode_hex(encoded) == data
    assert decode_hex(encoded.upper()) == data


@given(st.binary(max_size=64))
def test_decode_hex_fails_closed_on_arbitrary_bytes(raw: bytes) -> None:
    try:
        decoded = decode_hex(raw)
    except RSPError:
        return

    assert len(raw) % 2 == 0
    assert encode_hex(decoded) == raw.lower()


@given(
    st.integers(min_value=0, max_value=0xFF),
    st.dictionaries(
        keys=st.from_regex(r"[a-zA-Z][a-zA-Z0-9]{0,7}", fullmatch=True),
        values=st.from_regex(r"[a-zA-Z0-9]{1,8}", fullmatch=True),
        max_size=4,
    ),
)
def test_parse_stop_reply_signal_variants_round_trip(
    signal: int, extra_fields: dict[str, str]
) -> None:
    tail = "".join(f"{key}:{value};" for key, value in extra_fields.items())
    payload = f"T{signal:02x}{tail}".encode("ascii")

    reply = parse_stop_reply(payload)

    expected_fields = dict(extra_fields)
    if query_thread := expected_fields.get("thread"):
        expected_thread = query_thread
    else:
        expected_thread = None
    assert reply == StopReply(
        signal=signal,
        reason="signal",
        thread=expected_thread,
        fields=expected_fields,
    )


@given(st.integers(min_value=0, max_value=0xFF))
def test_parse_stop_reply_single_letter_forms(value: int) -> None:
    signal_reply = parse_stop_reply(f"S{value:02x}".encode("ascii"))
    assert signal_reply == StopReply(signal=value, reason="signal")

    exit_reply = parse_stop_reply(f"W{value:02x}".encode("ascii"))
    assert exit_reply == StopReply(signal=None, reason="exited", exit_code=value)

    term_reply = parse_stop_reply(f"X{value:02x}".encode("ascii"))
    assert term_reply == StopReply(signal=value, reason="terminated")


@given(st.binary(max_size=24))
def test_parse_stop_reply_fails_closed(raw: bytes) -> None:
    try:
        reply = parse_stop_reply(raw)
    except RSPError:
        return

    assert reply.reason in ("signal", "exited", "terminated")
    assert reply.signal is None or isinstance(reply.signal, int)
