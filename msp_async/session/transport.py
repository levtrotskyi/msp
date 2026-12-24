"""Byte-stream transport boundary for MSP sessions."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .exceptions import MSPConnectionError


@runtime_checkable
class MSPTransport(Protocol):
    """Minimal asynchronous byte-stream interface consumed by ``MSPClient``."""

    async def read(self, max_bytes: int) -> bytes: ...

    def write(self, data: bytes) -> None: ...

    async def drain(self) -> None: ...

    def close(self) -> None: ...

    async def wait_closed(self) -> None: ...


class SerialStreamTransport:
    """Adapter over streams returned by ``serial_asyncio``."""

    def __init__(self, reader: object, writer: object) -> None:
        self._reader = reader
        self._writer = writer

    async def read(self, max_bytes: int) -> bytes:
        return await self._reader.read(max_bytes)  # type: ignore[attr-defined,no-any-return]

    def write(self, data: bytes) -> None:
        self._writer.write(data)  # type: ignore[attr-defined]

    async def drain(self) -> None:
        await self._writer.drain()  # type: ignore[attr-defined]

    def close(self) -> None:
        self._writer.close()  # type: ignore[attr-defined]

    async def wait_closed(self) -> None:
        wait_closed = getattr(self._writer, "wait_closed", None)
        if wait_closed is not None:
            await wait_closed()

    def _serial(self) -> object:
        transport = getattr(self._writer, "transport", None)
        serial = getattr(transport, "serial", None)
        if serial is None:
            raise MSPConnectionError("serial transport does not expose its serial object")
        return serial

    @property
    def in_waiting(self) -> int:
        """Return the number of bytes buffered by the underlying serial port."""

        return int(getattr(self._serial(), "in_waiting", 0))

    def reset_input_buffer(self) -> None:
        """Discard bytes buffered by pyserial before session tasks start."""

        self._serial().reset_input_buffer()  # type: ignore[attr-defined]


async def open_serial_transport(port: str, baudrate: int) -> MSPTransport:
    """Open *port* using pyserial-asyncio, imported only when needed."""

    try:
        import serial_asyncio
    except ImportError as exc:  # pragma: no cover - depends on installation extras
        raise MSPConnectionError(
            "pyserial-asyncio is required to open a serial MSP connection"
        ) from exc

    try:
        reader, writer = await serial_asyncio.open_serial_connection(
            url=port,
            baudrate=baudrate,
        )
    except Exception as exc:
        raise MSPConnectionError(f"failed to open serial port {port!r}: {exc}") from exc
    return SerialStreamTransport(reader, writer)
