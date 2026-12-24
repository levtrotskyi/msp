import argparse
import asyncio
import io
from pathlib import Path

import pytest

from msp_async.protocol import MSPDirection, MSPFrame, MSPParser, MSPVersion
from msp_async.proxy import (
    AutomaticResponse,
    FrameRouter,
    ProxyConfigurationError,
    build_parser,
    configure_automatic_responses,
    encode_response_payload,
    load_automatic_responses,
    parse_udp_endpoint,
)


class DatagramSink:
    def __init__(self) -> None:
        self.datagrams: list[bytes] = []

    def sendto(self, data: bytes) -> None:
        self.datagrams.append(data)


@pytest.mark.parametrize(
    "value, expected",
    [
        ("127.0.0.1:9000", ("127.0.0.1", 9000)),
        ("example.test:1", ("example.test", 1)),
        ("[::1]:65535", ("::1", 65535)),
    ],
)
def test_parse_udp_endpoint(value: str, expected: tuple[str, int]) -> None:
    assert parse_udp_endpoint(value) == expected


@pytest.mark.parametrize(
    "value", ["localhost", ":12", "host:0", "host:65536", "host:x", "[::1"]
)
def test_parse_udp_endpoint_rejects_invalid_values(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_udp_endpoint(value)


def test_load_responses_supports_structured_codecs_and_raw_hex(tmp_path: Path) -> None:
    config = tmp_path / "responses.yaml"
    config.write_text(
        """
MSP_API_VERSION:
  MSP_API_VERSION:
    protocol_version: 0
    api_major: 1
    api_minor: 47
MSP2_GET_TEXT:
  65535: "01 aa ff"
""",
        encoding="utf-8",
    )

    responses = load_automatic_responses(config)

    assert responses[1] == AutomaticResponse(1, 1, b"\x00\x01\x2f")
    assert responses[0x3006] == AutomaticResponse(0x3006, 0xFFFF, b"\x01\xaa\xff")


def test_load_responses_supports_same_command_shorthand(tmp_path: Path) -> None:
    config = tmp_path / "responses.yaml"
    config.write_text(
        """
MSP_API_VERSION:
  protocol_version: 0
  api_major: 1
  api_minor: 48
MSP_FC_VARIANT: "42 54 46 4c"
""",
        encoding="utf-8",
    )

    responses = load_automatic_responses(config)

    assert responses[1] == AutomaticResponse(1, 1, b"\x00\x01\x30")
    assert responses[2] == AutomaticResponse(2, 2, b"BTFL")


def test_load_responses_accepts_yaml_sequence_and_empty_file(tmp_path: Path) -> None:
    config = tmp_path / "responses.yaml"
    config.write_text(
        "- MSP_FC_VARIANT: {MSP_FC_VARIANT: '42 54 46 4c'}\n",
        encoding="utf-8",
    )
    assert load_automatic_responses(config)[2].payload == b"BTFL"
    config.write_text("", encoding="utf-8")
    assert load_automatic_responses(config) == {}


@pytest.mark.parametrize(
    "document, message",
    [
        ("scalar", "mapping or list"),
        ("- MSP_API_VERSION: {}", "invalid structured payload"),
        ("MSP_UNKNOWN: {MSP_API_VERSION: ''}", "invalid request command"),
        ("MSP_API_VERSION: {MSP_API_VERSION: nope}", "must be hexadecimal"),
    ],
)
def test_load_responses_rejects_invalid_documents(
    tmp_path: Path, document: str, message: str
) -> None:
    config = tmp_path / "responses.yaml"
    config.write_text(document, encoding="utf-8")
    with pytest.raises(ProxyConfigurationError, match=message):
        load_automatic_responses(config)


def test_structured_payload_without_reply_encoder_explains_hex_fallback() -> None:
    with pytest.raises(ProxyConfigurationError, match="hexadecimal string"):
        encode_response_payload(4, {"board_identifier": "TEST"})


def test_frame_router_writes_wire_datagram_and_stdout_summary() -> None:
    udp = DatagramSink()
    stream = io.StringIO()
    router = FrameRouter(udp, stream)  # type: ignore[arg-type]
    frame = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b"")

    router.route("RX", frame)

    assert MSPParser().feed(udp.datagrams[0]) == [frame]
    assert stream.getvalue() == "RX $M< MSP_API_VERSION (1)\n"


def test_debug_router_decodes_known_frame_with_wire_details() -> None:
    udp = DatagramSink()
    stream = io.StringIO()
    router = FrameRouter(udp, stream, debug=True)  # type: ignore[arg-type]

    router.route(
        "RX",
        MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 1, b"\x00\x01\x30"),
    )

    output = stream.getvalue()
    assert "DEBUG flags=0x00 length=3 wire=24 4d 3e" in output
    assert "ApiVersion(protocol_version=0, api_major=1, api_minor=48)" in output


def test_debug_router_marks_unrecognized_frames_on_stdout() -> None:
    udp = DatagramSink()
    stream = io.StringIO()
    router = FrameRouter(udp, stream, debug=True)  # type: ignore[arg-type]

    router.route(
        "RX",
        MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 0x2222, b"\xaa", flags=3),
    )

    assert (
        "DEBUG UNRECOGNIZED command=8738 flags=0x03 length=1 wire="
        in stream.getvalue()
    )


def test_proxy_parser_keeps_defaults_and_accepts_debug() -> None:
    args = build_parser().parse_args(["--debug"])
    assert args.port is None
    assert args.udp == ("127.0.0.1", 12345)
    assert args.responses is None
    assert args.baud == 115200
    assert args.debug is True


def test_configured_response_routes_and_returns_selected_reply() -> None:
    async def scenario() -> None:
        handlers: dict[int, object] = {}

        class Client:
            def register_request_handler(
                self, command: int, callback: object, **kwargs: object
            ) -> None:
                handlers[command] = callback

        udp = DatagramSink()
        stream = io.StringIO()
        router = FrameRouter(udp, stream)  # type: ignore[arg-type]
        configure_automatic_responses(
            Client(),
            {1: AutomaticResponse(1, 2, b"BTFL")},
            router,
        )
        request = MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b"")
        result = await handlers[1](request)  # type: ignore[operator]

        assert result.command == 2
        assert result.payload == b"BTFL"
        assert result.version is MSPVersion.V1
        assert MSPParser().feed(udp.datagrams[0]) == [
            MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 2, b"BTFL")
        ]
        assert stream.getvalue().startswith("TX $M> MSP_FC_VARIANT")

    asyncio.run(scenario())
