"""Real QEMU process harness for BAREMETAL: ONYX integration tests.

Starts the actual ISO under QEMU with a GDB stub and a serial log file,
waits for the kernel's serial marker, and always tears down the process
group. No target facts are simulated here.
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ISO = REPO_ROOT / "build" / "onyx.iso"
DEFAULT_MARKER = "workload started"


class QemuStartError(RuntimeError):
    """QEMU failed to start, boot, or expose its marker."""


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _terminate_process_group(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=2.0)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


@dataclass
class QemuInstance:
    """A running QEMU target. Always construct via ``QemuHarness.start()``."""

    process: subprocess.Popen[bytes]
    host: str
    port: int
    serial_log: Path
    stderr_log: Path
    marker: str

    def serial_text(self) -> str:
        try:
            return self.serial_log.read_text(errors="replace")
        except FileNotFoundError:
            return ""

    def diagnostics(self) -> str:
        stderr = ""
        try:
            stderr = self.stderr_log.read_text(errors="replace")
        except FileNotFoundError:
            pass
        return (
            f"qemu exit status: {self.process.poll()}\n"
            f"serial log ({self.serial_log}):\n{self.serial_text()}\n"
            f"qemu stderr ({self.stderr_log}):\n{stderr}"
        )

    def stop(self) -> None:
        _terminate_process_group(self.process)


class QemuHarness:
    """Launch and manage one QEMU instance for an integration test."""

    def __init__(
        self,
        *,
        iso: Path | None = None,
        marker: str = DEFAULT_MARKER,
        qemu_binary: str | None = None,
        accel: str = "tcg,thread=single",
        boot_timeout: float = 15.0,
        work_dir: Path | None = None,
    ) -> None:
        self.iso = Path(iso) if iso is not None else DEFAULT_ISO
        self.marker = marker
        self.qemu_binary = qemu_binary or shutil.which("qemu-system-x86_64") or "qemu-system-x86_64"
        self.accel = accel
        self.boot_timeout = boot_timeout
        self.work_dir = (
            Path(work_dir) if work_dir is not None else REPO_ROOT / "build" / "test-logs"
        )
        self.instance: QemuInstance | None = None

    def _validate(self) -> None:
        if not self.iso.is_file():
            raise QemuStartError(f"ISO not found: {self.iso}. Build it first with `make iso`.")
        if shutil.which(self.qemu_binary) is None and not Path(self.qemu_binary).is_file():
            raise QemuStartError(
                f"QEMU binary not found: {self.qemu_binary}. Install qemu-system-x86_64."
            )

    def _command(self, port: int, serial_log: Path) -> list[str]:
        return [
            self.qemu_binary,
            "-M",
            "q35",
            "-m",
            "128M",
            "-accel",
            self.accel,
            "-display",
            "none",
            "-monitor",
            "none",
            "-nic",
            "none",
            "-no-reboot",
            "-boot",
            "d",
            "-cdrom",
            str(self.iso),
            "-serial",
            f"file:{serial_log}",
            "-gdb",
            f"tcp:127.0.0.1:{port}",
        ]

    def _wait_for_marker(self, instance: QemuInstance) -> None:
        deadline = time.monotonic() + self.boot_timeout
        want = instance.marker.casefold()
        while time.monotonic() < deadline:
            if instance.process.poll() is not None:
                raise QemuStartError(
                    f"QEMU exited before serial marker {instance.marker!r}.\n{instance.diagnostics()}"
                )
            if want in instance.serial_text().casefold():
                return
            time.sleep(0.02)
        raise QemuStartError(
            f"Timed out after {self.boot_timeout:.1f}s waiting for serial marker "
            f"{instance.marker!r}.\n{instance.diagnostics()}"
        )

    def start(self) -> QemuInstance:
        self._validate()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        stamp = f"{os.getpid()}-{time.monotonic_ns()}"
        serial_log = self.work_dir / f"qemu-{stamp}-serial.log"
        stderr_log = self.work_dir / f"qemu-{stamp}-stderr.log"
        port = _free_loopback_port()
        with stderr_log.open("wb") as stderr_file:
            process = subprocess.Popen(
                self._command(port, serial_log),
                stdout=subprocess.DEVNULL,
                stderr=stderr_file,
                start_new_session=True,
            )
        instance = QemuInstance(
            process=process,
            host="127.0.0.1",
            port=port,
            serial_log=serial_log,
            stderr_log=stderr_log,
            marker=self.marker,
        )
        self.instance = instance
        try:
            self._wait_for_marker(instance)
        except BaseException:
            instance.stop()
            raise
        return instance

    def stop(self) -> None:
        if self.instance is not None:
            self.instance.stop()
            self.instance = None

    def __enter__(self) -> QemuInstance:
        return self.start()

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        self.stop()
