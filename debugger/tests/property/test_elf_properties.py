"""Property tests for ELF header validation through ``SymbolTable.from_elf``."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from baremetal_onyx.symbols import SymbolTable, SymbolTableError
from hypothesis import given
from hypothesis import strategies as st

pytestmark = [pytest.mark.property, pytest.mark.fuzz]

ELF_SOURCE = """\
__attribute__((noinline)) int leaf(int x) { return x + 1; }
__attribute__((noinline)) int entry(int x) { return leaf(x) * 2; }
"""


@pytest.fixture(scope="module")
def valid_elf_bytes(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    compiler = shutil.which("gcc") or shutil.which("cc")
    if compiler is None:
        pytest.fail("a C compiler is required for the ELF property tests")
    directory = tmp_path_factory.mktemp("property_elf")
    source = directory / "fixture.c"
    output = directory / "fixture.elf"
    source.write_text(ELF_SOURCE)
    result = subprocess.run(
        [
            compiler,
            "-O0",
            "-g0",
            "-fno-pie",
            "-no-pie",
            "-nostdlib",
            "-Wl,-e,entry",
            "-Wl,--build-id=none",
            "-o",
            str(output),
            str(source),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(f"failed to compile ELF fixture:\n{result.stdout}\n{result.stderr}")
    return output.read_bytes()


def _load_candidate(directory: Path, data: bytes) -> SymbolTable | None:
    candidate = directory / "candidate.elf"
    candidate.write_bytes(data)
    try:
        return SymbolTable.from_elf(candidate)
    except SymbolTableError:
        return None


def test_valid_fixture_declares_expected_functions(
    valid_elf_bytes: bytes, tmp_path: Path
) -> None:
    table = _load_candidate(tmp_path, valid_elf_bytes)

    assert table is not None
    assert {symbol.name for symbol in table.symbols} >= {"leaf", "entry"}
    for symbol in table.symbols:
        assert symbol.address >= 0
        assert symbol.size >= 0


@given(st.integers(min_value=0, max_value=3), st.integers(min_value=0, max_value=255))
def test_elf_magic_mutations_are_rejected(
    valid_elf_bytes: bytes,
    tmp_path: Path,
    position: int,
    replacement: int,
) -> None:
    if replacement == valid_elf_bytes[position]:
        return
    mutated = bytearray(valid_elf_bytes)
    mutated[position] = replacement

    assert _load_candidate(tmp_path, bytes(mutated)) is None


@given(
    st.sampled_from([4, 5]),
    st.integers(min_value=0, max_value=255).filter(
        lambda value: value not in (1, 2)
    ),
)
def test_elf_class_and_endianness_invalid_values_are_rejected(
    valid_elf_bytes: bytes,
    tmp_path: Path,
    position: int,
    replacement: int,
) -> None:
    mutated = bytearray(valid_elf_bytes)
    mutated[position] = replacement

    assert _load_candidate(tmp_path, bytes(mutated)) is None


@given(
    st.integers(min_value=0, max_value=63),
    st.integers(min_value=0, max_value=255),
)
def test_elf_header_field_mutations_fail_closed(
    valid_elf_bytes: bytes,
    tmp_path: Path,
    position: int,
    replacement: int,
) -> None:
    if replacement == valid_elf_bytes[position]:
        return
    mutated = bytearray(valid_elf_bytes)
    mutated[position] = replacement

    table = _load_candidate(tmp_path, bytes(mutated))

    if table is not None:
        assert all(symbol.address >= 0 for symbol in table.symbols)


@given(st.binary(max_size=128))
def test_arbitrary_bytes_never_escape_symbol_table_error(
    valid_elf_bytes: bytes, tmp_path: Path, raw: bytes
) -> None:
    del valid_elf_bytes  # The fixture is only needed to keep the module layout.
    table = _load_candidate(tmp_path, raw)

    if table is not None:
        assert all(symbol.name for symbol in table.symbols)


@given(st.integers(min_value=0, max_value=64))
def test_header_truncations_are_rejected(
    valid_elf_bytes: bytes, tmp_path: Path, cut: int
) -> None:
    assert _load_candidate(tmp_path, valid_elf_bytes[:cut]) is None


@given(st.integers(min_value=0, max_value=1_000_000))
def test_arbitrary_truncations_are_rejected(
    valid_elf_bytes: bytes, tmp_path: Path, sample: int
) -> None:
    cut = sample % len(valid_elf_bytes)

    assert _load_candidate(tmp_path, valid_elf_bytes[:cut]) is None
