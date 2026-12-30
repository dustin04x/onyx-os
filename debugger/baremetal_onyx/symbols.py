"""ELF function symbol loading and lookup.

This module is pure host-side analysis: it reads an ELF file with pyelftools and
exposes an immutable :class:`SymbolTable`.  It never talks to the target, a UI,
or any socket.  Symbols come exclusively from ``.symtab`` entries whose type is
``STT_FUNC`` or ``STT_OBJECT`` and which are defined (not ``SHN_UNDEF``).
Function symbols drive lookup/disassembly/CFG/unwind; object symbols describe
global/static data objects for live value inspection.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile


class SymbolTableError(Exception):
    """Raised when an ELF file cannot be loaded as a symbol table."""


@dataclass(frozen=True)
class Symbol:
    """A function symbol from an ELF ``.symtab``."""

    name: str
    address: int
    size: int

    @property
    def end(self) -> int:
        """Exclusive end address of the symbol range (``address + size``)."""
        return self.address + self.size

    @property
    def has_range(self) -> bool:
        """True when this symbol has a positive size and can define a range."""
        return self.size > 0

    def contains(self, address: int) -> bool:
        """Return True if ``address`` is in ``[address, address + size)``.

        Size-zero symbols never contain an address.
        """
        return self.size > 0 and self.address <= address < self.end


@dataclass(frozen=True)
class ObjectSymbolEntry:
    """A global/static data object symbol from an ELF ``.symtab``."""

    name: str
    address: int
    size: int

    @property
    def end(self) -> int:
        return self.address + self.size


@dataclass(frozen=True)
class SymbolRef:
    """A resolved address relative to a symbol."""

    symbol: Symbol
    offset: int
    exact: bool

    @property
    def label(self) -> str:
        if self.exact or self.offset == 0:
            return self.symbol.name
        return f"{self.symbol.name}+0x{self.offset:x}"


def _parse_elf_functions(path: Path) -> tuple[Symbol, ...]:
    if not path.exists():
        raise SymbolTableError(f"ELF file not found: {path}")
    if not path.is_file():
        raise SymbolTableError(f"ELF path is not a regular file: {path}")

    try:
        with path.open("rb") as stream:
            elf = ELFFile(stream)
            symtab = elf.get_section_by_name(".symtab")
            if symtab is None or not hasattr(symtab, "iter_symbols"):
                raise SymbolTableError(
                    f"no .symtab section in {path} (file may be stripped)"
                )

            symbols: list[Symbol] = []
            for entry in symtab.iter_symbols():
                info = entry["st_info"]
                if info["type"] != "STT_FUNC":
                    continue
                if entry["st_shndx"] == "SHN_UNDEF":
                    continue
                name = entry.name
                if not name:
                    # Unnamed function symbols cannot be addressed by name and
                    # are useless for a debugger's symbol lookup.
                    continue
                address = int(entry["st_value"])
                size = int(entry["st_size"])
                if size < 0:
                    size = 0
                symbols.append(Symbol(name=name, address=address, size=size))
    except SymbolTableError:
        raise
    except FileNotFoundError as exc:
        raise SymbolTableError(f"ELF file not found: {path}") from exc
    except IsADirectoryError as exc:
        raise SymbolTableError(f"ELF path is not a regular file: {path}") from exc
    except PermissionError as exc:
        raise SymbolTableError(f"cannot read ELF file {path}: {exc}") from exc
    except OSError as exc:
        raise SymbolTableError(f"cannot read ELF file {path}: {exc}") from exc
    except (ELFError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise SymbolTableError(f"not a valid ELF file: {path}: {exc}") from exc

    return tuple(symbols)



def _parse_elf_objects(path: Path) -> tuple[ObjectSymbolEntry, ...]:
    if not path.exists():
        raise SymbolTableError(f"ELF file not found: {path}")
    if not path.is_file():
        raise SymbolTableError(f"ELF path is not a regular file: {path}")

    try:
        with path.open("rb") as stream:
            elf = ELFFile(stream)
            symtab = elf.get_section_by_name(".symtab")
            if symtab is None or not hasattr(symtab, "iter_symbols"):
                raise SymbolTableError(
                    f"no .symtab section in {path} (file may be stripped)"
                )

            objects: list[ObjectSymbolEntry] = []
            for entry in symtab.iter_symbols():
                info = entry["st_info"]
                if info["type"] != "STT_OBJECT":
                    continue
                if entry["st_shndx"] == "SHN_UNDEF":
                    continue
                name = entry.name
                if not name:
                    continue
                address = int(entry["st_value"])
                size = int(entry["st_size"])
                if size < 0:
                    size = 0
                objects.append(ObjectSymbolEntry(name=name, address=address, size=size))
    except SymbolTableError:
        raise
    except FileNotFoundError as exc:
        raise SymbolTableError(f"ELF file not found: {path}") from exc
    except IsADirectoryError as exc:
        raise SymbolTableError(f"ELF path is not a regular file: {path}") from exc
    except PermissionError as exc:
        raise SymbolTableError(f"cannot read ELF file {path}: {exc}") from exc
    except OSError as exc:
        raise SymbolTableError(f"cannot read ELF file {path}: {exc}") from exc
    except (ELFError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise SymbolTableError(f"not a valid ELF file: {path}: {exc}") from exc

    return tuple(objects)


class SymbolTable:
    """Immutable, address-sorted collection of ELF function symbols."""

    def __init__(
        self,
        symbols: Iterable[Symbol] = (),
        object_symbols: Iterable[ObjectSymbolEntry] = (),
    ) -> None:
        self._symbols: tuple[Symbol, ...] = tuple(
            sorted(symbols, key=lambda sym: (sym.address, sym.name, sym.size))
        )
        self._object_symbols: tuple[ObjectSymbolEntry, ...] = tuple(
            sorted(object_symbols, key=lambda sym: (sym.address, sym.name, sym.size))
        )
        by_name: dict[str, list[Symbol]] = {}
        by_address: dict[int, list[Symbol]] = {}
        for symbol in self._symbols:
            by_name.setdefault(symbol.name, []).append(symbol)
            by_address.setdefault(symbol.address, []).append(symbol)
        self._by_name = {name: tuple(items) for name, items in by_name.items()}
        self._by_address = {
            address: tuple(items) for address, items in by_address.items()
        }

    @classmethod
    def from_elf(cls, path: str | os.PathLike[str]) -> SymbolTable:
        """Load function and object symbols from an ELF file's ``.symtab``."""
        return cls(
            _parse_elf_functions(Path(path)),
            _parse_elf_objects(Path(path)),
        )

    @property
    def symbols(self) -> tuple[Symbol, ...]:
        """All symbols, sorted by address (then name and size)."""
        return self._symbols

    @property
    def object_symbols(self) -> tuple[ObjectSymbolEntry, ...]:
        """All data-object symbols, sorted by address (then name and size)."""
        return self._object_symbols

    def __iter__(self) -> Iterator[Symbol]:
        return iter(self._symbols)

    def __len__(self) -> int:
        return len(self._symbols)

    def lookup_name(self, name: str) -> Symbol | None:
        """Return the symbol exactly named ``name``, or None.

        If duplicate names exist, a symbol with a positive size at the lowest
        address wins (then larger size, then name ordering).
        """
        candidates = self._by_name.get(name)
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda sym: (sym.size == 0, sym.address, -sym.size, sym.name),
        )

    def exact(self, address: int) -> Symbol | None:
        """Return a symbol whose start address is exactly ``address``.

        Size-zero function symbols are included.  If several symbols share the
        address, a positive-size symbol wins, then the larger size.
        """
        candidates = self._by_address.get(address)
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda sym: (sym.size == 0, -sym.size, sym.name),
        )

    def containing(self, address: int) -> Symbol | None:
        """Return the sized symbol containing ``address``, or None.

        Only symbols with ``size > 0`` and ``start <= address < start + size``
        qualify.  If ranges overlap, the narrowest range wins (then the highest
        start, then name ordering).
        """
        matches = [sym for sym in self._symbols if sym.contains(address)]
        if not matches:
            return None
        return min(
            matches,
            key=lambda sym: (sym.size, -sym.address, sym.name),
        )

    def nearest(self, address: int) -> Symbol | None:
        """Return the nearest symbol at or below ``address``.

        An exact start-address match is preferred (including size-zero
        symbols).  Otherwise the symbol with the greatest start address
        ``<= address`` is returned; if ``address`` is before every symbol, None
        is returned.  This is a floor lookup, not an absolute-distance search.
        """
        exact = self.exact(address)
        if exact is not None:
            return exact
        best: Symbol | None = None
        for symbol in self._symbols:
            if symbol.address > address:
                break
            if best is None or symbol.address > best.address:
                best = symbol
        return best

    def resolve(self, address: int) -> SymbolRef | None:
        """Resolve ``address`` to an exact symbol or containing symbol + offset.

        Exact symbols (including size-zero symbols) yield offset 0 and
        ``exact=True``.  Otherwise a sized containing symbol yields
        ``exact=False`` and the offset from its start.  Returns None when
        ``address`` is not inside any known function.
        """
        exact = self.exact(address)
        if exact is not None:
            return SymbolRef(symbol=exact, offset=0, exact=True)
        containing = self.containing(address)
        if containing is not None:
            return SymbolRef(
                symbol=containing,
                offset=address - containing.address,
                exact=False,
            )
        return None


def load_symbol_table(path: str | os.PathLike[str]) -> SymbolTable:
    """Convenience wrapper for :meth:`SymbolTable.from_elf`."""
    return SymbolTable.from_elf(path)
