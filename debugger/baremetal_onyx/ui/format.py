"""Pure Rich-text formatting helpers for the debugger UI."""

from __future__ import annotations

from rich.text import Text

from ..view import DebuggerState, VariableRow, WatchpointRow

# Rich Text styles mirror the palette in theme.tcss. Textual renders Text
# objects through Rich, which does not resolve Textual CSS class names, so the
# semantic theme names map to literal Rich style strings here.
RICH_STYLES: dict[str, str] = {
    "status": "#ffffff",
    "address": "#7aa2f7",
    "mnemonic": "#bb9af7",
    "register-name": "#7dcfff",
    "register-value": "#e0af68",
    "symbol": "#9ece6a",
    "current-rip": "#f7768e bold",
    "cursor": "#ffffff on #263238 bold",
    "error": "#ff5555 bold",
    "stale": "#666666",
}


def rich_style(name: str) -> str:
    """Resolve a theme style name to a literal Rich style string."""
    try:
        return RICH_STYLES[name]
    except KeyError as exc:
        raise KeyError(f"unknown UI style: {name}") from exc


def format_address(address: int) -> str:
    return f"{address:016x}"


def format_dump_address(address: int) -> str:
    """Memory-dump address: at least 8 hex digits, wider when needed."""
    return f"{address:08x}"


def format_register(name: str, value: int) -> Text:
    text = Text()
    # Register names come from target XML; never let control characters reach
    # the terminal.
    text.append(sanitize_text(name), style=rich_style("register-name"))
    text.append("  ", style="dim")
    text.append(f"{value:08x}".lower(), style=rich_style("register-value"))
    return text


def format_state(state: DebuggerState) -> str:
    return state.value


def format_variable(row: VariableRow) -> Text:
    """Format one inspected DWARF variable without trusting target text."""
    text = Text()
    scope = {"parameter": "param", "local": "local", "global": "global"}.get(
        row.scope, row.scope
    )
    text.append(f"[{sanitize_text(scope)}] ", style="dim")
    text.append(sanitize_text(row.name), style=rich_style("symbol"))
    text.append(": ", style="dim")
    text.append(sanitize_text(row.type_name), style=rich_style("register-name"))
    text.append(" = ", style="dim")
    if row.error is not None:
        text.append(f"<error: {sanitize_text(row.error)}>", style=rich_style("error"))
    elif row.value is not None:
        text.append(sanitize_text(row.value), style=rich_style("register-value"))
    else:
        text.append("<unavailable>", style=rich_style("stale"))
    if row.address is not None:
        text.append(f"  @ 0x{row.address:x}", style=rich_style("address"))
    return text


def format_watchpoint(row: WatchpointRow) -> Text:
    """Format one active hardware watchpoint."""
    text = Text()
    text.append(sanitize_text(row.kind), style=rich_style("symbol"))
    text.append("  ", style="dim")
    text.append(f"0x{row.address:016x}", style=rich_style("address"))
    text.append(f"  {row.length} byte(s)", style="dim")
    return text


def format_hex_bytes(data: bytes) -> str:
    return " ".join(f"{byte:02x}" for byte in data)


def format_memory(base: int, data: bytes | None, error: str | None = None) -> str:
    if error:
        return error
    if data is None:
        return "no memory data"

    lines: list[str] = []
    for offset in range(0, len(data), 16):
        chunk = data[offset:offset + 16]
        address = format_dump_address(base + offset)
        hex_part = " ".join(f"{byte:02x}" for byte in chunk)
        ascii_part = "".join(chr(byte) if 32 <= byte <= 126 else "." for byte in chunk)
        lines.append(f"{address}  {hex_part:<47}  |{ascii_part}|")
    return "\n".join(lines)


def sanitize_text(text: str) -> str:
    """Escape control characters so target text cannot emit terminal sequences.

    C0 controls (ord < 32), DEL (127), and C1 controls (0x80-0x9F) become
    visible ``\\xNN`` sequences. Newlines and tabs are escaped too so a
    single status/message/error line always stays on one line.
    """
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if code < 32 or code == 127 or 0x80 <= code <= 0x9F:
            out.append(f"\\x{code:02x}")
        else:
            out.append(ch)
    return "".join(out)
