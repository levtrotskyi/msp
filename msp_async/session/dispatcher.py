"""Generic frame dispatch for replies, requests, and subscriptions."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from msp_async.protocol import MSPDirection, MSPFrame, MSPVersion

from .exceptions import HandlerRegistrationError
from .pending import PendingRequests, RequestKey

logger = logging.getLogger(__name__)

FrameCallback = Callable[[MSPFrame], object]
ReplySender = Callable[[MSPFrame], Awaitable[None]]


class UnknownRequestPolicy(str, Enum):
    IGNORE = "ignore"
    ERROR = "error"
    FALLBACK = "fallback"


@dataclass(frozen=True, slots=True)
class MSPHandlerResult:
    payload: bytes = b""
    is_error: bool = False
    send_reply: bool = True
    version: MSPVersion | None = None
    command: int | None = None
    flags: int | None = None


@dataclass(frozen=True, slots=True)
class _HandlerKey:
    command: int
    version: MSPVersion | None


class FrameDispatcher:
    """Route generic frames without interpreting their payloads."""

    def __init__(
        self,
        pending: PendingRequests,
        send_reply: ReplySender,
        *,
        unknown_request_policy: UnknownRequestPolicy = UnknownRequestPolicy.IGNORE,
        diagnostic_bytes_limit: int = 64,
    ) -> None:
        self._pending = pending
        self._send_reply = send_reply
        self.unknown_request_policy = UnknownRequestPolicy(unknown_request_policy)
        if diagnostic_bytes_limit < 0:
            raise ValueError("diagnostic_bytes_limit must be non-negative")
        self._diagnostic_bytes_limit = diagnostic_bytes_limit
        self._handlers: dict[_HandlerKey, FrameCallback] = {}
        self._fallback_handler: FrameCallback | None = None
        self._subscribers: dict[int, set[FrameCallback]] = {}
        self._all_subscribers: set[FrameCallback] = set()
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def active_callback_count(self) -> int:
        return len(self._tasks)

    def register_request_handler(
        self,
        command: int,
        callback: FrameCallback,
        *,
        version: MSPVersion | None = None,
        replace: bool = False,
    ) -> None:
        key = _HandlerKey(command, version)
        if key in self._handlers and not replace:
            raise HandlerRegistrationError(f"handler already registered for {key}")
        self._handlers[key] = callback

    def unregister_request_handler(
        self, command: int, *, version: MSPVersion | None = None
    ) -> None:
        self._handlers.pop(_HandlerKey(command, version), None)

    def register_fallback_handler(self, callback: FrameCallback | None) -> None:
        self._fallback_handler = callback

    def subscribe(self, command: int, callback: FrameCallback) -> Callable[[], None]:
        callbacks = self._subscribers.setdefault(command, set())
        callbacks.add(callback)

        def unsubscribe() -> None:
            callbacks.discard(callback)
            if not callbacks:
                self._subscribers.pop(command, None)

        return unsubscribe

    def subscribe_all(self, callback: FrameCallback) -> Callable[[], None]:
        self._all_subscribers.add(callback)
        return lambda: self._all_subscribers.discard(callback)

    def dispatch(self, frame: MSPFrame) -> bool:
        """Dispatch *frame* immediately; return whether it matched a request."""

        matched = self._pending.resolve(frame)
        subscribers = self._subscribers.get(frame.command, set()) | self._all_subscribers
        for callback in subscribers:
            self._spawn(self._notify(callback, frame), "MSP subscriber")

        if frame.direction is MSPDirection.REQUEST:
            callback = self._handlers.get(_HandlerKey(frame.command, frame.version))
            if callback is None:
                callback = self._handlers.get(_HandlerKey(frame.command, None))
            if callback is not None:
                self._spawn(self._handle_request(callback, frame), "MSP request handler")
            elif self.unknown_request_policy is UnknownRequestPolicy.FALLBACK and self._fallback_handler:
                self._spawn(
                    self._handle_request(self._fallback_handler, frame),
                    "MSP fallback handler",
                )
            elif self.unknown_request_policy is UnknownRequestPolicy.ERROR:
                reply = MSPFrame(
                    frame.version,
                    MSPDirection.ERROR,
                    frame.command,
                    b"",
                    frame.flags,
                )
                self._spawn(self._send_reply(reply), "MSP unknown-request reply")
            elif not subscribers:
                logger.info(
                    "ignored unhandled %s", _frame_summary(frame, self._diagnostic_bytes_limit)
                )
        elif not matched and not subscribers:
            key = RequestKey(frame.version, frame.command)
            classification = (
                "late" if self._pending.is_quarantined(key) else "unmatched"
            )
            logger.info(
                "%s %s",
                classification,
                _frame_summary(frame, self._diagnostic_bytes_limit),
            )
        return matched

    async def shutdown(self, *, cancel: bool = True) -> None:
        tasks = tuple(self._tasks)
        if cancel:
            for task in tasks:
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._handlers.clear()
        self._fallback_handler = None
        self._subscribers.clear()
        self._all_subscribers.clear()

    async def _notify(self, callback: FrameCallback, frame: MSPFrame) -> None:
        await _invoke_callback(callback, frame)

    async def _handle_request(self, callback: FrameCallback, request: MSPFrame) -> None:
        try:
            value = await _invoke_callback(callback, request)
            result = _normalize_handler_result(value)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("MSP request handler failed for command %d", request.command)
            result = MSPHandlerResult(is_error=True)
        if not result.send_reply:
            return
        reply = MSPFrame(
            version=result.version or request.version,
            direction=MSPDirection.ERROR if result.is_error else MSPDirection.REPLY,
            command=request.command if result.command is None else result.command,
            payload=result.payload,
            flags=request.flags if result.flags is None else result.flags,
        )
        await self._send_reply(reply)

    def _spawn(self, awaitable: Awaitable[None], label: str) -> None:
        task = asyncio.create_task(awaitable, name=label)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(
                "%s failed",
                task.get_name(),
                exc_info=(type(error), error, error.__traceback__),
            )


async def _invoke_callback(callback: FrameCallback, frame: MSPFrame) -> Any:
    if inspect.iscoroutinefunction(callback):
        return await callback(frame)
    result = await asyncio.to_thread(callback, frame)
    if inspect.isawaitable(result):
        return await result
    return result


def _normalize_handler_result(value: object) -> MSPHandlerResult:
    if isinstance(value, MSPHandlerResult):
        return value
    if isinstance(value, bytes):
        return MSPHandlerResult(payload=value)
    if value is None:
        return MSPHandlerResult(send_reply=False)
    raise TypeError("request handler must return bytes, MSPHandlerResult, or None")


def _frame_summary(frame: MSPFrame, limit: int) -> str:
    payload = frame.payload[:limit]
    suffix = "..." if len(frame.payload) > limit else ""
    return (
        f"MSP v{frame.version.value} {frame.direction.value} command={frame.command} "
        f"flags={frame.flags} payload={payload.hex()}{suffix} "
        f"length={len(frame.payload)}"
    )
