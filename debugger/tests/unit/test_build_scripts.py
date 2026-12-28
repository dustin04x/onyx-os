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


def _write_fake_qemu(bin_dir: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    fake_qemu = bin_dir / "qemu-system-x86_64"
    fake_qemu.write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$@" > "$QEMU_ARGS_OUT"\n'
        'while [ "$#" -gt 0 ]; do\n'
        '    if [ "$1" = "-serial" ]; then\n'
        '        log=${2#file:}\n'
        '        printf \'serial boot OK\\n\' > "$log"\n'
        '    fi\n'
        '    shift\n'
        'done\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake_qemu.chmod(0o755)
    return fake_qemu


def test_check_kvm_probe_reports_actionable_results(tmp_path: Path) -> None:
    cpuinfo_vmx = tmp_path / "cpuinfo-vmx"
    cpuinfo_vmx.write_text("processor\t: 0\nflags\t\t: fpu sse2 vmx\n", encoding="utf-8")
    cpuinfo_novirt = tmp_path / "cpuinfo-plain"
    cpuinfo_novirt.write_text("processor\t: 0\nflags\t\t: fpu sse2\n", encoding="utf-8")
    regular_device = tmp_path / "not-a-char-device"
    regular_device.write_text("x", encoding="utf-8")

    def probe(device: str, cpuinfo: Path) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "KVM_DEVICE": device,
            "KVM_CPUINFO": str(cpuinfo),
        }
        return subprocess.run(
            ["sh", str(SCRIPTS / "check_kvm.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    missing = probe(str(tmp_path / "missing-kvm"), cpuinfo_vmx)
    assert missing.returncode != 0
    assert "KVM unavailable" in missing.stderr
    assert "run-serial" in missing.stderr

    not_char = probe(str(regular_device), cpuinfo_vmx)
    assert not_char.returncode != 0
    assert "character device" in not_char.stderr

    no_virt = probe("/dev/null", cpuinfo_novirt)
    assert no_virt.returncode != 0
    assert "vmx/svm" in no_virt.stderr

    ok = probe("/dev/null", cpuinfo_vmx)
    assert ok.returncode == 0, ok.stderr


def test_run_serial_accel_defaults_and_explicit_kvm(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "build" / "logs").mkdir(parents=True)
    iso = repo / "build" / "onyx.iso"
    iso.write_bytes(b"fake ISO")
    fake_bin = tmp_path / "bin"
    _write_fake_qemu(fake_bin)
    args_out = tmp_path / "qemu-args.txt"
    cpuinfo_vmx = tmp_path / "cpuinfo-vmx"
    cpuinfo_vmx.write_text("processor\t: 0\nflags\t\t: fpu vmx\n", encoding="utf-8")
    cpuinfo_plain = tmp_path / "cpuinfo-plain"
    cpuinfo_plain.write_text("processor\t: 0\nflags\t\t: fpu\n", encoding="utf-8")

    base_env = os.environ.copy()
    base_env.pop("QEMU_ACCEL", None)
    base_env["PATH"] = f"{fake_bin}{os.pathsep}{base_env.get('PATH', '')}"
    base_env["QEMU_ARGS_OUT"] = str(args_out)
    base_env["KVM_CPUINFO"] = str(cpuinfo_vmx)

    def run(extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        if args_out.exists():
            args_out.unlink()
        env = {**base_env, **extra_env}
        return subprocess.run(
            [
                "sh",
                str(SCRIPTS / "run_serial.sh"),
                str(iso),
                "build/logs/serial.log",
                "serial boot OK",
                "1",
            ],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    default = run({})
    assert default.returncode == 0, default.stderr
    default_args = args_out.read_text(encoding="utf-8").splitlines()
    accel_index = default_args.index("-accel")
    assert default_args[accel_index + 1] == "tcg,thread=single"

    bad = run({"QEMU_ACCEL": "tcg; evil"})
    assert bad.returncode != 0
    assert "unsupported QEMU_ACCEL" in bad.stderr
    assert not args_out.exists()

    missing_kvm = run({"QEMU_ACCEL": "kvm", "KVM_DEVICE": str(tmp_path / "no-kvm")})
    assert missing_kvm.returncode != 0
    assert "KVM unavailable" in missing_kvm.stderr
    assert not args_out.exists(), "explicit KVM request must not fall back to TCG"

    no_virt = run(
        {
            "QEMU_ACCEL": "kvm",
            "KVM_DEVICE": "/dev/null",
            "KVM_CPUINFO": str(cpuinfo_plain),
        }
    )
    assert no_virt.returncode != 0
    assert "vmx/svm" in no_virt.stderr
    assert not args_out.exists()

    kvm = run({"QEMU_ACCEL": "kvm", "KVM_DEVICE": "/dev/null"})
    assert kvm.returncode == 0, kvm.stderr
    kvm_args = args_out.read_text(encoding="utf-8").splitlines()
    kvm_accel_index = kvm_args.index("-accel")
    assert kvm_args[kvm_accel_index + 1] == "kvm"


def test_run_serial_uefi_missing_firmware_fails_before_qemu(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "build" / "logs").mkdir(parents=True)
    iso = repo / "build" / "onyx.iso"
    iso.write_bytes(b"fake ISO")
    fake_bin = tmp_path / "bin"
    _write_fake_qemu(fake_bin)
    args_out = tmp_path / "qemu-args.txt"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "QEMU_ARGS_OUT": str(args_out),
        "ONYX_BOOT_MODE": "uefi",
        "ONYX_OVMF_FIRMWARE": str(tmp_path / "missing.fd"),
    }
    result = subprocess.run(
        [
            "sh",
            str(SCRIPTS / "run_serial.sh"),
            str(iso),
            "build/logs/serial-uefi.log",
            "serial boot OK",
            "1",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode != 0
    assert "OVMF" in result.stderr or "UEFI" in result.stderr
    assert not args_out.exists()


def test_make_usb_validates_and_copies_hybrid_image(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "build").mkdir(parents=True)
    iso = repo / "build" / "onyx.iso"

    def make_image(path: Path, *, signature: bool, partition: bool) -> None:
        data = bytearray(2048)
        if partition:
            data[446] = 0x80
            data[447:450] = b"\x01\x02\x00"
        if signature:
            data[510] = 0x55
            data[511] = 0xAA
        path.write_bytes(bytes(data))

    def run(iso_env: str = "build/onyx.iso", img_env: str = "build/onyx-usb.img"):
        env = {**os.environ, "ISO": iso_env, "USB_IMG": img_env}
        return subprocess.run(
            ["sh", str(SCRIPTS / "make_usb.sh")],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    missing = run()
    assert missing.returncode != 0
    assert "missing ISO" in missing.stderr

    make_image(iso, signature=False, partition=True)
    bad_sig = run()
    assert bad_sig.returncode != 0
    assert "MBR boot signature" in bad_sig.stderr
    assert not (repo / "build" / "onyx-usb.img").exists()

    make_image(iso, signature=True, partition=False)
    bad_table = run()
    assert bad_table.returncode != 0
    assert "partition table" in bad_table.stderr

    outside = run(img_env=str(tmp_path / "outside.img"))
    assert outside.returncode != 0
    assert "outside build/" in outside.stderr

    make_image(iso, signature=True, partition=True)
    ok = run()
    assert ok.returncode == 0, ok.stderr
    image = repo / "build" / "onyx-usb.img"
    assert image.read_bytes() == iso.read_bytes()


def test_find_ovmf_explicit_overrides(tmp_path: Path) -> None:
    firmware = tmp_path / "OVMF.fd"
    firmware.write_bytes(b"fw")
    vars_file = tmp_path / "OVMF_VARS.fd"
    vars_file.write_bytes(b"vars")
    code_file = tmp_path / "OVMF_CODE.fd"
    code_file.write_bytes(b"code")

    def find(env_extra: dict[str, str]) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "ONYX_OVMF_FIRMWARE": "",
            "ONYX_OVMF_CODE": "",
            "ONYX_OVMF_VARS": "",
            **env_extra,
        }
        return subprocess.run(
            ["sh", str(SCRIPTS / "find_ovmf.sh")],
            env=env,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )

    combined = find({"ONYX_OVMF_FIRMWARE": str(firmware)})
    assert combined.returncode == 0
    assert combined.stdout.strip() == f"bios {firmware}"

    split = find(
        {"ONYX_OVMF_CODE": str(code_file), "ONYX_OVMF_VARS": str(vars_file)}
    )
    assert split.returncode == 0
    assert split.stdout.strip() == f"pflash {code_file} {vars_file}"

    only_code = find({"ONYX_OVMF_CODE": str(code_file)})
    assert only_code.returncode != 0
    assert "both ONYX_OVMF_CODE and ONYX_OVMF_VARS" in only_code.stderr

    missing = find({"ONYX_OVMF_FIRMWARE": str(tmp_path / "missing.fd")})
    assert missing.returncode != 0
    assert "not found" in missing.stderr


def test_all_shell_scripts_have_valid_posix_syntax() -> None:
    scripts = sorted(SCRIPTS.glob("*.sh"))
    assert scripts
    for script in scripts:
        result = subprocess.run(
            ["sh", "-n", str(script)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        assert result.returncode == 0, f"{script.name}: {result.stderr}"


def test_makefile_and_ci_wiring() -> None:
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "QEMU_ACCEL ?= tcg,thread=single" in makefile
    for target in (
        "usb",
        "run-serial-kvm",
        "run-serial-uefi",
        "run-debug-kvm",
        "debug-kvm",
    ):
        assert any(
            line.startswith(f"{target}:") for line in makefile.splitlines()
        ), f"Makefile is missing target {target}"

    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    for needle in (
        "make verify",
        "qemu-system-x86",
        "xorriso",
        "ovmf",
        "requirements-dev.txt",
        "actions/checkout@",
    ):
        assert needle in workflow, f"ci.yml is missing {needle}"


def test_find_ovmf_explicit_whitespace_and_comma_rejection(tmp_path: Path) -> None:
    base_env = {
        **os.environ,
        "ONYX_OVMF_FIRMWARE": "",
        "ONYX_OVMF_CODE": "",
        "ONYX_OVMF_VARS": "",
    }

    space = {**base_env, "ONYX_OVMF_FIRMWARE": "/path/with space/OVMF.fd"}
    result = subprocess.run(
        ["sh", str(SCRIPTS / "find_ovmf.sh")],
        env=space,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode != 0
    assert "whitespace or commas" in result.stderr

    comma = {
        **base_env,
        "ONYX_OVMF_CODE": "/a,b",
        "ONYX_OVMF_VARS": "/c,d",
    }
    result = subprocess.run(
        ["sh", str(SCRIPTS / "find_ovmf.sh")],
        env=comma,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode != 0
    assert "whitespace or commas" in result.stderr


def test_makefile_timeouts_and_delete_on_error() -> None:
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "SERIAL_TIMEOUT ?= 8" in makefile
    assert "UEFI_SERIAL_TIMEOUT ?= 15" in makefile
    assert ".DELETE_ON_ERROR:" in makefile


def test_ci_uploads_both_log_directories() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert "build/logs" in workflow
    assert "build/test-logs" in workflow


def test_qemu_stderr_surfaced_on_run_debug_failure(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "build" / "logs").mkdir(parents=True)
    iso = repo / "build" / "onyx.iso"
    iso.write_bytes(b"fake ISO")
    kernel = repo / "build" / "kernel.elf"
    kernel.write_bytes(b"fake ELF")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_qemu = fake_bin / "qemu-system-x86_64"
    fake_qemu.write_text(
        "#!/bin/sh\necho 'qemu: catastrophic failure' >&2\nexit 1\n",
        encoding="utf-8",
    )
    fake_qemu.chmod(0o755)

    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "PYTHON": "/bin/true",
    }
    result = subprocess.run(
        [
            "sh",
            str(SCRIPTS / "run_debug.sh"),
            str(iso),
            str(kernel),
            "127.0.0.1",
            "1234",
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert "catastrophic failure" in combined or "QEMU exited" in combined


def test_ipv6_gdb_endpoint_is_bracketed(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "build").mkdir(parents=True)
    iso = repo / "build" / "onyx.iso"
    iso.write_bytes(b"fake ISO")
    args_out = tmp_path / "qemu-args.txt"

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_qemu = fake_bin / "qemu-system-x86_64"
    fake_qemu.write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$QEMU_ARGS_OUT\"\nexit 0\n",
        encoding="utf-8",
    )
    fake_qemu.chmod(0o755)

    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "ISO": str(iso),
        "GDB_HOST": "::1",
        "GDB_PORT": "1234",
        "QEMU_ACCEL": "tcg,thread=single",
        "QEMU_ARGS_OUT": str(args_out),
    }
    result = subprocess.run(
        ["sh", str(SCRIPTS / "run_qemu_debug.sh")],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    args = args_out.read_text(encoding="utf-8").splitlines()
    assert "-gdb" in args
    gdb_index = args.index("-gdb")
    assert args[gdb_index + 1] == "tcp:[::1]:1234"


def test_make_iso_atomic_cleanup_on_xorriso_failure(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "build").mkdir(parents=True)
    (repo / "kernel").mkdir()
    (repo / "kernel" / "limine.conf").write_text("timeout=2\n", encoding="utf-8")
    (repo / "user").mkdir()
    (repo / "user" / "hello.txt").write_bytes(b"hi")
    (repo / "build" / "kernel.elf").write_bytes(b"elf")
    (repo / "build" / "user.elf").write_bytes(b"elf")

    limine_dir = tmp_path / "limine"
    limine_dir.mkdir()
    for name in (
        "BOOTX64.EFI",
        "limine-bios.sys",
        "limine-bios-cd.bin",
        "limine-uefi-cd.bin",
        "limine.c",
        "limine-bios-hdd.h",
        "Makefile",
        "LICENSE",
    ):
        source = REPO_ROOT / "third_party" / "limine" / name
        (limine_dir / name).write_bytes(source.read_bytes())
    (limine_dir / "limine").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (limine_dir / "limine").chmod(0o755)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_xorriso = fake_bin / "xorriso"
    fake_xorriso.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    fake_xorriso.chmod(0o755)

    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "BUILD_DIR": "build",
        "ISO": str(repo / "build" / "onyx.iso"),
        "KERNEL_ELF": str(repo / "build" / "kernel.elf"),
        "USER_ELF": str(repo / "build" / "user.elf"),
        "HELLO_TXT": str(repo / "user" / "hello.txt"),
        "LIMINE_DIR": str(limine_dir),
    }
    result = subprocess.run(
        ["sh", str(SCRIPTS / "make_iso.sh")],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0, result.stderr
    build = repo / "build"
    assert not any(
        p.name.startswith("onyx.iso.tmp.") for p in build.iterdir()
    ), "leftover temporary ISO after failed build"
    assert not (build / "onyx.iso").exists(), "partial ISO left after failed build"
