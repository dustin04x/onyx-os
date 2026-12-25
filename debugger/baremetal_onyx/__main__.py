"""Command-line entrypoint for the BAREMETAL: ONYX debugger."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .ui.app import OnyxApp


def _port(value: str) -> int:
    """Validate a TCP port argument is in range 1..65535."""
    try:
        port = int(value, 10)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid port: {value!r}") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"port out of range (1-65535): {port}")
    return port


def _kernel_path(value: str) -> Path:
    """Validate the kernel ELF path exists and is a readable regular file."""
    path = Path(value)
    if not path.exists():
        raise argparse.ArgumentTypeError(f"kernel ELF not found: {path}")
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"kernel ELF is not a regular file: {path}")
    if not os.access(path, os.R_OK):
        raise argparse.ArgumentTypeError(f"kernel ELF is not readable: {path}")
    return path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m baremetal_onyx",
        description="BAREMETAL: ONYX host debugger — raw GDB RSP client over QEMU.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"baremetal-onyx {__version__}",
    )
    parser.add_argument("--kernel", type=_kernel_path, required=True, help="path to the kernel ELF")
    parser.add_argument("--host", default="127.0.0.1", help="GDB stub host (default 127.0.0.1)")
    parser.add_argument("--port", type=_port, default=1234, help="GDB stub port (default 1234)")
    parser.add_argument(
        "--no-connect",
        action="store_true",
        help="start disconnected; use F4/r to connect",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if not args.host:
        parser.error("host must not be empty")

    from .controller import Controller

    controller = Controller(kernel=str(args.kernel), host=args.host, port=args.port)
    app = OnyxApp(controller, auto_connect=not args.no_connect)
    try:
        app.run()
    except KeyboardInterrupt:
        # Keep the exit clean when the user presses Ctrl-C at the TUI.
        sys.exit(130)


if __name__ == "__main__":
    main()
