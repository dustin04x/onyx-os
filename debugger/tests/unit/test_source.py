"""Unit tests for DWARF line-table lookup and safe source loading."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from baremetal_onyx.errors import SourceError
from baremetal_onyx.source import LineTable, SourceLoader
from baremetal_onyx.symbols import SymbolTable
from baremetal_onyx.view import SourceLocation


def test_line_table_resolves_fixture_function(dwarf_fixture_factory) -> None:  # type: ignore[no-untyped-def]
    path = dwarf_fixture_factory("source-v5", dwarf_version=5)
    table = LineTable.from_elf(path)
    symbols = SymbolTable.from_elf(path)
    compute = symbols.lookup_name("compute")
    assert compute is not None
    location = table.lookup(compute.address)
    assert location is not None
    assert location.is_available
    assert location.path.endswith("fixture.c")
    assert location.line >= 1
    assert len(table) > 0


def test_line_table_unknown_address_returns_none(dwarf_fixture_factory) -> None:  # type: ignore[no-untyped-def]
    path = dwarf_fixture_factory("source-v5", dwarf_version=5)
    table = LineTable.from_elf(path)
    assert table.lookup(0) is None
    assert table.lookup(0xFFFFFFFFFFFFFFFF) is None


def test_line_table_resolves_subdirectory_dwarf5(tmp_path: Path) -> None:
    """DWARF5 folds comp_dir into include_directory at index 0 and uses a
    0-based dir_index, so a file in a subdirectory must resolve under it.
    """
    import shutil
    import subprocess

    compiler = shutil.which("gcc") or shutil.which("cc")
    if compiler is None:
        pytest.skip("a C compiler is required")
    root = tmp_path / "root"
    sub = root / "sub"
    sub.mkdir(parents=True)
    source_text = (
        "int compute(int a, int b) {\n"
        "    int local = a + b;\n"
        "    return local;\n"
        "}\n"
        "int main(void) { return compute(1, 2); }\n"
    )
    (sub / "fixture.c").write_text(source_text, encoding="utf-8")
    output = sub / "fixture"
    result = subprocess.run(
        [
            compiler,
            "-g",
            "-gdwarf-5",
            "-O0",
            "-fno-pic",
            "-no-pie",
            "sub/fixture.c",
            "-o",
            "sub/fixture",
        ],
        capture_output=True,
        text=True,
        cwd=str(root),
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(f"failed to compile DWARF5 subdir fixture: {result.stderr}")
    table = LineTable.from_elf(str(output))
    symbols = SymbolTable.from_elf(str(output))
    compute = symbols.lookup_name("compute")
    assert compute is not None
    location = table.lookup(compute.address)
    assert location is not None and location.is_available
    assert location.path.endswith("sub/fixture.c"), location.path


def test_line_table_rejects_non_elf(tmp_path: Path) -> None:
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"not an elf")
    with pytest.raises(SourceError):
        LineTable.from_elf(bad)
    with pytest.raises(SourceError):
        LineTable.from_elf(tmp_path / "missing.elf")


def test_source_location_requires_path_and_line() -> None:
    assert not SourceLocation().is_available
    assert not SourceLocation("a.c", 0).is_available
    assert SourceLocation("a.c", 3).is_available
    with pytest.raises(ValueError):
        SourceLocation("a.c", -1)


def test_source_loader_reads_confined_files(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.c").write_text("line1\nline2\n", encoding="utf-8")
    sub = root / "sub"
    sub.mkdir()
    (sub / "b.c").write_text("b1\n", encoding="utf-8")
    loader = SourceLoader(root)
    assert loader.load("a.c") == ("line1", "line2")
    assert loader.load("sub/b.c") == ("b1",)
    assert loader.load(str(root / "a.c")) == ("line1", "line2")
    assert loader.root == os.path.realpath(root)


def test_source_loader_rejects_escape_and_symlink(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "secret.c"
    outside.write_text("secret\n", encoding="utf-8")
    loader = SourceLoader(root)
    with pytest.raises(SourceError):
        loader.load("../secret.c")
    with pytest.raises(SourceError):
        loader.load(str(outside))
    link = root / "link.c"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(SourceError):
        loader.load("link.c")


def test_source_loader_rejects_oversized_and_replaces_bad_utf8(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "big.c").write_bytes(b"x" * 64)
    loader = SourceLoader(root, max_bytes=16)
    with pytest.raises(SourceError):
        loader.load("big.c")
    (root / "bin.c").write_bytes(b"a\xffb\nc\n")
    small = SourceLoader(root)
    assert small.load("bin.c") == ("a\ufffdb", "c")
    with pytest.raises(SourceError):
        small.load("")


def test_source_loader_allows_absolute_paths_under_root_slash(tmp_path: Path) -> None:
    # root == "/" previously rejected every absolute path because "/"+os.sep is
    # "//", which no real path starts with. Absolute paths under "/" must be
    # confined correctly now.
    target = tmp_path / "src" / "a.c"
    target.parent.mkdir(parents=True)
    target.write_text("line one\nline two\n", encoding="utf-8")
    loader = SourceLoader(os.sep)
    assert loader.load(str(target)) == ("line one", "line two")


def test_source_loader_rejects_absolute_paths_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "secret.c"
    outside.write_text("secret\n", encoding="utf-8")
    loader = SourceLoader(root)
    with pytest.raises(SourceError):
        loader.load(str(outside))


def test_source_loader_cache_invalidated_on_content_change(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    target = root / "a.c"
    target.write_text("v1\n", encoding="utf-8")
    loader = SourceLoader(root)
    first = loader.load("a.c")
    assert first == ("v1",)

    # Same mtime/size -> cache hit.
    again = loader.load("a.c")
    assert again == ("v1",)

    # Content changes (size changes) -> cache invalidated.
    target.write_text("v2 line one\nv2 line two\n", encoding="utf-8")
    second = loader.load("a.c")
    assert second == ("v2 line one", "v2 line two")
