import argparse
import asyncio
import io
from types import SimpleNamespace

import pytest

from msp_async.commands import MSP2Cmd, MSPCmd
from msp_async.protocol import MSPDirection, MSPFrame, MSPVersion
from msp_async.query import (
    async_main,
    build_parser,
    main,
    parse_command,
    parse_payload,
    print_response,
    query_payload,
    usb_port,
)
from msp_async.session.exceptions import MSPConnectionError


@pytest.mark.parametrize(
    "value, expected",
    [
        ("MSP_API_VERSION", 1),
        ("MSP_STATUS", 101),
        ("MSP2_GET_TEXT", 0x3006),
        ("101", 101),
        ("0x3006", 0x3006),
        ("0XFF", 255),
    ],
)
def test_parse_command_accepts_names_decimal_and_hex(value: str, expected: int) -> None:
    assert parse_command(value) == expected


def test_parse_command_and_payload_report_argparse_errors() -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="valid MSP command"):
        parse_command("MSP_UNKNOWN")
    with pytest.raises(argparse.ArgumentTypeError, match="hexadecimal"):
        parse_payload("not-hex")
    assert parse_payload("01 aa FF") == b"\x01\xaa\xff"


def test_usb_port_selects_first_usb_device(monkeypatch: pytest.MonkeyPatch) -> None:
    ports = [
        SimpleNamespace(vid=None, device="/dev/ttyS0"),
        SimpleNamespace(vid=0x0483, device="/dev/ttyACM0"),
        SimpleNamespace(vid=0x1234, device="/dev/ttyUSB0"),
    ]
    monkeypatch.setattr("msp_async.query.list_ports.comports", lambda: ports)
    assert usb_port() == "/dev/ttyACM0"


def test_usb_port_rejects_missing_usb_device(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "msp_async.query.list_ports.comports",
        lambda: [SimpleNamespace(vid=None, device="/dev/ttyS0")],
    )
    with pytest.raises(MSPConnectionError, match="no USB serial device"):
        usb_port()


def test_query_payload_selects_wire_version_and_forwards_options() -> None:
    async def scenario() -> None:
        calls: list[dict[str, object]] = []

        class FakeClient:
            def __init__(self, **kwargs: object) -> None:
                calls.append(kwargs)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def request_raw(self, **kwargs: object) -> MSPFrame:
                calls.append(kwargs)
                return MSPFrame(
                    kwargs["version"],  # type: ignore[arg-type]
                    MSPDirection.REPLY,
                    kwargs["command"],  # type: ignore[arg-type]
                    b"response",
                )

        result = await query_payload(
            0x3006,
            "/dev/test",
            payload=b"request",
            baudrate=230400,
            timeout=3.5,
            client_factory=FakeClient,
        )
        assert result == b"response"
        assert calls[0] == {
            "port": "/dev/test",
            "baudrate": 230400,
            "reset_input_buffer_on_connect": True,
        }
        assert calls[1]["version"] is MSPVersion.V2
        assert calls[1]["payload"] == b"request"
        assert calls[1]["timeout"] == 3.5

    asyncio.run(scenario())


def test_query_payload_uses_v1_and_auto_detected_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        calls: list[dict[str, object]] = []

        class FakeClient:
            def __init__(self, **kwargs: object) -> None:
                calls.append(kwargs)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def request_raw(self, **kwargs: object) -> MSPFrame:
                calls.append(kwargs)
                return MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 1, b"ok")

        monkeypatch.setattr("msp_async.query.usb_port", lambda: "/dev/auto")
        assert await query_payload(1, client_factory=FakeClient) == b"ok"
        assert calls[0]["port"] == "/dev/auto"
        assert calls[1]["version"] is MSPVersion.V1

    asyncio.run(scenario())


def test_print_response_supports_decoded_hex_and_unknown_msp2() -> None:
    stream = io.StringIO()
    print_response(1, b"\x00\x01\x46", stream=stream)
    assert stream.getvalue() == "{'api_major': 1, 'api_minor': 70, 'protocol_version': 0}\n"

    stream = io.StringIO()
    print_response(1, b"\x00\xaa", hexadecimal=True, stream=stream)
    assert stream.getvalue() == "00 aa\n"

    stream = io.StringIO()
    print_response(0xFFFF, b"raw", stream=stream)
    assert stream.getvalue() == "{'payload': b'raw'}\n"


def test_parser_defaults_match_bft_query_cli() -> None:
    args = build_parser().parse_args(["MSP_STATUS", "/dev/test", "-p", "01 02"])
    assert args.command == 101
    assert args.port == "/dev/test"
    assert args.payload == b"\x01\x02"
    assert args.baud == 115200
    assert args.timeout == 2.0
    assert args.hex is False


def test_list_commands_without_opening_serial_port(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail_if_called() -> None:
        pytest.fail("listing commands should not start a serial query")

    monkeypatch.setattr("msp_async.query.usb_port", fail_if_called)
    main(["--list"])
    rows = [line.split(maxsplit=2) for line in capsys.readouterr().out.splitlines()]
    assert {name: int(number, 16) for name, number, _ in rows} == {
        name: member.value
        for enum in (MSPCmd, MSP2Cmd)
        for name, member in enum.__members__.items()
    }
    descriptions = {name: description for name, _, description in rows}
    assert descriptions["MSP_API_VERSION"] == "Get the MSP API version"
    assert descriptions["MSP2_GET_TEXT"] == "Get text"


@pytest.mark.parametrize("argv", [[], ["--list", "MSP_PROTOCOL_VERSION"]])
def test_main_rejects_invalid_command_usage(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2


def test_async_main_queries_and_prints_response() -> None:
    async def scenario() -> None:
        class FakeClient:
            def __init__(self, **kwargs: object) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def request_raw(self, **kwargs: object) -> MSPFrame:
                return MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 1, b"\x00\x01\x46")

        stream = io.StringIO()
        args = build_parser().parse_args(["MSP_API_VERSION", "/dev/test"])
        await async_main(args, client_factory=FakeClient, stream=stream)
        assert "'api_major': 1" in stream.getvalue()

    asyncio.run(scenario())
