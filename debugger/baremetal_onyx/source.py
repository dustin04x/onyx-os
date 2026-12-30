"""DWARF line-table lookup and safe source-file loading.

This module turns a live instruction address into a :class:`view.SourceLocation`
using the kernel ELF's DWARF line program, and reads source files only from
inside an explicitly configured source root.  Paths containing ``..``, paths
escaping the root (including through symlinks), oversized files and undecodable
content are rejected or sanitised; nothing here fabricates target data.
"""

from __future__ import annotations

import os
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from elftools.elf.elffile import ELFFile

from .errors import SourceError
from .view import SourceLocation

MAX_SOURCE_BYTES = 1 << 20
_SOURCE_CACHE_SIZE = 16


@dataclass(frozen=True)
class LineEntry:
    address: int
    end_sequence: bool
    path: str
    line: int
    column: int | None


def _decode_bytes(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    return str(value)


def _file_path(
    header: object,
    file_index: int,
    directories: tuple[str, ...],
    comp_dir: str,
    version: int,
) -> str:
    """Resolve a DWARF file index to a path string.

    DWARF>=5 folds the compilation directory into ``include_directory`` at
    index 0 and uses a 0-based ``dir_index``, so ``dir_index`` indexes
    ``directories`` directly. DWARF<=4 keeps ``comp_dir`` separate and uses a
    1-based ``dir_index`` into ``directories`` (0 means ``comp_dir``).
    """
    entries = getattr(header, "file_entry", ()) or ()
    if file_index <= 0 or file_index > len(entries):
        return ""
    entry = entries[file_index - 1]
    name = _decode_bytes(getattr(entry, "name", "") or "")
    if not name or os.path.isabs(name):
        return name
    dir_index = int(getattr(entry, "dir_index", 0) or 0)
    if version >= 5:
        directory = directories[dir_index] if 0 <= dir_index < len(directories) else ""
    elif dir_index == 0:
        directory = comp_dir
    elif 1 <= dir_index <= len(directories):
        directory = directories[dir_index - 1]
    else:
        directory = ""
    if not directory:
        return name
    return os.path.normpath(os.path.join(directory, name))


def _parse_elf_lines(path: str | Path) -> tuple[LineEntry, ...]:
    try:
        with open(path, "rb") as stream:
            try:
                elf = ELFFile(stream)
            except Exception as exc:
                raise SourceError(f"cannot parse ELF file {path}: {exc}", cause=exc) from exc
            if not elf.has_dwarf_info():
                raise SourceError(f"ELF has no DWARF debug information: {path}")
            try:
                dwarfinfo = elf.get_dwarf_info()
                units = list(dwarfinfo.iter_CUs())
            except Exception as exc:
                raise SourceError(
                    f"cannot parse DWARF sections in {path}: {exc}", cause=exc
                ) from exc
            entries: list[LineEntry] = []
            for cu in units:
                try:
                    program = dwarfinfo.line_program_for_CU(cu)
                except Exception:
                    continue
                if program is None:
                    continue
                header = program.header
                version = int(getattr(header, "version", 4) or 4)
                comp_dir = _decode_bytes(getattr(header, "comp_dir", "") or "")
                raw_dirs = getattr(header, "include_directory", ()) or ()
                directories = tuple(_decode_bytes(item) for item in raw_dirs)
                try:
                    raw_entries = list(program.get_entries())
                except Exception:
                    continue
                for item in raw_entries:
                    state = getattr(item, "state", None)
                    if state is None:
                        continue
                    try:
                        address = int(state.address)
                    except (TypeError, ValueError):
                        continue
                    file_index = int(getattr(state, "file", 0) or 0)
                    line = int(getattr(state, "line", 0) or 0)
                    column_value = int(getattr(state, "column", 0) or 0)
                    column = column_value if column_value > 0 else None
                    end_sequence = bool(getattr(state, "end_sequence", False))
                    entry_path = (
                        ""
                        if end_sequence
                        else _file_path(header, file_index, directories, comp_dir, version)
                    )
                    entries.append(
                        LineEntry(
                            address,
                            end_sequence,
                            entry_path,
                            line if not end_sequence else 0,
                            column if not end_sequence else None,
                        )
                    )
            if not entries:
                raise SourceError(f"ELF has no DWARF line-table entries: {path}")
            entries.sort(key=lambda item: item.address)
            return tuple(entries)
    except SourceError:
        raise
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise SourceError(f"cannot load source lines from {path}: {exc}", cause=exc) from exc
    except Exception as exc:
        raise SourceError(f"malformed DWARF line data in {path}: {exc}", cause=exc) from exc


class LineTable:
    """Sorted DWARF line-table entries with address -> SourceLocation lookup."""

    def __init__(self, entries: tuple[LineEntry, ...]) -> None:
        self._entries = tuple(sorted(entries, key=lambda item: item.address))

    @classmethod
    def from_elf(cls, path: str | Path) -> LineTable:
        return cls(_parse_elf_lines(path))

    def __len__(self) -> int:
        return len(self._entries)

    def lookup(self, address: int) -> SourceLocation | None:
        if not self._entries:
            return None
        lo, hi = 0, len(self._entries)
        while lo < hi:
            mid = (lo + hi) // 2
            if self._entries[mid].address <= address:
                lo = mid + 1
            else:
                hi = mid
        index = lo - 1
        if index < 0:
            return None
        entry = self._entries[index]
        if entry.end_sequence or not entry.path or entry.line <= 0:
            return None
        return SourceLocation(entry.path, entry.line, entry.column)


class SourceLoader:
    """Read source files confined to ``root`` with a small bounded LRU cache.

    Relative paths are resolved against ``root``.  Absolute paths are accepted
    only when their real path stays inside ``root``.  Symlink escapes are
    rejected via ``os.path.realpath`` comparison.
    """

    def __init__(self, root: str | Path, *, max_bytes: int = MAX_SOURCE_BYTES) -> None:
        self._root = os.path.realpath(os.fspath(root))
        # ``os.path.join("/", "x")`` yields "/x" but "/"+os.sep is "//", which no
        # real path starts with; special-case the filesystem root so absolute
        # source paths under "/" are still confined correctly.
        self._root_with_sep = self._root if self._root == os.sep else self._root + os.sep
        self._max_bytes = max_bytes
        # Cache entries: resolved path -> (mtime_ns, size, lines). Invalidated
        # when the file's mtime or size changes so edits are reflected.
        self._cache: OrderedDict[str, tuple[int, int, tuple[str, ...]]] = OrderedDict()

    @property
    def root(self) -> str:
        return self._root

    def resolve(self, path: str) -> str:
        if not path or "\x00" in path:
            raise SourceError("invalid source path")
        candidate = path if os.path.isabs(path) else os.path.join(self._root, path)
        resolved = os.path.realpath(candidate)
        if resolved != self._root and not resolved.startswith(self._root_with_sep):
            raise SourceError(f"source path escapes source root: {path}")
        return resolved

    def load(self, path: str) -> tuple[str, ...]:
        resolved = self.resolve(path)
        try:
            stat = os.stat(resolved)
        except OSError as exc:
            raise SourceError(f"cannot read source file {path}: {exc}", cause=exc) from exc
        cache_key = (stat.st_mtime_ns, stat.st_size)
        cached = self._cache.get(resolved)
        if cached is not None and cached[:2] == cache_key:
            self._cache.move_to_end(resolved)
            return cached[2]
        if stat.st_size > self._max_bytes:
            raise SourceError(
                f"source file too large ({stat.st_size} bytes > {self._max_bytes}): {path}"
            )
        try:
            with open(resolved, "rb") as stream:
                data = stream.read(self._max_bytes + 1)
        except OSError as exc:
            raise SourceError(f"cannot read source file {path}: {exc}", cause=exc) from exc
        if len(data) > self._max_bytes:
            raise SourceError(f"source file too large: {path}")
        lines = tuple(data.decode("utf-8", errors="replace").splitlines())
        self._cache[resolved] = (cache_key[0], cache_key[1], lines)
        if len(self._cache) > _SOURCE_CACHE_SIZE:
            self._cache.popitem(last=False)
        return lines
