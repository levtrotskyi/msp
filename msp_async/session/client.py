"""Full-duplex asynchronous MSP client."""

from __future__ import annotations

import asyncio
import itertools
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Callable

from msp_async.protocol import (
    DEFAULT_MAX_PAYLOAD_SIZE,
    MSPDirection,
    MSPFrame,
    MSPProtocolBackend,
    MSPVersion,
    PurePythonMSPBackend,
)

from .dispatcher import (
    FrameCallback,
    FrameDispatcher,
    MSPHandlerResult,
    UnknownRequestPolicy,
)
from .exceptions import (
    DuplicatePendingRequestError,
    MSPConnectionError,
    MSPNotConnectedError,
    MSPRequestTimeoutError,
    MSPRemoteError,
    RequestQuarantinedError,
    TXQueueFullError,
)
from .pending import PendingRequests, RequestKey
from .transport import MSPTransport, open_serial_transport

logger = logging.getLogger(__name__)


class TXPriority(IntEnum):
    REPLY = 0
    NORMAL = 10
    POLLING = 20


@dataclass(order=True, slots=True)
class _TXItem:
    priority: int
    sequence: int
    data: bytes = field(compare=False)


@dataclass(frozen=True, slots=True)
class PollingRequest:
    command: int
    payload: bytes = b""
    version: MSPVersion = MSPVersion.V1
    flags: int = 0


@dataclass(frozen=True, slots=True)
class PollingPolicy:
    interval: float = 1.0
    timeout: float = 1.0
    skip_if_pending: bool = True
    continue_after_timeout: bool = True
    spacing: float = 0.0

    def __post_init__(self) -> None:
        if self.interval < 0 or self.timeout <= 0 or self.spacing < 0:
            raise ValueError("polling interval/spacing must be non-negative and timeout positive")


