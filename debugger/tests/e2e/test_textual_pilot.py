"""Textual Pilot end-to-end smoke tests for the debugger UI (fakes only)."""

from __future__ import annotations

import pytest
from baremetal_onyx.ui.app import OnyxApp
from tests.unit.test_ui_app import FakeController, stopped_snapshot


@pytest.mark.e2e
@pytest.mark.asyncio
async def test_write_path_pilot() -> None:
    controller = FakeController()
    controller._snapshot = stopped_snapshot()
    app = OnyxApp(controller, auto_connect=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        write_input = app.query_one("#write-input")
        write_input.focus()
        write_input.value = "0x401000 90"
        await pilot.press("enter")
        await pilot.pause()
        assert any(call.startswith("write_memory_text:") for call in controller.calls)


@pytest.mark.e2e
@pytest.mark.parametrize("size", [(80, 24), (60, 20), (40, 12)])
@pytest.mark.asyncio
async def test_narrow_layouts(size: tuple[int, int]) -> None:
    controller = FakeController()
    controller._snapshot = stopped_snapshot()
    app = OnyxApp(controller, auto_connect=False)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        assert app.size.width == size[0]
