"""Monitor a serial MSP stream and mirror frames to UDP and stdout."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

import yaml

from .codecs import (
    ApiVersion,
    CodecContext,
    CodecRegistry,
    FCVariant,
    FCVersion,
    Status,
    MSPCodecError,
    create_default_registry,
)
from .commands import MSP2Cmd, MSPCmd
from .protocol import MSPDirection, MSPFrame, MSPVersion, encode_frame
from .query import parse_command, usb_port
from .session import MSPHandlerResult

UDPEndpoint = tuple[str, int]


class ProxyConfigurationError(ValueError):
    """Raised when a proxy endpoint or automatic-response file is invalid."""


@dataclass(frozen=True, slots=True)
class AutomaticResponse:
    request_command: int
    response_command: int
    payload: bytes


_REPLY_MODELS = {
    int(MSPCmd.MSP_API_VERSION): ApiVersion,
    int(MSPCmd.MSP_FC_VARIANT): FCVariant,
    int(MSPCmd.MSP_FC_VERSION): FCVersion,
    int(MSPCmd.MSP_STATUS): Status,
}


def parse_udp_endpoint(value: str) -> UDPEndpoint:
    """Parse ``HOST:PORT``, including bracketed IPv6 host names."""

    if value.startswith("["):
        closing = value.find("]")
        if closing < 0 or value[closing + 1 : closing + 2] != ":":
            raise argparse.ArgumentTypeError("UDP endpoint must be HOST:PORT")
        host, port_text = value[1:closing], value[closing + 2 :]
    else:
        host, separator, port_text = value.rpartition(":")
        if not separator:
            raise argparse.ArgumentTypeError("UDP endpoint must be HOST:PORT")
    try:
        port = int(port_text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("UDP port must be an integer") from exc
    if not host or not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("UDP endpoint must contain a host and port 1..65535")
    return host, port


def _command(value: object, location: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ProxyConfigurationError(f"{location} command must be a name or integer")
    if isinstance(value, int):
        command = value
    else:
        try:
            command = parse_command(value)
        except argparse.ArgumentTypeError as exc:
            raise ProxyConfigurationError(f"invalid {location} command {value!r}") from exc
    if not 0 <= command <= 0xFFFF:
        raise ProxyConfigurationError(f"{location} command must be in range 0..65535")
    return command


def _entries(document: object) -> list[tuple[object, object]]:
    if isinstance(document, Mapping):
        return list(document.items())
    if isinstance(document, list):
        entries: list[tuple[object, object]] = []
        for index, item in enumerate(document):
            if not isinstance(item, Mapping) or len(item) != 1:
                raise ProxyConfigurationError(
                    f"automatic response item {index} must contain exactly one request"
                )
            entries.extend(item.items())
        return entries
    raise ProxyConfigurationError("automatic responses must be a mapping or list")


def _structured_value(command: int, value: object) -> object:
    model = _REPLY_MODELS.get(command)
    if model is None or not isinstance(value, Mapping):
        return value
    values = dict(value)
    if model is Status and isinstance(values.get("flight_mode_flags_extra"), str):
        try:
            values["flight_mode_flags_extra"] = bytes.fromhex(
                values["flight_mode_flags_extra"]
            )
        except ValueError as exc:
            raise ProxyConfigurationError(
                "STATUS flight_mode_flags_extra must be hexadecimal bytes"
            ) from exc
    try:
        return model(**values)
    except (TypeError, ValueError) as exc:
        raise ProxyConfigurationError(
            f"invalid structured payload for {_command_name(command)}: {exc}"
        ) from exc


def encode_response_payload(
    command: int,
    value: object,
    *,
    registry: CodecRegistry | None = None,
) -> bytes:
    """Encode a structured codec value, or parse a raw hexadecimal string."""

    if isinstance(value, str):
        try:
            return bytes.fromhex(value)
        except ValueError as exc:
            raise ProxyConfigurationError(
                f"raw payload for {_command_name(command)} must be hexadecimal"
            ) from exc
    registry = registry or create_default_registry()
    version = MSPVersion.V2 if command > 0xFF else MSPVersion.V1
    try:
        codec = registry.get(command, CodecContext(protocol_version=version))
        return codec.encode_reply(_structured_value(command, value))
    except ProxyConfigurationError:
        raise
    except Exception as exc:
        raise ProxyConfigurationError(
            f"cannot encode structured payload for {_command_name(command)}: {exc}; "
            "use a hexadecimal string for commands without a reply encoder"
        ) from exc


def load_automatic_responses(
    path: str | Path,
    *,
    registry: CodecRegistry | None = None,
) -> dict[int, AutomaticResponse]:
    """Load ``REQUEST: {RESPONSE: PAYLOAD}`` entries from a YAML file."""

    try:
        document = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProxyConfigurationError(f"cannot load automatic responses: {exc}") from exc
    if document is None:
        return {}
    registry = registry or create_default_registry()
    responses: dict[int, AutomaticResponse] = {}
    for request_key, response_spec in _entries(document):
        request_command = _command(request_key, "request")
        if request_command in responses:
            raise ProxyConfigurationError(
                f"duplicate request command {_command_name(request_command)}"
            )
        # ``MSP_CMD: payload`` is shorthand for
        # ``MSP_CMD: {MSP_CMD: payload}``. A payload may be raw hex or a
        # structured mapping whose field names are not MSP command names.
        if isinstance(response_spec, str):
            response_spec = {request_key: response_spec}
        elif isinstance(response_spec, Mapping) and not _is_response_mapping(
            response_spec
        ):
            response_spec = {request_key: response_spec}

        if not isinstance(response_spec, Mapping) or len(response_spec) != 1:
            raise ProxyConfigurationError(
                f"response for {_command_name(request_command)} must contain exactly one command"
            )
        response_key, value = next(iter(response_spec.items()))
        response_command = _command(response_key, "response")
        responses[request_command] = AutomaticResponse(
            request_command,
            response_command,
            encode_response_payload(response_command, value, registry=registry),
        )
    return responses


def _is_response_mapping(value: Mapping[object, object]) -> bool:
    if len(value) != 1:
        return False
    key = next(iter(value))
    if isinstance(key, bool) or not isinstance(key, (str, int)):
        return False
    try:
        _command(key, "response")
    except ProxyConfigurationError:
        return False
    return True


def _command_name(command: int) -> str:
    enum = MSP2Cmd if command > 0xFF else MSPCmd
    try:
        return enum(command).name
    except ValueError:
        return str(command)


class FrameRouter:
    """Mirror logical frames as wire MSP datagrams and readable text lines."""

    def __init__(
        self,
        udp: asyncio.DatagramTransport,
        stream: TextIO = sys.stdout,
        *,
        debug: bool = False,
        registry: CodecRegistry | None = None,
    ) -> None:
        self._udp = udp
        self._stream = stream
        self._debug = debug
        self._registry = registry or create_default_registry()

    def route(self, label: str, frame: MSPFrame) -> None:
        wire = encode_frame(frame)
        self._udp.sendto(wire)
        payload = frame.payload.hex(" ") or ""
        if payload:
            payload = " " + payload
        self._stream.write(
            f"{label} {wire[:3].decode('ascii')} "
            f"{_command_name(frame.command)} ({frame.command}){payload}\n"
        )
        if self._debug:
            self._write_debug(frame, wire)
        self._stream.flush()

    def _write_debug(self, frame: MSPFrame, wire: bytes) -> None:
        if not _known_command(frame.command):
            self._stream.write(
                f"  DEBUG UNRECOGNIZED command={frame.command} "
                f"flags=0x{frame.flags:02x} length={len(frame.payload)} "
                f"wire={wire.hex(' ')}\n"
            )
            return
        decoded: object
        context = CodecContext(protocol_version=frame.version)
        try:
            codec = self._registry.get(frame.command, context)
            if frame.direction is MSPDirection.REQUEST:
                decoded = codec.decode_request(frame.payload)
            else:
                decoded = codec.decode_reply(frame.payload)
        except MSPCodecError as exc:
            decoded = f"<unavailable: {exc}>"
        self._stream.write(
            f"  DEBUG flags=0x{frame.flags:02x} length={len(frame.payload)} "
            f"wire={wire.hex(' ')} decoded={decoded!r}\n"
        )


def _known_command(command: int) -> bool:
    enum = MSP2Cmd if command > 0xFF else MSPCmd
    return command in enum._value2member_map_


def configure_automatic_responses(
    client: object,
    responses: Mapping[int, AutomaticResponse],
    router: FrameRouter,
) -> None:
    """Register YAML-defined reply handlers on an MSP client."""

    for response in responses.values():
        async def handler(
            request: MSPFrame,
            response: AutomaticResponse = response,
        ) -> MSPHandlerResult:
            version = MSPVersion.V2 if response.response_command > 0xFF else request.version
            reply = MSPFrame(
                version,
                MSPDirection.REPLY,
                response.response_command,
                response.payload,
                request.flags if version is MSPVersion.V2 else 0,
            )
            router.route("TX", reply)
            return MSPHandlerResult(
                payload=response.payload,
                version=version,
                command=response.response_command,
                flags=reply.flags,
            )

        client.register_request_handler(  # type: ignore[attr-defined]
            response.request_command,
            handler,
            version=MSPVersion.V2 if response.request_command > 0xFF else None,
        )


async def run_proxy(
    port: str | None,
    udp_endpoint: UDPEndpoint,
    *,
    responses: Mapping[int, AutomaticResponse] | None = None,
    baudrate: int = 115200,
    stream: TextIO = sys.stdout,
    client_factory: Callable[..., object] | None = None,
    stop_event: asyncio.Event | None = None,
    debug: bool = False,
) -> None:
    """Monitor one serial MSP connection until stopped or disconnected."""

    if client_factory is None:
        from . import MSPClient

        client_factory = MSPClient
    loop = asyncio.get_running_loop()
    udp, _ = await loop.create_datagram_endpoint(
        asyncio.DatagramProtocol,
        remote_addr=udp_endpoint,
    )
    router = FrameRouter(udp, stream, debug=debug)
    client = client_factory(port=port or usb_port(), baudrate=baudrate)
    configure_automatic_responses(client, responses or {}, router)

    async def monitor(frame: MSPFrame) -> None:
        router.route("RX", frame)

    client.subscribe_all(monitor)  # type: ignore[attr-defined]
    try:
        async with client:  # type: ignore[attr-defined]
            while client.connected and not (stop_event and stop_event.is_set()):  # type: ignore[attr-defined]
                await asyncio.sleep(0.1)
    finally:
        udp.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Monitor serial MSP traffic and mirror it to UDP and stdout"
    )
    parser.add_argument("port", nargs="?", help="serial port (auto-detected if omitted)")
    parser.add_argument(
        "--udp",
        # required=True,
        default="127.0.0.1:12345",
        type=parse_udp_endpoint,
        metavar="HOST:PORT",
        help="UDP monitoring destination",
    )
    parser.add_argument(
        "--responses",
        type=Path,
        metavar="FILE.yaml",
        help="automatic response definitions",
    )
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument(
        "--debug",
        action="store_true",
        help="show wire bytes, flags, decoded payloads, and unrecognized frames",
    )
    return parser


async def async_main(args: argparse.Namespace) -> None:
    responses = load_automatic_responses(args.responses) if args.responses else {}
    await run_proxy(
        args.port,
        args.udp,
        responses=responses,
        baudrate=args.baud,
        debug=args.debug,
    )


def main(argv: Sequence[str] | None = None) -> None:
    """Run the serial-to-UDP monitoring proxy CLI."""

    parser = build_parser()
    try:
        asyncio.run(async_main(parser.parse_args(argv)))
    except ProxyConfigurationError as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
