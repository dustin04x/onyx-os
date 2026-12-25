"""Pure helpers for the GDB Remote Serial Protocol (RSP)."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from collections.abc import Mapping
import re


class RSPError(ValueError):
    """Malformed or unsupported RSP data."""


def checksum(data: bytes | bytearray | memoryview) -> int:
    """Return the RSP 8-bit additive checksum of the wire payload."""
    return sum(bytes(data)) & 0xFF


def _escape(payload: bytes) -> bytes:
    escaped = bytearray()
    for byte in payload:
        if byte in (ord("$"), ord("#"), ord("}"), ord("*")):
            escaped.extend((ord("}"), byte ^ 0x20))
        else:
            escaped.append(byte)
    return bytes(escaped)


def _unescape(payload: bytes) -> bytes:
    output = bytearray()
    index = 0
    while index < len(payload):
        byte = payload[index]
        if byte == ord("}"):
            index += 1
            if index >= len(payload):
                raise RSPError("packet ends with incomplete escape")
            output.append(payload[index] ^ 0x20)
        else:
            output.append(byte)
        index += 1
    return bytes(output)


def encode_packet(payload: bytes | bytearray | memoryview | str) -> bytes:
    """Encode a payload as ``$escaped#checksum``."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    wire_payload = _escape(bytes(payload))
    return b"$" + wire_payload + b"#" + f"{checksum(wire_payload):02x}".encode("ascii")


def decode_packet(packet: bytes | bytearray | memoryview) -> bytes:
    """Validate and decode exactly one complete RSP packet."""
    raw = bytes(packet)
    if len(raw) < 4 or raw[0:1] != b"$" or raw[-3:-2] != b"#":
        raise RSPError("malformed RSP packet framing")
    encoded, supplied = raw[1:-3], raw[-2:]
    if not re.fullmatch(rb"[0-9a-fA-F]{2}", supplied):
        raise RSPError("malformed RSP packet checksum")
    if checksum(encoded) != int(supplied, 16):
        raise RSPError("RSP packet checksum mismatch")
    return _unescape(encoded)


def encode_hex(data: bytes | bytearray | memoryview) -> bytes:
    """Encode bytes as lower-case hexadecimal ASCII."""
    return bytes(data).hex().encode("ascii")


def decode_hex(data: bytes | str) -> bytes:
    """Decode an even-length hexadecimal byte string."""
    try:
        raw = data.encode("ascii") if isinstance(data, str) else bytes(data)
        if len(raw) % 2:
            raise ValueError("odd-length hex data")
        if not re.fullmatch(rb"[0-9a-fA-F]*", raw):
            raise ValueError("non-hexadecimal character")
        return bytes.fromhex(raw.decode("ascii"))
    except (UnicodeEncodeError, UnicodeDecodeError, ValueError) as exc:
        raise RSPError(f"invalid hexadecimal data: {exc}") from exc


@dataclass(frozen=True)
class StopReply:
    """Parsed stop or exit response from a target."""

    signal: int | None
    reason: str
    thread: str | None = None
    fields: Mapping[str, str] = field(default_factory=dict)
    exit_code: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))


def parse_stop_reply(payload: bytes | str) -> StopReply:
    """Parse RSP ``T``, ``S``, ``W`` and ``X`` stop/exit replies."""
    raw = payload.encode("ascii") if isinstance(payload, str) else bytes(payload)
    if len(raw) < 3:
        raise RSPError("malformed stop reply")
    kind = raw[:1]
    try:
        value = int(raw[1:3], 16)
    except ValueError as exc:
        raise RSPError("malformed stop reply value") from exc
    if kind in (b"T", b"S"):
        fields: dict[str, str] = {}
        thread: str | None = None
        if kind == b"T":
            tail = raw[3:]
            for item in tail.split(b";"):
                if not item:
                    continue
                if b":" not in item:
                    raise RSPError("malformed stop-reply field")
                key_bytes, value_bytes = item.split(b":", 1)
                try:
                    key = key_bytes.decode("ascii")
                    field_value = value_bytes.decode("ascii")
                except UnicodeDecodeError as exc:
                    raise RSPError("non-ASCII stop-reply field") from exc
                if not key:
                    raise RSPError("empty stop-reply field name")
                fields[key] = field_value
                if key == "thread":
                    thread = field_value
        return StopReply(signal=value, reason="signal", thread=thread, fields=fields)
    if kind == b"W":
        return StopReply(signal=None, reason="exited", exit_code=value)
    if kind == b"X":
        return StopReply(signal=value, reason="exited")
    raise RSPError(f"unsupported stop reply type: {kind!r}")
