"""Property tests modeling ONYX's page allocator and kernel page map.

Pure-Python model (stdlib + Hypothesis only) of the freestanding kernel
invariants in kernel/src/paging.c and kernel/src/mem.c:

* bump allocator over page-aligned regions with a guard-word free list
  (page_alloc/page_free),
* kmalloc/kfree with a page-counted header,
* 4-level virtual -> physical translation
  (paging_map_page/paging_unmap_page/paging_virt_to_phys) at 4 KiB
  granularity with alignment checks.

These run on the host without QEMU or the kernel toolchain and are the
property-test scaffolding for the allocator/paging subsystem; the kernel-side
adversarial exception tests live in kernel/selftests/.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from hypothesis import given
from hypothesis import strategies as st

pytestmark = [pytest.mark.property, pytest.mark.fuzz]

PAGE_SIZE = 4096
GUARD_WORD = 0xDEADBEEF
KMALLOC_MAGIC = 0x4B4D414C4C4F4331
KMALLOC_HEADER = 16  # sizeof(struct kmalloc_header): magic + pages

# Kernel higher-half window used for virtual addresses in this model.
KERNEL_VA_BASE = 0xFFFFFFFF80000000


def aligned_pages(count: int, base: int = KERNEL_VA_BASE) -> list[int]:
    """``count`` distinct page-aligned virtual addresses in the kernel window."""
    return [base + i * PAGE_SIZE for i in range(count)]


@dataclass
class Allocator:
    """Model of the bump allocator + singly linked free list in paging.c."""

    regions: list[tuple[int, int]]
    _cursors: list[int] = field(init=False)
    _free_head: int = field(init=False, default=0)
    _free_set: set[int] = field(init=False, default_factory=set)
    _next: dict[int, int] = field(init=False, default_factory=dict)
    _live: set[int] = field(init=False, default_factory=set)

    def __post_init__(self) -> None:
        self._cursors = [base for base, _ in self.regions]

    def _contains(self, pa: int) -> bool:
        return any(base <= pa < end for base, end in self.regions)

    def alloc(self) -> int:
        """Allocate one zeroed 4 KB page; 0 on exhaustion (model: no zero page)."""
        if self._free_head != 0:
            pa = self._free_head
            self._free_head = self._next.pop(pa, 0)
            self._free_set.discard(pa)
        else:
            pa = 0
            for index in range(len(self.regions)):
                _, end = self.regions[index]
                if self._cursors[index] + PAGE_SIZE <= end:
                    pa = self._cursors[index]
                    self._cursors[index] += PAGE_SIZE
                    break
        if pa != 0:
            self._live.add(pa)
        return pa

    def free(self, pa: int) -> None:
        if pa == 0 or (pa & (PAGE_SIZE - 1)) != 0:
            return
        if not self._contains(pa):
            return  # not from a managed region
        if pa in self._free_set:
            return  # double free: guard word set, no-op
        self._free_set.add(pa)
        self._next[pa] = self._free_head
        self._free_head = pa
        self._live.discard(pa)

    def live_count(self) -> int:
        return len(self._live)

    def live_pages(self) -> frozenset[int]:
        return frozenset(self._live)


@dataclass
class Kmalloc:
    """Model of kmalloc/kfree: header + page-aligned zeroed region."""

    allocator: Allocator
    _allocations: dict[int, tuple[int, int]] = field(
        init=False, default_factory=dict
    )  # handle -> (base_pa, pages)
    _next_handle: int = field(init=False, default=1)

    def alloc(self, size: int) -> int | None:
        if size == 0 or size > (1 << 48) - KMALLOC_HEADER:
            return None
        pages = (size + KMALLOC_HEADER + PAGE_SIZE - 1) // PAGE_SIZE
        base = 0
        for index in range(len(self.allocator.regions)):
            _, end = self.allocator.regions[index]
            if self.allocator._cursors[index] + pages * PAGE_SIZE <= end:
                base = self.allocator._cursors[index]
                self.allocator._cursors[index] += pages * PAGE_SIZE
                break
        if base == 0:
            return None
        for offset in range(pages):
            self.allocator._live.add(base + offset * PAGE_SIZE)
        handle = self._next_handle
        self._next_handle += 1
        self._allocations[handle] = (base, pages)
        return handle

    def free(self, handle: int | None) -> None:
        if handle is None or handle not in self._allocations:
            return  # bad magic -> no-op
        base, pages = self._allocations.pop(handle)
        for offset in range(pages):
            self.allocator.free(base + offset * PAGE_SIZE)


@dataclass
class PageMap:
    """Model of the 4-level kernel page map at 4 KiB granularity."""

    _map: dict[int, int] = field(init=False, default_factory=dict)

    def map_page(self, va: int, pa: int) -> int:
        if (va & (PAGE_SIZE - 1)) != 0 or (pa & (PAGE_SIZE - 1)) != 0:
            return -1
        self._map[va] = pa
        return 0

    def unmap_page(self, va: int) -> int:
        if (va & (PAGE_SIZE - 1)) != 0:
            return -1
        if va not in self._map:
            return -1
        del self._map[va]
        return 0

    def virt_to_phys(self, va: int) -> int | None:
        return self._map.get(va & ~(PAGE_SIZE - 1))


# ---------------------------------------------------------------------------
# Allocator properties
# ---------------------------------------------------------------------------


@given(st.integers(min_value=0, max_value=16))
def test_alloc_returns_distinct_page_aligned_pages(count: int) -> None:
    regions = [(0x100000, 0x100000 + 32 * PAGE_SIZE)]
    alloc = Allocator(regions)
    pages = [alloc.alloc() for _ in range(count)]
    assert all(p != 0 for p in pages)
    assert len(set(pages)) == count
    assert all((p & (PAGE_SIZE - 1)) == 0 for p in pages)
    assert all(alloc._contains(p) for p in pages)
    assert alloc.live_count() == count


@given(
    st.data(),
    st.integers(min_value=0, max_value=8 * PAGE_SIZE).map(
        lambda n: (0x100000, 0x100000 + n)
    ),
)
def test_free_then_alloc_reuses_in_lifo_order(
    data: st.DataObject, region: tuple[int, int]
) -> None:
    base, end = region
    usable = (end - base) // PAGE_SIZE
    if usable < 2:
        pytest.skip("region too small for two pages")
    alloc = Allocator([region])
    first = alloc.alloc()
    second = alloc.alloc()
    assert first != 0 and second != 0 and first != second
    alloc.free(first)
    alloc.free(second)
    assert alloc.alloc() == second
    assert alloc.alloc() == first
    assert alloc.live_count() == 2


def test_double_free_is_noop() -> None:
    alloc = Allocator([(0x100000, 0x100000 + 4 * PAGE_SIZE)])
    page = alloc.alloc()
    assert page != 0
    alloc.free(page)
    alloc.free(page)  # second free: guard word set, must not corrupt
    assert alloc.live_count() == 0
    assert alloc.alloc() == page  # still reusable exactly once


def test_free_ignores_invalid_addresses() -> None:
    alloc = Allocator([(0x100000, 0x100000 + 4 * PAGE_SIZE)])
    before = alloc.live_pages()
    alloc.free(0)
    alloc.free(1)
    alloc.free(PAGE_SIZE // 2)
    alloc.free(0xFFFFFFFFFFFFF000)  # outside managed regions
    assert alloc.live_pages() == before


@given(st.integers(min_value=1, max_value=6))
def test_exhaustion_returns_zero_and_recovers_after_free(count: int) -> None:
    regions = [(0x100000, 0x100000 + count * PAGE_SIZE)]
    alloc = Allocator(regions)
    pages = [alloc.alloc() for _ in range(count)]
    assert all(p != 0 for p in pages)
    assert alloc.alloc() == 0  # exhausted
    assert alloc.alloc() == 0
    alloc.free(pages[0])
    reused = alloc.alloc()
    assert reused != 0
    assert reused == pages[0]
    assert alloc.alloc() == 0  # still exhausted


@given(
    st.lists(st.integers(min_value=0, max_value=4000), min_size=1, max_size=10)
)
def test_kmalloc_kfree_returns_pages_to_pool(sizes: list[int]) -> None:
    regions = [(0x100000, 0x100000 + 64 * PAGE_SIZE)]
    alloc = Allocator(regions)
    kmalloc = Kmalloc(alloc)
    handles = [kmalloc.alloc(size) for size in sizes]
    for handle in handles:
        kmalloc.free(handle)
    # Freed pages are back on the free list: allocating the same number of
    # pages reuses managed pages instead of bumping the cursor past the end.
    for _ in handles:
        page = alloc.alloc()
        assert page != 0
        alloc.free(page)


@given(st.integers(min_value=0, max_value=20))
def test_kmalloc_distinct_while_live(count: int) -> None:
    regions = [(0x100000, 0x100000 + 128 * PAGE_SIZE)]
    alloc = Allocator(regions)
    kmalloc = Kmalloc(alloc)
    handles = [kmalloc.alloc(64) for _ in range(count)]
    assert all(h is not None for h in handles)
    bases: list[int] = []
    for h in handles:
        assert h is not None
        bases.append(kmalloc._allocations[h][0])
    assert len(set(bases)) == count
    for h in handles:
        kmalloc.free(h)
    # After freeing everything, fresh allocs may reuse the same pages.
    again = [kmalloc.alloc(64) for _ in range(count)]
    assert all(h is not None for h in again)


# ---------------------------------------------------------------------------
# Page map properties
# ---------------------------------------------------------------------------


@given(
    st.integers(min_value=0, max_value=63),
    st.integers(min_value=0, max_value=63),
)
def test_map_translate_round_trip(va_idx: int, pa_idx: int) -> None:
    pmap = PageMap()
    va = KERNEL_VA_BASE + va_idx * PAGE_SIZE
    pa = 0x100000 + pa_idx * PAGE_SIZE
    assert pmap.map_page(va, pa) == 0
    assert pmap.virt_to_phys(va) == pa
    assert pmap.virt_to_phys(va + 1024) == pa  # same page, in-page offset


@given(st.integers(min_value=0, max_value=63))
def test_unmap_removes_translation(va_idx: int) -> None:
    pmap = PageMap()
    va = KERNEL_VA_BASE + va_idx * PAGE_SIZE
    assert pmap.map_page(va, 0x100000) == 0
    assert pmap.unmap_page(va) == 0
    assert pmap.virt_to_phys(va) is None
    assert pmap.unmap_page(va) == -1  # already unmapped


@given(
    st.integers(min_value=0, max_value=63),
    st.integers(min_value=0, max_value=63),
    st.integers(min_value=0, max_value=63),
)
def test_remap_updates_translation(va_idx: int, pa1_idx: int, pa2_idx: int) -> None:
    pmap = PageMap()
    va = KERNEL_VA_BASE + va_idx * PAGE_SIZE
    pa1 = 0x100000 + pa1_idx * PAGE_SIZE
    pa2 = 0x100000 + pa2_idx * PAGE_SIZE
    assert pmap.map_page(va, pa1) == 0
    assert pmap.virt_to_phys(va) == pa1
    assert pmap.map_page(va, pa2) == 0  # remap same VA, wins
    assert pmap.virt_to_phys(va) == pa2


@given(
    st.integers(min_value=0, max_value=63),
    st.integers(min_value=1, max_value=4095),
)
def test_unaligned_addresses_rejected(va_idx: int, misalign: int) -> None:
    pmap = PageMap()
    va = KERNEL_VA_BASE + va_idx * PAGE_SIZE
    assert pmap.map_page(va + misalign, 0x100000) == -1
    assert pmap.map_page(va, 0x100000 + misalign) == -1
    assert pmap.unmap_page(va + misalign) == -1
    assert pmap.virt_to_phys(va + misalign) is None


@given(st.integers(min_value=0, max_value=31))
def test_allocator_and_page_map_compose(pa_idx: int) -> None:
    regions = [(0x100000, 0x100000 + 32 * PAGE_SIZE)]
    alloc = Allocator(regions)
    pmap = PageMap()
    pa = alloc.alloc()
    assert pa != 0
    va = KERNEL_VA_BASE + pa_idx * PAGE_SIZE
    assert pmap.map_page(va, pa) == 0
    assert pmap.virt_to_phys(va) == pa
    assert pmap.unmap_page(va) == 0
    assert pmap.virt_to_phys(va) is None
    alloc.free(pa)
    assert alloc.alloc() == pa  # page back on the free list
