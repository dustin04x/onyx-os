"""Target-description XML parsing and ``g`` packet register decoding."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
import re
from typing import Callable
import xml.etree.ElementTree as ET

from .rsp import RSPError, decode_hex


class RegisterError(ValueError):
    """Invalid target description or register data."""


@dataclass(frozen=True)
class RegisterSpec:
    """One register in target XML order, with byte offset in the ``g`` blob."""

    name: str
    bitsize: int
    offset: int

    def __post_init__(self) -> None:
        if not self.name:
            raise RegisterError("register name must not be empty")
        if self.bitsize <= 0 or self.bitsize % 8:
            raise RegisterError(f"register {self.name} bitsize must be a positive multiple of 8")
        if self.offset < 0:
            raise RegisterError(f"register {self.name} offset must not be negative")

    @property
    def byte_size(self) -> int:
        return self.bitsize // 8


@dataclass(frozen=True)
class RegisterLayout:
    """Ordered register definitions from the target's XML description."""

    registers: tuple[RegisterSpec, ...]

    def __post_init__(self) -> None:
        expected_offset = 0
        names: set[str] = set()
        for register in self.registers:
            if register.name in names:
                raise RegisterError(f"duplicate register name: {register.name}")
            if register.offset != expected_offset:
                raise RegisterError("register offsets must be contiguous in XML order")
            names.add(register.name)
            expected_offset += register.byte_size
        if not self.registers:
            raise RegisterError("register layout must not be empty")

    @property
    def byte_size(self) -> int:
        return sum(register.byte_size for register in self.registers)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(register.name for register in self.registers)

    def spec(self, name: str) -> RegisterSpec:
        """Return the register specification for ``name`` or raise RegisterError."""
        for register in self.registers:
            if register.name == name:
                return register
        raise RegisterError(f"target register layout has no register: {name}")

    def index_of(self, name: str) -> int:
        """Return the register number used by RSP ``P`` packets (XML order)."""
        for index, register in enumerate(self.registers):
            if register.name == name:
                return index
        raise RegisterError(f"target register layout has no register: {name}")


