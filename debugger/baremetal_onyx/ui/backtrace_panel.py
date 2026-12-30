"""Call stack / backtrace panel for the BAREMETAL: ONYX debugger UI.

Renders ``UiSnapshot.backtrace`` (innermost frame first, ``index == 0`` is the
current frame) and ``UiSnapshot.backtrace_error``. The panel never talks to the
target; it only renders snapshots supplied by the controller.
"""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

from ..view import DebuggerState, StackFrame, UiSnapshot
from .format import format_address, rich_style, sanitize_text
from .panels import _finish_panel, _no_data_message


class CallStackPanel(Static):
    """Render the unwound call stack, innermost frame first."""

    def update_snapshot(self, snapshot: UiSnapshot) -> None:
        if snapshot.state in (DebuggerState.DISCONNECTED, DebuggerState.CONNECTING):
            self.update("No target data")
            return
        lines: list[Text] = []
        if snapshot.backtrace:
            lines.append(Text("BACKTRACE", style=rich_style("symbol")))
            lines.extend(self._format_frame(frame) for frame in snapshot.backtrace)
        if snapshot.backtrace_error:
            lines.append(
                Text(
                    sanitize_text(snapshot.backtrace_error),
                    style=rich_style("error"),
                )
            )
        if not lines:
            self.update(_no_data_message(snapshot, "backtrace"))
            return
        self.update(_finish_panel(lines, snapshot))

    @staticmethod
    def _format_frame(frame: StackFrame) -> Text:
        text = Text()
        text.append(f"#{frame.index}  ", style="dim")
        text.append(format_address(frame.address), style=rich_style("address"))
        if frame.function_name is not None:
            text.append("  ")
            text.append(sanitize_text(frame.function_name), style=rich_style("symbol"))
            if frame.function_address is not None and frame.function_address != frame.address:
                text.append(f" +{frame.address - frame.function_address:x}", style="dim")
        if frame.source is not None and frame.source.is_available:
            location = sanitize_text(frame.source.path)
            if frame.source.line > 0:
                location += f":{frame.source.line}"
                if frame.source.column is not None and frame.source.column > 0:
                    location += f":{frame.source.column}"
            text.append(f"  {location}", style=rich_style("register-name"))
        text.append(f"  ({frame.unwind_method})", style="dim")
        return text
