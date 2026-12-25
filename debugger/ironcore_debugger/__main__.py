"""Command-line entrypoint for the IRONCORE debugger."""

from __future__ import annotations

import argparse
import asyncio

from .ui.app import IroncoreApp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ironcore_debugger")
    parser.add_argument("--kernel", required=True, help="path to the kernel ELF")
    parser.add_argument("--host", default="127.0.0.1", help="GDB stub host")
    parser.add_argument("--port", type=int, default=1234, help="GDB stub port")
    parser.add_argument(
        "--no-connect",
        action="store_true",
        help="start disconnected; use F4/r to connect",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()

    from .controller import Controller

    controller = Controller(kernel=args.kernel, host=args.host, port=args.port)
    app = IroncoreApp(controller, auto_connect=not args.no_connect)
    app.run()


if __name__ == "__main__":
    main()