class RegisterSet(Mapping[str, int]):
    """Immutable register name/value mapping decoded from a target ``g`` reply."""

    def __init__(self, values: Mapping[str, int]) -> None:
        self._values = MappingProxyType(dict(values))

    def __getitem__(self, name: str) -> int:
        return self._values[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __getattr__(self, name: str) -> int:
        try:
            return self._values[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    @property
    def rip(self) -> int:
        """The real ``rip`` value, or a clear error if target XML omits it."""
        try:
            return self._values["rip"]
        except KeyError as exc:
            raise RegisterError("target register set has no rip register") from exc

    def as_dict(self) -> dict[str, int]:
        return dict(self._values)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


# The GDB remote protocol treats ``xi:include`` as a literal element name, and
# QEMU's target.xml omits the namespace declaration. ElementTree rejects
# unbound prefixes, so bind the conventional XInclude namespace on the root
# element before parsing when the document uses ``xi:`` without declaring it.
_ROOT_TAG = re.compile(rb"<(?![?!])[A-Za-z_]")


def _normalize_target_xml(raw: bytes) -> bytes:
    if b"xi:" not in raw or b"xmlns:xi" in raw:
        return raw
    match = _ROOT_TAG.search(raw)
    if match is None:
        return raw
    end = raw.find(b">", match.start())
    if end == -1:
        return raw
    insert_at = end - 1 if raw[end - 1 : end] == b"/" else end
    return (
        raw[:insert_at]
        + b' xmlns:xi="http://www.w3.org/2001/XInclude"'
        + raw[insert_at:]
    )


_PREDEFINED_ENTITY = re.compile(rb"&(amp|lt|gt|quot|apos);")


def _reject_dtd(raw: bytes | str) -> None:
    """Reject target XML entity declarations and non-predefined references.

    QEMU advertises a local GDB target DTD, so a DOCTYPE itself is compatible
    and is not expanded by ElementTree. ENTITY declarations and custom entity
    references, however, are rejected before parsing. The five standard XML
    predefined entities are allowed so ordinary escaped text is not rejected.
    """
    lowered = raw.lower() if isinstance(raw, bytes) else raw.lower().encode("utf-8")
    if b"<!entity" in lowered:
        raise RegisterError("target XML contains forbidden ENTITY declaration or reference")
    remaining = _PREDEFINED_ENTITY.sub(b"", lowered)
    if b"&" in remaining:
        raise RegisterError("target XML contains forbidden ENTITY declaration or reference")


def parse_target_xml(
    xml: bytes | str,
    *,
    include_loader: Callable[[str], bytes | str | None] | None = None,
    max_bytes: int = 1 << 20,
    max_depth: int = 16,
    max_element_depth: int = 128,
) -> RegisterLayout:
    """Parse target XML and recursively inline xi:include resources.

    The optional loader must return the actual requested XML bytes; absent or
    unavailable includes are errors and never silently omitted.
    """
    if max_bytes <= 0 or max_depth < 0 or max_element_depth <= 0:
        raise ValueError(
            "XML limits must be positive (max_depth may be zero)"
        )
    if not isinstance(xml, (bytes, str)):
        raise RegisterError(
            "invalid target XML input: expected bytes or str, "
            f"got {type(xml).__name__}"
        )
    total = 0
    specs: list[RegisterSpec] = []
    names: set[str] = set()
    active: set[str] = set()
    offset = 0

    def visit(document: bytes | str, source: str, depth: int) -> None:
        nonlocal total, offset
        raw = document.encode("utf-8") if isinstance(document, str) else bytes(document)
        total += len(raw)
        if total > max_bytes:
            raise RegisterError(f"target XML exceeds {max_bytes} byte limit")
        if depth > max_depth:
            raise RegisterError(f"target XML include depth exceeds {max_depth}")
        _reject_dtd(raw)
        try:
            root = ET.fromstring(_normalize_target_xml(raw))
        except (ET.ParseError, ValueError) as exc:
            raise RegisterError(f"invalid target XML in {source}: {exc}") from exc

        def walk(element: ET.Element, element_depth: int) -> None:
            nonlocal offset
            for child in list(element):
                child_depth = element_depth + 1
                if child_depth > max_element_depth:
                    raise RegisterError(
                        f"target XML element depth exceeds {max_element_depth}"
                    )
                local = _local_name(child.tag)
                if local == "include":
                    href = child.attrib.get("href")
                    if not href:
                        raise RegisterError(f"target XML include in {source} has no href")
                    if include_loader is None:
                        raise RegisterError(f"target XML include not resolved: {href}")
                    if href in active:
                        raise RegisterError(f"target XML include cycle: {href}")
                    included = include_loader(href)
                    if included is None:
                        raise RegisterError(f"target XML include not found: {href}")
                    active.add(href)
                    try:
                        visit(included, href, depth + 1)
                    finally:
                        active.remove(href)
                elif local == "reg":
                    name = child.attrib.get("name", "")
                    try:
                        bitsize = int(child.attrib["bitsize"], 10)
                    except (KeyError, ValueError) as exc:
                        raise RegisterError(f"register {name or '<unnamed>'} has invalid bitsize") from exc
                    if name in names:
                        raise RegisterError(f"duplicate register name: {name}")
                    spec = RegisterSpec(name, bitsize, offset)
                    specs.append(spec)
                    names.add(name)
                    offset += spec.byte_size
                else:
                    walk(child, child_depth)

        walk(root, 0)

    try:
        visit(xml, "target.xml", 0)
    except RegisterError:
        raise
    except (TypeError, UnicodeError) as exc:
        raise RegisterError(f"invalid target XML input: {exc}") from exc
    if not specs:
        raise RegisterError("target XML contains no registers")
    return RegisterLayout(tuple(specs))


def decode_registers(layout: RegisterLayout, blob: bytes | str) -> RegisterSet:
    """Decode the target's ``g`` reply using its XML order (little-endian x86)."""
    if isinstance(blob, str):
        try:
            raw = decode_hex(blob)
        except RSPError as exc:
            raise RegisterError(f"invalid g-packet hex data: {exc}") from exc
    else:
        # The decoder consumes raw bytes. The target transport converts the RSP
        # ASCII-hex response explicitly before passing it here.
        raw = bytes(blob)
    if len(raw) != layout.byte_size:
        raise RegisterError(
            f"g-packet length mismatch: expected {layout.byte_size} bytes, got {len(raw)}"
        )
    values: dict[str, int] = {}
    for spec in layout.registers:
        start = spec.offset
        end = start + spec.byte_size
        if end > len(raw):
            raise RegisterError(f"register {spec.name} exceeds g-packet data")
        values[spec.name] = int.from_bytes(raw[start:end], "little")
    return RegisterSet(values)


def encode_register_value(spec: RegisterSpec, value: int) -> bytes:
    """Encode one register value in target byte order (little-endian x86)."""
    if not isinstance(value, int) or isinstance(value, bool):
        raise RegisterError(f"register {spec.name} value must be an integer")
    if value < 0 or value >= 1 << spec.bitsize:
        raise RegisterError(
            f"register {spec.name} value 0x{value:x} does not fit in {spec.bitsize} bits"
        )
    return value.to_bytes(spec.byte_size, "little")


def encode_registers(
    layout: RegisterLayout,
    values: Mapping[str, int],
    *,
    base: RegisterSet | None = None,
) -> bytes:
    """Build a full ``G`` register blob from current values plus replacements.

    Any register omitted from ``values`` is copied from ``base``; when no base
    is supplied every register must be explicitly provided.
    """
    if not isinstance(values, Mapping):
        raise RegisterError("register values must be a mapping")
    known = set(layout.names)
    for name in values:
        if not isinstance(name, str):
            raise RegisterError("register name must be a string")
        if name not in known:
            raise RegisterError(f"target register layout has no register: {name}")
    blob = bytearray()
    for spec in layout.registers:
        if spec.name in values:
            value = values[spec.name]
        elif base is not None and spec.name in base:
            value = base[spec.name]
        else:
            raise RegisterError(f"missing value for register: {spec.name}")
        blob.extend(encode_register_value(spec, value))
    return bytes(blob)


def replace_register_bytes(
    layout: RegisterLayout, blob: bytes, name: str, value: int
) -> bytes:
    """Replace one register in a raw ``g`` register blob."""
    raw = bytes(blob)
    if len(raw) != layout.byte_size:
        raise RegisterError(
            f"register blob length mismatch: expected {layout.byte_size} bytes, got {len(raw)}"
        )
    spec = layout.spec(name)
    encoded = encode_register_value(spec, value)
    return raw[: spec.offset] + encoded + raw[spec.offset + spec.byte_size :]


async def fetch_register_layout(
    remote: object,
    *,
    packet_size: int = 0x4000,
    max_bytes: int = 1 << 20,
    max_depth: int = 16,
) -> RegisterLayout:
    """Fetch target.xml and XML includes through ``qXfer:features:read``."""
    if packet_size < 64:
        raise RegisterError("PacketSize is too small to fetch target XML")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    if max_depth < 0:
        raise ValueError("max_depth must be non-negative")
    chunk_size = max(1, min(packet_size - 40, 0x1000))

    async def fetch(path: str) -> bytes:
        result = bytearray()
        offset = 0
        while len(result) <= max_bytes:
            command = f"qXfer:features:read:{path}:{offset:x},{chunk_size:x}".encode("ascii")
            try:
                reply = await remote.request(command)  # type: ignore[attr-defined]
            except Exception as exc:
                raise RegisterError(f"cannot fetch target XML resource {path}: {exc}") from exc
            if not reply or reply[:1] not in (b"m", b"l"):
                raise RegisterError(f"invalid qXfer XML response for {path}")
            part = reply[1:]
            result.extend(part)
            if len(result) > max_bytes:
                raise RegisterError(f"target XML exceeds {max_bytes} byte limit")
            if reply[:1] == b"l":
                return bytes(result)
            if not part:
                raise RegisterError(f"empty non-final qXfer response for {path}")
            offset += len(part)
        raise RegisterError(f"target XML exceeds {max_bytes} byte limit")

    root = await fetch("target.xml")
    fetched: dict[str, bytes] = {}
    total_size = len(root)

    async def resolve(path: str, ancestry: tuple[str, ...], depth: int = 0) -> None:
        nonlocal total_size
        if depth > max_depth:
            raise RegisterError(f"target XML include depth exceeds {max_depth}")
        if path in ancestry:
            chain = " -> ".join((*ancestry, path))
            raise RegisterError(f"target XML include cycle: {chain}")
        if path in fetched:
            return
        content = await fetch(path)
        total_size += len(content)
        if total_size > max_bytes:
            raise RegisterError(f"target XML exceeds {max_bytes} byte limit")
        fetched[path] = content
        _reject_dtd(content)
        try:
            document = ET.fromstring(_normalize_target_xml(content))
        except ET.ParseError as exc:
            raise RegisterError(f"invalid target XML in {path}: {exc}") from exc
        for include in document.iter():
            if _local_name(include.tag) != "include":
                continue
            href = include.attrib.get("href")
            if not href:
                raise RegisterError(f"target XML include in {path} has no href")
            await resolve(href, (*ancestry, path), depth + 1)

    try:
        _reject_dtd(root)
        root_document = ET.fromstring(_normalize_target_xml(root))
    except (ET.ParseError, ValueError, UnicodeError) as exc:
        raise RegisterError(f"invalid target XML in target.xml: {exc}") from exc
    for include in root_document.iter():
        if _local_name(include.tag) != "include":
            continue
        href = include.attrib.get("href")
        if not href:
            raise RegisterError("target XML include in target.xml has no href")
        await resolve(href, ("target.xml",))

    return parse_target_xml(root, include_loader=fetched.get, max_bytes=max_bytes)
