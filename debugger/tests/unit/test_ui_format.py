"""Unit tests for pure debugger UI formatting helpers."""

from baremetal_onyx.ui.format import (
    format_address,
    format_hex_bytes,
    format_memory,
    format_register,
    format_state,
    sanitize_text,
)
from baremetal_onyx.view import DebuggerState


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


def test_format_register_escapes_control_characters_in_target_name() -> None:
    text = format_register("RIP\x1b[2J", 1)
    assert "\x1b" not in text.plain
    assert "\\x1b" in text.plain
    assert text.plain.endswith("  00000001")


def test_sanitize_text_escapes_c0_del_c1_and_newlines() -> None:
    assert sanitize_text("ok") == "ok"
    assert sanitize_text("a\nb\tc\x7f") == "a\\x0ab\\x09c\\x7f"
    assert sanitize_text("\x9b2J") == "\\x9b2J"
    assert sanitize_text("\x80") == "\\x80"