class MSPClient:
    """Concurrent generic MSP session over serial or an injected transport.

    TX uses a bounded priority queue and one writer. Producers block when the
    queue is full unless ``send_frame(..., block=False)`` is requested. Handler
    replies have priority over normal requests, which have priority over polls.
    """

    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 115200,
        *,
        transport: MSPTransport | None = None,
        max_payload_size: int = DEFAULT_MAX_PAYLOAD_SIZE,
        tx_queue_maxsize: int = 100,
        read_size: int = 4096,
        single_outstanding_request: bool = False,
        late_reply_quarantine: float = 1.0,
        unknown_request_policy: UnknownRequestPolicy = UnknownRequestPolicy.IGNORE,
        protocol_backend: MSPProtocolBackend | None = None,
        diagnostic_bytes_limit: int = 64,
        reset_input_buffer_on_connect: bool = False,
    ) -> None:
        if transport is None and not port:
            raise ValueError("port is required when no transport is supplied")
        if tx_queue_maxsize <= 0:
            raise ValueError("tx_queue_maxsize must be positive")
        if read_size <= 0:
            raise ValueError("read_size must be positive")
        if diagnostic_bytes_limit < 0:
            raise ValueError("diagnostic_bytes_limit must be non-negative")
        self.port = port
        self.baudrate = baudrate
        self._provided_transport = transport
        self._transport: MSPTransport | None = None
        self._protocol_backend = protocol_backend or PurePythonMSPBackend(
            max_payload_size
        )
        self._read_size = read_size
        self._diagnostic_bytes_limit = diagnostic_bytes_limit
        self._reset_input_buffer_on_connect = reset_input_buffer_on_connect
        self._tx_queue: asyncio.PriorityQueue[_TXItem] = asyncio.PriorityQueue(
            tx_queue_maxsize
        )
        self._sequence = itertools.count()
        self._pending = PendingRequests(
            single_outstanding=single_outstanding_request,
            quarantine_period=late_reply_quarantine,
        )
        self._dispatcher = FrameDispatcher(
            self._pending,
            self._send_reply,
            unknown_request_policy=unknown_request_policy,
            diagnostic_bytes_limit=diagnostic_bytes_limit,
        )
        self._reader_task: asyncio.Task[None] | None = None
        self._writer_task: asyncio.Task[None] | None = None
        self._polling_tasks: set[asyncio.Task[None]] = set()
        self._connected = False
        self._closing = False
        self._connection_error: MSPConnectionError | None = None

    @property
    def connected(self) -> bool:
        return self._connected

    async def __aenter__(self) -> MSPClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()

    async def connect(self) -> None:
        if self._connected:
            return
        if self._closing:
            raise MSPConnectionError("client is closing")
        reset_backend = getattr(self._protocol_backend, "reset", None)
        if reset_backend is not None:
            reset_backend()
        self._connection_error = None
        if self._provided_transport is not None:
            self._transport = self._provided_transport
        else:
            assert self.port is not None
            self._transport = await open_serial_transport(self.port, self.baudrate)
        if self._reset_input_buffer_on_connect:
            reset_input_buffer = getattr(self._transport, "reset_input_buffer", None)
            if reset_input_buffer is not None:
                reset_input_buffer()
        self._connected = True
        self._reader_task = asyncio.create_task(self._reader_loop(), name="MSP reader")
        self._writer_task = asyncio.create_task(self._writer_loop(), name="MSP writer")
        logger.debug("MSP client connected to %r at %d baud", self.port, self.baudrate)

    async def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._connected = False
        tasks = [task for task in (self._reader_task, self._writer_task) if task]
        polling = tuple(self._polling_tasks)
        for task in (*tasks, *polling):
            task.cancel()
        await self._dispatcher.shutdown(cancel=True)
        if tasks or polling:
            await asyncio.gather(*tasks, *polling, return_exceptions=True)
        self._polling_tasks.clear()
        error = MSPConnectionError("MSP client closed")
        self._pending.fail_all(error)
        self._fail_queued_transmissions()
        transport = self._transport
        self._transport = None
        if transport is not None:
            transport.close()
            try:
                await transport.wait_closed()
            except Exception:
                logger.debug("transport wait_closed failed", exc_info=True)
        self._reader_task = None
        self._writer_task = None
        self._closing = False
        logger.debug("MSP client closed")

    async def request_raw(
        self,
        command: int,
        payload: bytes = b"",
        version: MSPVersion = MSPVersion.V1,
        timeout: float = 1.0,
        *,
        flags: int = 0,
    ) -> MSPFrame:
        """Send opaque request bytes and await a generically correlated frame."""

        if timeout <= 0:
            raise ValueError("timeout must be positive")
        try:
            frame = await asyncio.wait_for(
                self._request_raw(command, payload, version, flags, TXPriority.NORMAL),
                timeout,
            )
        except asyncio.TimeoutError as exc:
            logger.info(
                "MSP v%d command %d timed out after %.3fs",
                version.value,
                command,
                timeout,
            )
            raise MSPRequestTimeoutError(
                f"MSP {version.value} command {command} timed out after {timeout}s"
            ) from exc
        if frame.direction is MSPDirection.ERROR:
            raise MSPRemoteError(frame)
        return frame

    async def send_frame(
        self,
        frame: MSPFrame,
        *,
        priority: TXPriority = TXPriority.NORMAL,
        block: bool = True,
    ) -> None:
        """Queue a generic frame, with explicit blocking or overflow behavior."""

        self._ensure_connected()
        data = self._protocol_backend.encode(frame)
        item = _TXItem(int(priority), next(self._sequence), data)
        if block:
            if self._tx_queue.full():
                logger.debug("waiting for capacity in the MSP TX queue")
            await self._tx_queue.put(item)
        else:
            try:
                self._tx_queue.put_nowait(item)
            except asyncio.QueueFull as exc:
                raise TXQueueFullError("MSP TX queue is full") from exc

    def register_request_handler(
        self,
        command: int,
        callback: FrameCallback,
        *,
        version: MSPVersion | None = None,
        replace: bool = False,
    ) -> None:
        self._dispatcher.register_request_handler(
            command, callback, version=version, replace=replace
        )

    def unregister_request_handler(
        self, command: int, *, version: MSPVersion | None = None
    ) -> None:
        self._dispatcher.unregister_request_handler(command, version=version)

    def register_fallback_handler(self, callback: FrameCallback | None) -> None:
        self._dispatcher.register_fallback_handler(callback)

    def subscribe(self, command: int, callback: FrameCallback) -> Callable[[], None]:
        return self._dispatcher.subscribe(command, callback)

    def subscribe_all(self, callback: FrameCallback) -> Callable[[], None]:
        return self._dispatcher.subscribe_all(callback)

    def start_polling(
        self,
        requests: Iterable[PollingRequest],
        *,
        policy: PollingPolicy = PollingPolicy(),
    ) -> asyncio.Task[None]:
        """Start a low-priority periodic request cycle and return its task."""

        self._ensure_connected()
        request_cycle = tuple(requests)
        if not request_cycle:
            raise ValueError("at least one polling request is required")
        task = asyncio.create_task(
            self._poll_loop(request_cycle, policy), name="MSP polling cycle"
        )
        self._polling_tasks.add(task)
        task.add_done_callback(self._polling_tasks.discard)
        return task

    async def _request_raw(
        self,
        command: int,
        payload: bytes,
        version: MSPVersion,
        flags: int,
        priority: TXPriority,
    ) -> MSPFrame:
        self._ensure_connected()
        key = RequestKey(version, command)
        future = self._pending.register(key)
        enqueued = False
        try:
            frame = MSPFrame(version, MSPDirection.REQUEST, command, payload, flags)
            await self.send_frame(frame, priority=priority)
            enqueued = True
            return await asyncio.shield(future)
        finally:
            self._pending.abandon(key, future, quarantine=enqueued)

    async def _send_reply(self, frame: MSPFrame) -> None:
        await self.send_frame(frame, priority=TXPriority.REPLY)

    async def _reader_loop(self) -> None:
        assert self._transport is not None
        try:
            while True:
                data = await self._transport.read(self._read_size)
                if not data:
                    raise MSPConnectionError("MSP transport reached end of stream")
                logger.debug("MSP RX bytes: %s", self._format_bytes(data))
                for frame in self._protocol_backend.feed(data):
                    logger.debug(
                        "parsed MSP v%d %s command=%d payload=%s",
                        frame.version.value,
                        frame.direction.value,
                        frame.command,
                        self._format_bytes(frame.payload),
                    )
                    self._dispatcher.dispatch(frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error = (
                exc
                if isinstance(exc, MSPConnectionError)
                else MSPConnectionError(str(exc))
            )
            self._background_failed(error)

    async def _writer_loop(self) -> None:
        assert self._transport is not None
        try:
            while True:
                item = await self._tx_queue.get()
                try:
                    logger.debug("MSP TX bytes: %s", self._format_bytes(item.data))
                    self._transport.write(item.data)
                    await self._transport.drain()
                finally:
                    self._tx_queue.task_done()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error = (
                exc
                if isinstance(exc, MSPConnectionError)
                else MSPConnectionError(str(exc))
            )
            self._background_failed(error)

    def _background_failed(self, error: MSPConnectionError) -> None:
        if self._connection_error is None:
            self._connection_error = error
        logger.warning("MSP transport failed: %s", error)
        self._connected = False
        self._pending.fail_all(error)
        current = asyncio.current_task()
        for task in (self._reader_task, self._writer_task):
            if task is not None and task is not current:
                task.cancel()

    def _ensure_connected(self) -> None:
        if self._connection_error is not None:
            raise self._connection_error
        if not self._connected or self._transport is None:
            raise MSPNotConnectedError("MSP client is not connected")

    def _fail_queued_transmissions(self) -> None:
        while True:
            try:
                self._tx_queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            else:
                self._tx_queue.task_done()

    def _format_bytes(self, data: bytes) -> str:
        shown = data[: self._diagnostic_bytes_limit]
        suffix = "..." if len(data) > self._diagnostic_bytes_limit else ""
        return f"{shown.hex()}{suffix} ({len(data)} bytes)"

    async def _poll_loop(
        self, requests: tuple[PollingRequest, ...], policy: PollingPolicy
    ) -> None:
        while True:
            for index, request in enumerate(requests):
                key = RequestKey(request.version, request.command)
                if not (policy.skip_if_pending and self._pending.contains(key)):
                    try:
                        await asyncio.wait_for(
                            self._request_raw(
                                request.command,
                                request.payload,
                                request.version,
                                request.flags,
                                TXPriority.POLLING,
                            ),
                            policy.timeout,
                        )
                    except (asyncio.TimeoutError, MSPRequestTimeoutError):
                        if not policy.continue_after_timeout:
                            raise MSPRequestTimeoutError(
                                f"polling command {request.command} timed out"
                            )
                    except (DuplicatePendingRequestError, RequestQuarantinedError):
                        if not policy.skip_if_pending:
                            raise
                if policy.spacing and index != len(requests) - 1:
                    await asyncio.sleep(policy.spacing)
            await asyncio.sleep(policy.interval)
