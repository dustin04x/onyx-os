"""Unit tests for immutable debugger view models."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, fields

import pytest
from baremetal_onyx.view import (
    CallGraphEdge,
    CallGraphNode,
    DebuggerState,
    ObjectSymbol,
    SourceLocation,
    StackFrame,
    UiSnapshot,
)


def test_source_location_defaults_and_availability() -> None:
    empty = SourceLocation()
    assert empty.path == ""
    assert empty.line == 0
    assert empty.column is None
    assert not empty.is_available

    loc = SourceLocation(path="kernel/src/kmain.c", line=42, column=7)
    assert loc.is_available
    assert loc == SourceLocation(path="kernel/src/kmain.c", line=42, column=7)
    assert loc != SourceLocation(path="kernel/src/kmain.c", line=42, column=8)
    assert not SourceLocation(path="kernel/src/kmain.c", line=0).is_available
    assert not SourceLocation(path="", line=1).is_available


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"line": -1}, "line must be >= 0"),
        ({"column": -1}, "column must be >= 0"),
    ],
)
def test_source_location_rejects_negative_positions(
    kwargs: dict[str, int], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        SourceLocation(**kwargs)


def test_source_location_is_frozen_and_hashable() -> None:
    loc = SourceLocation(path="a.c", line=1, column=2)
    with pytest.raises(FrozenInstanceError):
        loc.line = 2  # type: ignore[misc]
    assert hash(loc) == hash(SourceLocation(path="a.c", line=1, column=2))
    assert len({loc, SourceLocation(path="a.c", line=1, column=2)}) == 1


def test_stack_frame_defaults_and_validation() -> None:
    frame = StackFrame()
    assert frame.index == 0
    assert frame.address == 0
    assert frame.function_name is None
    assert frame.function_address is None
    assert frame.source is None
    assert frame.unwind_method == "unknown"
    assert frame.is_current

    outer = StackFrame(
        index=1,
        address=0x401234,
        function_name="kmain",
        function_address=0x401000,
        source=SourceLocation(path="kernel/src/kmain.c", line=12),
        unwind_method="fp",
    )
    assert not outer.is_current
    assert outer.source is not None
    assert outer.source.path == "kernel/src/kmain.c"
    with pytest.raises(ValueError, match="index must be >= 0"):
        StackFrame(index=-1)


def test_stack_frame_equality_hash_and_immutability() -> None:
    frame = StackFrame(index=0, address=0x401234, unwind_method="fp")
    same = StackFrame(index=0, address=0x401234, unwind_method="fp")
    different = StackFrame(index=0, address=0x401240, unwind_method="fp")
    assert frame == same
    assert hash(frame) == hash(same)
    assert frame != different
    assert len({frame, same, different}) == 2
    with pytest.raises(FrozenInstanceError):
        frame.address = 0  # type: ignore[misc]


def test_object_symbol_defaults_equality_and_hash() -> None:
    symbol = ObjectSymbol(name="g_ticks")
    assert symbol.address == 0
    assert symbol.size == 0
    assert symbol.type_name is None
    assert symbol.value is None
    assert symbol.error is None

    resolved = ObjectSymbol(
        name="g_ticks",
        address=0x402000,
        size=8,
        type_name="unsigned long",
        value="42",
    )
    assert resolved == ObjectSymbol(
        name="g_ticks",
        address=0x402000,
        size=8,
        type_name="unsigned long",
        value="42",
    )
    assert hash(resolved) == hash(
        ObjectSymbol(
            name="g_ticks",
            address=0x402000,
            size=8,
            type_name="unsigned long",
            value="42",
        )
    )
    assert resolved != ObjectSymbol(name="g_ticks", address=0x402000, size=8)
    with pytest.raises(FrozenInstanceError):
        resolved.value = "43"  # type: ignore[misc]


def test_call_graph_node_and_edge_defaults_equality_and_hash() -> None:
    node = CallGraphNode()
    assert node.id == 0
    assert node.name == ""
    assert node.address is None
    assert node.size == 0
    assert not node.external

    node_a = CallGraphNode(id=1, name="kmain", address=0x401000, size=64)
    node_a_same = CallGraphNode(id=1, name="kmain", address=0x401000, size=64)
    node_b = CallGraphNode(id=2, name="ext", external=True)
    assert node_a == node_a_same
    assert hash(node_a) == hash(node_a_same)
    assert node_a != node_b

    edge = CallGraphEdge()
    assert edge.source == 0 and edge.target == 0
    assert edge.call_site is None
    assert not edge.indirect
    assert edge.label == ""

    call = CallGraphEdge(
        source=1, target=2, call_site=0x401010, indirect=False, label="kmain"
    )
    call_same = CallGraphEdge(
        source=1, target=2, call_site=0x401010, indirect=False, label="kmain"
    )
    assert call == call_same
    assert hash(call) == hash(call_same)
    assert call != CallGraphEdge(source=1, target=2, indirect=True)
    assert len({node_a, node_a_same, node_b}) == 2
    assert len({call, call_same}) == 1

    with pytest.raises(FrozenInstanceError):
        node_a.name = "other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        call.target = 3  # type: ignore[misc]


def test_ui_snapshot_backward_compatible_defaults() -> None:
    old = UiSnapshot(state=DebuggerState.STOPPED, status="stopped")
    assert old.state is DebuggerState.STOPPED
    assert old.status == "stopped"
    assert old.registers == ()
    assert old.symbols == ()
    assert old.error is None
    assert old.stale is False
    assert old.backtrace == ()
    assert old.backtrace_error is None
    assert old.source is None
    assert old.source_error is None
    assert old.object_symbols == ()
    assert old.object_symbols_error is None
    assert old.callgraph_nodes == ()
    assert old.callgraph_edges == ()
    assert old.callgraph_error is None

    # Existing field-only construction still matches a snapshot with the new
    # fields left at their defaults.
    explicit = UiSnapshot(
        state=DebuggerState.STOPPED,
        status="stopped",
        backtrace=(),
        source=None,
        object_symbols=(),
        callgraph_nodes=(),
        callgraph_edges=(),
    )
    assert old == explicit


def test_ui_snapshot_accepts_new_fields_and_is_hashable() -> None:
    snapshot = UiSnapshot(
        state=DebuggerState.STOPPED,
        status="stopped",
        backtrace=(StackFrame(address=0x401234, unwind_method="fp"),),
        source=SourceLocation(path="kernel/src/kmain.c", line=12),
        object_symbols=(ObjectSymbol(name="g_ticks", address=0x402000),),
        callgraph_nodes=(CallGraphNode(id=1, name="kmain"),),
        callgraph_edges=(CallGraphEdge(source=1, target=2),),
    )
    same = UiSnapshot(
        state=DebuggerState.STOPPED,
        status="stopped",
        backtrace=(StackFrame(address=0x401234, unwind_method="fp"),),
        source=SourceLocation(path="kernel/src/kmain.c", line=12),
        object_symbols=(ObjectSymbol(name="g_ticks", address=0x402000),),
        callgraph_nodes=(CallGraphNode(id=1, name="kmain"),),
        callgraph_edges=(CallGraphEdge(source=1, target=2),),
    )
    assert snapshot == same
    assert hash(snapshot) == hash(same)
    assert len({snapshot, same}) == 1
    assert snapshot.has_target_data
    with pytest.raises(FrozenInstanceError):
        snapshot.status = "running"  # type: ignore[misc]


def test_new_view_models_are_frozen_dataclasses() -> None:
    for cls in (
        SourceLocation,
        StackFrame,
        ObjectSymbol,
        CallGraphNode,
        CallGraphEdge,
    ):
        assert cls.__dataclass_params__.frozen
        assert fields(cls)  # every model has at least one field
