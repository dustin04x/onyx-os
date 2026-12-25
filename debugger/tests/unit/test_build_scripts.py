from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = REPO_ROOT / "scripts"


@pytest.mark.parametrize("script_name", ["run_serial.sh", "run_debug.sh"])
def test_debug_scripts_reject_symlinked_log_parent(
    script_name: str, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    build = repo / "build"
    build.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.log"
    victim.write_text("do not delete", encoding="utf-8")
    (build / "logs").symlink_to(outside, target_is_directory=True)
    iso = build / "onyx.iso"
    iso.write_bytes(b"test ISO")
    kernel = build / "kernel.elf"
    kernel.write_bytes(b"test ELF")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_qemu = fake_bin / "qemu-system-x86_64"
    fake_qemu.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_qemu.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "SERIAL_LOG": "build/logs/victim.log",
        "PYTHON": "/bin/true",
    }
    if script_name == "run_serial.sh":
        command = [
            "sh",
            str(SCRIPTS / script_name),
            str(iso),
            "build/logs/victim.log",
            "ok",
            "1",
        ]
    else:
        command = [
            "sh",
            str(SCRIPTS / script_name),
            str(iso),
            str(kernel),
            "127.0.0.1",
            "1234",
        ]

    result = subprocess.run(
        command,
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )

    assert result.returncode != 0
    assert victim.read_text(encoding="utf-8") == "do not delete"
    assert "symlink" in result.stderr.lower() or "unsafe" in result.stderr.lower()


def test_make_iso_rejects_symlinked_build_root_before_stage_delete(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "outside"
    build = repo / "build"
    stage = outside / "isodir"
    scripts = repo / "scripts"
    kernel_dir = repo / "kernel"
    limine_dir = REPO_ROOT / "third_party" / "limine"
    fake_bin = tmp_path / "fake-bin"
    for directory in (repo, outside, stage, scripts, kernel_dir, fake_bin):
        directory.mkdir(parents=True, exist_ok=True)

    sentinel = stage / "victim"
    sentinel.write_text("do not delete")
    build.symlink_to(outside, target_is_directory=True)
    (outside / "kernel.elf").write_text("dummy ELF")
    (kernel_dir / "limine.conf").write_text("dummy config")
    (scripts / "verify_limine.sh").write_text(
        (SCRIPTS / "verify_limine.sh").read_text()
    )
    fake_xorriso = fake_bin / "xorriso"
    fake_xorriso.write_text("#!/bin/sh\nexit 1\n")
    fake_xorriso.chmod(0o755)

    env = os.environ.copy()
    env["BUILD_DIR"] = "build"
    env["LIMINE_DIR"] = str(limine_dir)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    result = subprocess.run(
        ["sh", str(SCRIPTS / "make_iso.sh")],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
    )

    assert result.returncode != 0
    assert sentinel.read_text() == "do not delete"
    assert "symlink" in result.stderr.lower() or "unsafe" in result.stderr.lower()
