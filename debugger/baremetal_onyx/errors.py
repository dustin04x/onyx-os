"""Typed debugger errors with preserved causes and safe user-facing messages.

The controller and backend components catch low-level target/protocol/format
exceptions at subsystem boundaries and re-raise typed :class:`DebuggerError`
subclasses.  Callers (and snapshots) can therefore distinguish an unwind
failure from a source lookup or protocol failure without losing the original
exception, which is retained on ``cause`` and may also be chained with
``raise ... from exc``.
"""

from __future__ import annotations

__all__ = [
    "AdoptError",
    "DebuggerError",
    "DetachError",
    "ProtocolError",
    "SnapshotError",
    "SourceError",
    "SymbolError",
    "UnsupportedError",
    "UnwindError",
]


class DebuggerError(Exception):
    """Base class for typed debugger failures.

    ``message`` is safe to display in a snapshot/status line.  ``cause`` keeps
    the original exception (if any) for diagnostics without requiring callers
    to rely on ``__cause__`` being set.
    """

    def __init__(self, message: str, *, cause: BaseException | None = None) -> None:
        self.message = message
        self.cause = cause
        super().__init__(message)

    def __str__(self) -> str:
        return self.message


class SnapshotError(DebuggerError):
    """Raised when a stopped/error snapshot cannot be assembled."""


class AdoptError(DebuggerError):
    """Raised when a freshly connected target cannot be adopted."""


class DetachError(DebuggerError):
    """Raised when detaching or cleaning up target resources fails."""


class UnwindError(DebuggerError):
    """Raised when stack unwinding cannot recover frames."""


class SourceError(DebuggerError):
    """Raised when DWARF source/line information cannot be resolved."""


class SymbolError(DebuggerError):
    """Raised when ELF symbol/object lookup cannot be completed."""


class UnsupportedError(DebuggerError):
    """Raised when a requested target operation is not supported by the target.

    Used for thread/process queries on the single-threaded ONYX target, where
    the operation is meaningful in principle but intentionally unavailable.
    """


class ProtocolError(DebuggerError):
    """Raised when the GDB remote protocol exchange is malformed or fails."""
