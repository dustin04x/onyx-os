"""Shared unit-test fixtures.

The DWARF fixture is compiled by the host C compiler into a temporary ELF so
the real pyelftools parsing and expression evaluation code runs without needing
a built kernel image. Each test supplies its own controlled target memory.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

DWARF_FIXTURE_SOURCE = r"""
#include <stdint.h>

struct Point {
    int x;
    int y;
};

union Value {
    int i;
    unsigned int u;
};

struct Point g_point = {3, -4};
union Value g_union = {.i = 9};
int g_signed = -12345;
unsigned int g_unsigned = 4000000000u;
_Bool g_bool = 1;
char g_char = 'A';
int g_array[4] = {1, 2, 3, 4};
int g_matrix[2][3] = {{1, 2, 3}, {4, 5, 6}};
int *g_ptr = &g_signed;
const char *g_text = "hi";
struct Point *g_point_ptr = &g_point;
static int g_static = 77;

int compute(int a, int b)
{
    int local = a + b + 3;
    int arr[3] = {a, b, local};
    {
        int inner = local * 2;
        return inner + arr[0];
    }
}

int main(void)
{
    return compute(5, 7);
}
"""


@pytest.fixture(scope="session")
def dwarf_fixture_factory(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """Compile the DWARF fixture ELF once per requested variant."""
    base = tmp_path_factory.mktemp("dwarf-fixture")
    source = base / "fixture.c"
    source.write_text(DWARF_FIXTURE_SOURCE)
    compiler = shutil.which("gcc") or shutil.which("cc")
    if compiler is None:
        pytest.fail("a C compiler is required for the DWARF unit tests")
    cache: dict[tuple[object, ...], Path] = {}

    def build(
        name: str = "v5",
        *,
        dwarf_version: int = 5,
        optimization: str = "-O0",
        strip: bool = False,
        extra: tuple[str, ...] = (),
    ) -> Path:
        key = (name, dwarf_version, optimization, strip, extra)
        cached = cache.get(key)
        if cached is not None:
            return cached
        output = base / f"fixture-{name}"
        command = [
            compiler,
            "-g",
            f"-gdwarf-{dwarf_version}",
            optimization,
            "-fno-pic",
            "-no-pie",
            *extra,
            str(source),
            "-o",
            str(output),
        ]
        if strip:
            command.insert(1, "-s")
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            pytest.fail(
                f"failed to compile DWARF fixture with {command!r}:\n"
                f"{result.stdout}\n{result.stderr}"
            )
        cache[key] = output
        return output

    return build
