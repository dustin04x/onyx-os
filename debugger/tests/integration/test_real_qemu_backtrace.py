"""Real-QEMU integration test for stage-1 frame-pointer backtraces.

Every asserted frame value comes from the live QEMU target or the built kernel
ELF. No target mocks are used.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from baremetal_onyx.controller import Controller
from baremetal_onyx.symbols import SymbolTable
from baremetal_onyx.view import DebuggerState, UiSnapshot
from tests.integration.qemu_harness import QemuHarness

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
KERNEL_ELF = REPO_ROOT / "build" / "kernel.elf"


@pytest.fixture(scope="module")
def booted_target():  # type: ignore[no-untyped-def]
    assert KERNEL_ELF.is_file(), f"kernel ELF not found: {KERNEL_ELF}"
    with QemuHarness(marker="workload started") as instance:
        yield instance


def _register_value(snapshot: UiSnapshot, name: str) -> int:
    for row in snapshot.registers:
        if row.name == name:
            return int(row.value)
    raise AssertionError(f"register {name} missing from snapshot")


async def _wait_for_stop(
    controller: Controller,
    *,
    rip: int,
    status_contains: str,
    timeout: float = 8.0,
) -> UiSnapshot:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = controller.snapshot
        if (
            snapshot.state is DebuggerState.STOPPED
            and status_contains in snapshot.status
            and _register_value(snapshot, "RIP") == rip
        ):
            return snapshot
        await asyncio.sleep(0.02)
    raise AssertionError(
        f"timed out waiting for {status_contains!r} stop at 0x{rip:x}; "
        f"last snapshot: {controller.snapshot.status!r}"
    )


@pytest.mark.asyncio
async def test_live_backtrace_has_current_frame_at_test_function_stop(  # type: ignore[no-untyped-def]
    booted_target,
) -> None:
    symbols = SymbolTable.from_elf(KERNEL_ELF)
    test_function = symbols.lookup_name("test_function")
    assert test_function is not None and test_function.size > 0

    controller = Controller(
        str(KERNEL_ELF),
        booted_target.host,
        booted_target.port,
        timeout=5.0,
    )
    await controller.connect()
    try:
        attached = controller.snapshot
        assert attached.state is DebuggerState.STOPPED
        assert len(attached.backtrace) >= 1
        assert attached.backtrace[0].index == 0
        assert attached.backtrace[0].is_current
        assert attached.backtrace[0].unwind_method in {"fp", "cfi"}
        assert attached.backtrace[0].address == _register_value(attached, "RIP")

        await controller.toggle_breakpoint(test_function.address)
        await controller.continue_()
        stopped = await _wait_for_stop(
            controller,
            rip=test_function.address,
            status_contains="breakpoint",
        )

        assert stopped.state is DebuggerState.STOPPED
        assert len(stopped.backtrace) >= 1
        current = stopped.backtrace[0]
        assert current.index == 0
        assert current.is_current
        assert current.address == test_function.address
        assert current.function_name == "test_function"
        assert current.function_address == test_function.address
        assert current.unwind_method in {"fp", "cfi"}
        assert current.source is None
        assert all(frame.unwind_method in {"fp", "cfi"} for frame in stopped.backtrace)
    finally:
        await controller.shutdown()
