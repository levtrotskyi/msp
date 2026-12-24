import asyncio
from types import SimpleNamespace

import pytest

from msp_async.session.exceptions import MSPConnectionError
from msp_async.session.transport import SerialStreamTransport


def test_serial_transport_resets_pyserial_input_buffer() -> None:
    serial = SimpleNamespace(
        in_waiting=7,
        reset_input_buffer=lambda: setattr(serial, "reset", True),
    )
    serial.reset = False
    writer = SimpleNamespace(transport=SimpleNamespace(serial=serial))
    transport = SerialStreamTransport(SimpleNamespace(), writer)

    transport.reset_input_buffer()

    assert serial.reset
    assert transport.in_waiting == 7


def test_serial_transport_reports_unavailable_serial_object() -> None:
    transport = SerialStreamTransport(SimpleNamespace(), SimpleNamespace())
    with pytest.raises(MSPConnectionError, match="does not expose"):
        transport.reset_input_buffer()
    with pytest.raises(MSPConnectionError, match="does not expose"):
        _ = transport.in_waiting


def test_serial_transport_wait_closed_is_optional() -> None:
    async def scenario() -> None:
        transport = SerialStreamTransport(SimpleNamespace(), SimpleNamespace())
        await transport.wait_closed()

    asyncio.run(scenario())
