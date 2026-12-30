"""Unit tests for ELF function-symbol extraction and lookup."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from baremetal_onyx.symbols import (
    Symbol,
    SymbolRef,
    SymbolTable,
    SymbolTableError,
    load_symbol_table,
)

C_SOURCE = """\
__attribute__((noinline)) int leaf(int x) { return x + 1; }
__attribute__((noinline)) int caller(int x) { return leaf(x) * 2; }
void entry(void) { caller(3); }
"""

ZERO_SIZE_ASM = """\
.text
.globl zero_size_fn
.type zero_size_fn, @function
zero_size_fn:
    ret
"""

UNDEFINED_ASM = """\
.text
.globl missing_undefined
.type missing_undefined, @function
.globl use_missing_asm
.type use_missing_asm, @function
use_missing_asm:
    call missing_undefined
    ret
.size use_missing_asm, .-use_missing_asm
"""


@dataclass(frozen=True)
class ElfFixtures:
    linked: Path
    object_with_undefined: Path
    stripped: Path


def _run(command: list[str]) -> None:
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            f"command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )


@pytest.fixture(scope="module")
def elf_files(tmp_path_factory: pytest.TempPathFactory) -> ElfFixtures:
    directory = tmp_path_factory.mktemp("analysis_symbols")
    c_file = directory / "fixture.c"
    zero_file = directory / "zero.S"
    undefined_file = directory / "undefined.S"
    c_file.write_text(C_SOURCE)
    zero_file.write_text(ZERO_SIZE_ASM)
    undefined_file.write_text(UNDEFINED_ASM)

    linked = directory / "analysis_symbols.elf"
    _run(
        [
            "gcc",
            "-O0",
            "-g0",
            "-fno-pie",
            "-no-pie",
            "-nostdlib",
            "-Wl,-e,entry",
            "-Wl,--build-id=none",
            "-o",
            str(linked),
            str(c_file),
            str(zero_file),
        ]
    )

    stripped = directory / "analysis_stripped.elf"
    _run(
        [
            "gcc",
            "-O0",
            "-g0",
            "-fno-pie",
            "-no-pie",
            "-nostdlib",
            "-s",
            "-Wl,-e,entry",
            "-Wl,--build-id=none",
            "-o",
            str(stripped),
            str(c_file),
            str(zero_file),
        ]
    )

    undefined_obj = directory / "undefined.o"
    _run(["gcc", "-c", "-o", str(undefined_obj), str(undefined_file)])

    return ElfFixtures(
        linked=linked,
        object_with_undefined=undefined_obj,
        stripped=stripped,
    )


def test_from_elf_extracts_defined_function_symbols_sorted_by_address(
    elf_files: ElfFixtures,
) -> None:
    # Arrange / Act
    table = SymbolTable.from_elf(elf_files.linked)

    # Assert
    names = {symbol.name for symbol in table}
    assert {"leaf", "caller", "entry", "zero_size_fn"} <= names
    addresses = [symbol.address for symbol in table]
    assert addresses == sorted(addresses)

    leaf = table.lookup_name("leaf")
    caller = table.lookup_name("caller")
    entry = table.lookup_name("entry")
    zero_size = table.lookup_name("zero_size_fn")
    assert leaf is not None and caller is not None and entry is not None
    assert zero_size is not None
    assert leaf.size > 0 and caller.size > 0 and entry.size > 0
    assert zero_size.size == 0
    assert len(table) == len(list(table)) == len(table.symbols)


def test_load_symbol_table_wrapper_matches_from_elf(
    elf_files: ElfFixtures,
) -> None:
    # Arrange / Act
    via_wrapper = load_symbol_table(elf_files.linked)
    via_class = SymbolTable.from_elf(elf_files.linked)

    # Assert
    assert list(via_wrapper) == list(via_class)


def test_unsorted_constructor_sorts_and_iterates_by_address() -> None:
    # Arrange
    symbols = [
        Symbol("second", 0x2000, 8),
        Symbol("first", 0x1000, 4),
        Symbol("third", 0x1800, 2),
    ]

    # Act
    table = SymbolTable(symbols)

    # Assert
    assert [symbol.name for symbol in table] == ["first", "third", "second"]
    assert [symbol.name for symbol in table.symbols] == [
        "first",
        "third",
        "second",
    ]


def test_lookup_name_returns_none_for_unknown_name() -> None:
    # Arrange
    table = SymbolTable([Symbol("foo", 0x1000, 4)])

    # Act / Assert
    assert table.lookup_name("missing") is None
    assert table.lookup_name("") is None


def test_lookup_name_prefers_sized_symbol_at_lowest_address() -> None:
    # Arrange
    table = SymbolTable(
        [
            Symbol("dup", 0x2000, 0),
            Symbol("dup", 0x1000, 0),
            Symbol("dup", 0x1800, 8),
            Symbol("dup", 0x1200, 8),
        ]
    )

    # Act
    found = table.lookup_name("dup")

    # Assert
    assert found == Symbol("dup", 0x1200, 8)


def test_containing_requires_positive_size_and_respects_exclusive_end() -> None:
    # Arrange
    sized = Symbol("sized", 0x1000, 16)
    zero = Symbol("zero", 0x2000, 0)
    table = SymbolTable([sized, zero])

    # Act / Assert
    assert table.containing(0x1000) == sized
    assert table.containing(0x100f) == sized
    assert table.containing(0x1010) is None
    assert table.containing(0x0fff) is None
    assert table.containing(0x2000) is None
    assert zero.contains(0x2000) is False
    assert sized.contains(0x1000) is True


def test_size_zero_symbol_retrievable_by_name_and_exact_but_not_containing(
    elf_files: ElfFixtures,
) -> None:
    # Arrange
    table = SymbolTable.from_elf(elf_files.linked)

    # Act
    zero = table.lookup_name("zero_size_fn")

    # Assert
    assert zero is not None
    assert zero.size == 0
    assert table.exact(zero.address) == zero
    assert table.nearest(zero.address) == zero
    assert table.containing(zero.address) is None
    ref = table.resolve(zero.address)
    assert ref == SymbolRef(symbol=zero, offset=0, exact=True)


def test_containing_overlapping_symbols_selects_narrowest_range() -> None:
    # Arrange
    outer = Symbol("outer", 0x1000, 0x100)
    inner = Symbol("inner", 0x1020, 0x10)
    table = SymbolTable([outer, inner])

    # Act / Assert
    assert table.containing(0x1000) == outer
    assert table.containing(0x1020) == inner
    assert table.containing(0x1030) == outer


def test_exact_does_not_match_contained_offset_address() -> None:
    # Arrange
    table = SymbolTable([Symbol("fn", 0x1000, 8)])

    # Act / Assert
    assert table.exact(0x1000) is not None
    assert table.exact(0x1004) is None
    assert table.containing(0x1004) is not None


def test_exact_prefers_positive_size_then_larger_size() -> None:
    # Arrange
    table = SymbolTable(
        [
            Symbol("small", 0x1000, 4),
            Symbol("zero", 0x1000, 0),
            Symbol("large", 0x1000, 8),
        ]
    )

    # Act
    found = table.exact(0x1000)

    # Assert
    assert found == Symbol("large", 0x1000, 8)


def test_nearest_is_floor_lookup_including_size_zero_symbols() -> None:
    # Arrange
    first = Symbol("first", 0x1000, 4)
    zero = Symbol("zero", 0x1200, 0)
    later = Symbol("later", 0x1400, 4)
    table = SymbolTable([later, zero, first])

    # Act / Assert
    assert table.nearest(0x0fff) is None
    assert table.nearest(0x1000) == first
    assert table.nearest(0x1100) == first
    assert table.nearest(0x1200) == zero
    assert table.nearest(0x1300) == zero
    assert table.nearest(0x1401) == later


def test_resolve_exact_and_containing_with_offset_labels() -> None:
    # Arrange
    fn = Symbol("test_function", 0xffffffff80000000, 0x20)
    table = SymbolTable([fn])

    # Act
    exact = table.resolve(fn.address)
    inside = table.resolve(fn.address + 0x14)
    outside = table.resolve(fn.end + 1)

    # Assert
    assert exact == SymbolRef(fn, 0, True)
    assert exact is not None and exact.label == "test_function"
    assert inside == SymbolRef(fn, 0x14, False)
    assert inside is not None and inside.label == "test_function+0x14"
    assert outside is None


def test_elf_extracted_containing_and_resolve_match_symbol_ranges(
    elf_files: ElfFixtures,
) -> None:
    # Arrange
    table = SymbolTable.from_elf(elf_files.linked)
    leaf = table.lookup_name("leaf")
    assert leaf is not None

    # Act / Assert
    assert table.containing(leaf.address) == leaf
    assert table.containing(leaf.end - 1) == leaf
    assert table.resolve(leaf.address) is not None
    assert table.resolve(leaf.address).symbol == leaf
    if leaf.size > 1:
        inside = table.resolve(leaf.address + 1)
        assert inside is not None
        assert inside.symbol == leaf
        assert inside.exact is False
        assert inside.offset == 1
        assert inside.label == f"{leaf.name}+0x1"

    far_away = max(symbol.end for symbol in table) + 0x1000
    assert table.containing(far_away) is None
    assert table.resolve(far_away) is None
    assert table.nearest(far_away) == max(table, key=lambda s: s.address)


def test_undefined_function_symbols_are_skipped(elf_files: ElfFixtures) -> None:
    # Arrange / Act
    table = SymbolTable.from_elf(elf_files.object_with_undefined)

    # Assert
    assert table.lookup_name("missing_undefined") is None
    assert table.lookup_name("use_missing_asm") is not None


def test_missing_file_raises_clear_error(tmp_path: Path) -> None:
    # Arrange
    missing = tmp_path / "does-not-exist.elf"

    # Act
    with pytest.raises(SymbolTableError) as excinfo:
        SymbolTable.from_elf(missing)

    # Assert
    message = str(excinfo.value)
    assert "not found" in message
    assert str(missing) in message


def test_directory_path_raises_clear_error(tmp_path: Path) -> None:
    # Act
    with pytest.raises(SymbolTableError) as excinfo:
        SymbolTable.from_elf(tmp_path)

    # Assert
    assert "not a regular file" in str(excinfo.value)


def test_non_elf_file_raises_clear_error(tmp_path: Path) -> None:
    # Arrange
    bogus = tmp_path / "not_an_elf.bin"
    bogus.write_bytes(b"this is not an ELF file at all")

    # Act
    with pytest.raises(SymbolTableError) as excinfo:
        SymbolTable.from_elf(bogus)

    # Assert
    message = str(excinfo.value)
    assert "not a valid ELF" in message
    assert str(bogus) in message


def test_elf_without_symtab_raises_clear_error(elf_files: ElfFixtures) -> None:
    # Act
    with pytest.raises(SymbolTableError) as excinfo:
        SymbolTable.from_elf(elf_files.stripped)

    # Assert
    message = str(excinfo.value)
    assert "no .symtab section" in message
    assert str(elf_files.stripped) in message


def test_object_symbols_parsed_from_kernel_elf() -> None:

    from baremetal_onyx.symbols import SymbolTable

    table = SymbolTable.from_elf("build/kernel.elf")
    names = {s.name for s in table.object_symbols}
    assert "tss" in names
    tss = next(s for s in table.object_symbols if s.name == "tss")
    assert 0xFFFFFFFF80000000 <= tss.address < 0xFFFFFFFF90000000
    assert tss.size == 104
