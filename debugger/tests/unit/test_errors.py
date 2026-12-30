"""Unit tests for the typed debugger error hierarchy."""

import pytest
from baremetal_onyx.errors import (
    AdoptError,
    DebuggerError,
    DetachError,
    ProtocolError,
    SnapshotError,
    SourceError,
    SymbolError,
    UnsupportedError,
    UnwindError,
)

TYPED_ERRORS = (
    SnapshotError,
    AdoptError,
    DetachError,
    UnsupportedError,
    UnwindError,
    SourceError,
    SymbolError,
    ProtocolError,
)


def test_every_typed_error_derives_from_debugger_error() -> None:
    for cls in TYPED_ERRORS:
        assert issubclass(cls, DebuggerError)
        err = cls("specific failure")
        assert isinstance(err, DebuggerError)
        assert isinstance(err, Exception)


def test_message_and_str_are_preserved() -> None:
    err = DebuggerError("cannot read target memory")
    assert err.message == "cannot read target memory"
    assert str(err) == "cannot read target memory"
    assert err.args == ("cannot read target memory",)


def test_cause_is_retained() -> None:
    cause = OSError("connection reset")
    err = ProtocolError("target connection lost", cause=cause)
    assert err.message == "target connection lost"
    assert err.cause is cause
    assert str(err) == "target connection lost"


def test_can_chain_with_raise_from() -> None:
    cause = ValueError("bad hex word")
    with pytest.raises(SnapshotError) as excinfo:
        try:
            raise cause
        except ValueError as exc:
            raise SnapshotError("snapshot failed", cause=exc) from exc
    assert excinfo.value.cause is cause
    assert excinfo.value.__cause__ is cause


def test_subclasses_are_distinct() -> None:
    classes = [DebuggerError, *TYPED_ERRORS]
    assert len(set(classes)) == len(classes)
    for i, left in enumerate(TYPED_ERRORS):
        for right in TYPED_ERRORS[i + 1 :]:
            assert not issubclass(left, right)
            assert not issubclass(right, left)
