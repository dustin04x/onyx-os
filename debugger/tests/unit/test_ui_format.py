"""Unit tests for pure debugger UI formatting helpers."""

from ironcore_debugger.ui.format import (
    format_address,
    format_hex_bytes,
    format_memory,
    format_register,
    format_state,
)
from ironcore_debugger.view import DebuggerState


def test_format_address_is_fixed_width() -> None:
    assert format_address(0xFFFFFFFF80001234) == "ffffffff80001234"


def test_format_register_separates_name_and_value() -> None:
    text = format_register("RIP", 0x401000)
    assert text.plain == "RIP  00401000"


def test_format_state() -> None:
    assert format_state(DebuggerState.RUNNING) == "RUNNING"


def test_format_hex_bytes_and_memory_zero_bytes() -> None:
    assert format_hex_bytes(b"\x00\x41\xff") == "00 41 ff"
    view = format_memory(0x1000, b"\x00\x00\x41")
    assert view.startswith("00001000")
    assert "00 00 41" in view


def test_format_memory_unreadable_has_no_zero_fill() -> None:
    assert format_memory(0x1000, None, "memory read failed") == "memory read failed"
