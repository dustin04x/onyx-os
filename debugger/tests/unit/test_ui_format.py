"""Unit tests for pure debugger UI formatting helpers."""

from baremetal_onyx.ui.format import (
    format_address,
    format_hex_bytes,
    format_memory,
    format_register,
    format_state,
    format_variable,
    format_watchpoint,
    sanitize_text,
)
from baremetal_onyx.view import DebuggerState, VariableRow, WatchpointRow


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


def test_format_variable_covers_values_errors_and_control_characters() -> None:
    value = VariableRow(
        "name\x1b[2J",
        "int\n",
        "parameter",
        value="-5",
        address=0x1234,
    )
    text = format_variable(value).plain
    assert "[param]" in text
    assert "name\\x1b[2J" in text
    assert "int\\x0a" in text
    assert "= -5" in text
    assert "@ 0x1234" in text

    error = format_variable(
        VariableRow("x", "int", "global", error="bad\x07location")
    ).plain
    assert "<error: bad\\x07location>" in error
    assert "= <unavailable>" in format_variable(
        VariableRow("x", "int", "local")
    ).plain


def test_format_watchpoint_sanitizes_kind_and_prints_address_and_length() -> None:
    text = format_watchpoint(
        WatchpointRow(0x401020, "wr\x1bite", 4)
    ).plain
    assert "wr\\x1bite" in text
    assert "0x0000000000401020" in text
    assert "4 byte(s)" in text
