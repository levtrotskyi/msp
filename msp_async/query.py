"""Command-line utility for issuing one MSP request.

This replaces BFT's former synchronous query module and can be run as
``python -m msp_async.query`` or through the ``msp-query`` console script.
"""

from __future__ import annotations

import argparse
import asyncio
import pprint
import sys
from collections.abc import Callable, Sequence
from typing import TextIO

from serial.tools import list_ports

from .codecs import decode_bft_reply
from .commands import MSP2Cmd, MSPCmd
from .protocol import MSPVersion
from .session.exceptions import MSPConnectionError


def usb_port() -> str:
    """Return the first USB serial device, matching the BFT utility policy."""

    ports = [port for port in list_ports.comports() if port.vid is not None]
    if not ports:
        raise MSPConnectionError("no USB serial device found")
    return ports[0].device


def parse_command(value: str) -> int:
    """Parse a decimal, hexadecimal, ``MSP_*``, or ``MSP2_*`` command."""

    if value.startswith(("0x", "0X")):
        try:
            return int(value, 16)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(
                "argument not recognized as valid MSP command"
            ) from exc
    if value.isdecimal():
        return int(value)

    enum = MSP2Cmd if value.startswith("MSP2_") else MSPCmd
    member = enum.__members__.get(value)
    if member is None:
        raise argparse.ArgumentTypeError(
            "argument not recognized as valid MSP command"
        )
    return member.value


def parse_payload(value: str) -> bytes:
    """Parse whitespace-separated or contiguous hexadecimal request bytes."""

    try:
        return bytes.fromhex(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("payload must be hexadecimal bytes") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run an MSP command on an MSP peer")
    parser.add_argument(
        "command",
        nargs="?",
        type=parse_command,
        help="command name or number (decimal or 0x-prefixed)",
    )
    parser.add_argument(
        "--list", action="store_true", help="list known MSP commands with brief descriptions"
    )
    parser.add_argument(
        "port", nargs="?", help="USB serial port (auto-detected if omitted)"
    )
    parser.add_argument(
        "--payload", "-p", type=parse_payload, default=b"", help="hexadecimal request payload"
    )
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--timeout", type=float, default=2.0)
    parser.add_argument(
        "--hex", action="store_true", help="print raw response payload as hexadecimal bytes"
    )
    return parser


async def query_payload(
    command: int,
    port: str | None = None,
    *,
    payload: bytes = b"",
    baudrate: int = 115200,
    timeout: float = 2.0,
    client_factory: Callable[..., object] | None = None,
) -> bytes:
    """Issue one request and return its opaque response payload."""

    if client_factory is None:
        # Delayed import keeps command parsing and help usable without opening
        # or initializing a serial transport.
        from . import MSPClient

        client_factory = MSPClient
    device = port or usb_port()
    version = MSPVersion.V2 if command > 0xFF else MSPVersion.V1
    client = client_factory(
        port=device,
        baudrate=baudrate,
        reset_input_buffer_on_connect=True,
    )
    async with client:  # type: ignore[attr-defined]
        frame = await client.request_raw(  # type: ignore[attr-defined]
            command=command,
            payload=payload,
            version=version,
            timeout=timeout,
        )
    return frame.payload


def print_response(
    command: int,
    payload: bytes,
    *,
    hexadecimal: bool = False,
    stream: TextIO = sys.stdout,
) -> None:
    """Render a raw or BFT-compatible decoded response."""

    if hexadecimal:
        stream.write(payload.hex(" ") + "\n")
    else:
        pprint.pprint(object=decode_bft_reply(command, payload), stream=stream)


async def async_main(
    args: argparse.Namespace,
    *,
    client_factory: Callable[..., object] | None = None,
    stream: TextIO = sys.stdout,
) -> None:
    payload = await query_payload(
        args.command,
        args.port,
        payload=args.payload,
        baudrate=args.baud,
        timeout=args.timeout,
        client_factory=client_factory,
    )
    print_response(args.command, payload, hexadecimal=args.hex, stream=stream)


def main(argv: Sequence[str] | None = None) -> None:
    """Run the one-shot query CLI."""

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.list:
        if args.command is not None:
            parser.error("--list cannot be combined with a command")
        enums = (MSPCmd, MSP2Cmd)
        width = max(len(name) for enum in enums for name in enum.__members__)
        for enum in enums:
            for name, member in enum.__members__.items():
                print(f"{name:<{width}}  0x{member.value:04X}  {member.description}")
        return
    if args.command is None:
        parser.error("a command is required unless --list is used")
    asyncio.run(async_main(args))


if __name__ == "__main__":
    main()
