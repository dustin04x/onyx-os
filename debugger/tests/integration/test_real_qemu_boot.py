"""Real-QEMU integration tests for the BAREMETAL: ONYX serial boot target."""

from __future__ import annotations

from pathlib import Path

import pytest
from baremetal_onyx.symbols import SymbolTable
from tests.integration.qemu_harness import QemuHarness

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[3]
KERNEL_ELF = REPO_ROOT / "build" / "kernel.elf"

HIGHER_HALF_BASE = 0xFFFFFFFF80000000


@pytest.fixture(scope="module")
def booted_target():  # type: ignore[no-untyped-def]
    """Boot the real ISO and expose serial evidence from the live target."""
    with QemuHarness(marker="workload started") as instance:
        yield instance


def test_real_iso_boots_and_reports_success(booted_target) -> None:  # type: ignore[no-untyped-def]
    serial = booted_target.serial_text()
    assert "BAREMETAL: ONYX version 1.0.0 serial boot" in serial
    assert "Limine base revision supported: 6" in serial
    assert "GDT loaded" in serial
    assert "IDT loaded" in serial
    assert "BAREMETAL: ONYX serial boot OK" in serial
    assert "workload started" in serial


def test_cooperative_scheduler_runs_init_and_shell(booted_target) -> None:  # type: ignore[no-untyped-def]
    serial = booted_target.serial_text()
    assert "ring3: init spawning /shell.elf" in serial
    assert "spawned /shell.elf" in serial
    assert "shell: ready" in serial
    assert "shell: /hello.txt:" in serial
    assert "shell: exiting" in serial
    assert "process 2 exited with status 0" in serial
    assert "ring3: init: shell exited with status 0" in serial
    assert "process 1 exited with status 42" in serial
    assert "ring3: init complete, status=42" in serial


def test_elf_symbols_describe_the_running_kernel(booted_target) -> None:  # type: ignore[no-untyped-def]
    assert KERNEL_ELF.is_file(), f"kernel ELF not found: {KERNEL_ELF}"

    symbols = SymbolTable.from_elf(KERNEL_ELF)
    for name in ("kernel_entry", "kmain", "test_function", "workload_loop"):
        symbol = symbols.lookup_name(name)
        assert symbol is not None, f"missing symbol {name}"
        assert symbol.address >= HIGHER_HALF_BASE
        assert symbol.size > 0
        assert symbols.containing(symbol.address) is not None
        exact = symbols.exact(symbol.address)
        assert exact is not None
        assert exact.name == name


def test_syscall_extensions_exercise_stat_mkdir_unlink_rmdir_getdents(booted_target) -> None:  # type: ignore[no-untyped-def]
    serial = booted_target.serial_text()
    for marker in (
        "syscall: stat OK",
        "syscall: mkdir OK",
        "syscall: unlink OK",
        "syscall: rmdir OK",
        "syscall: getdents OK",
    ):
        assert marker in serial, f"missing serial marker: {marker}"


def test_workload_functions_are_distinct_and_contain_calls(booted_target) -> None:  # type: ignore[no-untyped-def]
    symbols = SymbolTable.from_elf(KERNEL_ELF)
    test_function = symbols.lookup_name("test_function")
    workload_loop = symbols.lookup_name("workload_loop")
    assert test_function is not None and workload_loop is not None
    assert test_function.address != workload_loop.address
    assert not test_function.contains(workload_loop.address)
    # The loop calls test_function, so test_function sits below workload_loop.
    assert test_function.address < workload_loop.address
