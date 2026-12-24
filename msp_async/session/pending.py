"""Correlation state for outgoing MSP requests."""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass

from msp_async.protocol import MSPDirection, MSPFrame, MSPVersion

from .exceptions import DuplicatePendingRequestError, RequestQuarantinedError


@dataclass(frozen=True, slots=True)
class RequestKey:
    """Fields available for reply correlation in transaction-ID-free MSP."""

    version: MSPVersion
    command: int


class PendingRequests:
    """Track pending requests and quarantine ambiguous timed-out keys."""

    def __init__(
        self,
        *,
        single_outstanding: bool = False,
        quarantine_period: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if quarantine_period < 0:
            raise ValueError("quarantine_period must be non-negative")
        self.single_outstanding = single_outstanding
        self.quarantine_period = quarantine_period
        self._clock = clock
        self._pending: dict[RequestKey, asyncio.Future[MSPFrame]] = {}
        self._quarantined_until: dict[RequestKey, float] = {}

    def __len__(self) -> int:
        return len(self._pending)

    def contains(self, key: RequestKey) -> bool:
        return key in self._pending

    def register(self, key: RequestKey) -> asyncio.Future[MSPFrame]:
        self._expire_quarantines()
        if key in self._pending:
            raise DuplicatePendingRequestError(
                f"a request for MSP {key.version.value} command {key.command} is already pending"
            )
        if self.single_outstanding and self._pending:
            raise DuplicatePendingRequestError("global single-outstanding-request mode is active")
        until = self._quarantined_until.get(key)
        if until is not None:
            raise RequestQuarantinedError(
                f"MSP {key.version.value} command {key.command} is quarantined for "
                f"another {max(0.0, until - self._clock()):.3f}s"
            )
        future = asyncio.get_running_loop().create_future()
        self._pending[key] = future
        return future

    def resolve(self, frame: MSPFrame) -> bool:
        """Resolve a matching reply/error future and return whether it matched."""

        if frame.direction not in (MSPDirection.REPLY, MSPDirection.ERROR):
            return False
        key = RequestKey(frame.version, frame.command)
        future = self._pending.pop(key, None)
        if future is None:
            return False
        if not future.done():
            future.set_result(frame)
        return True

    def abandon(
        self,
        key: RequestKey,
        future: asyncio.Future[MSPFrame],
        *,
        quarantine: bool,
    ) -> None:
        """Remove one exact registration and optionally protect its key."""

        if self._pending.get(key) is not future:
            return
        del self._pending[key]
        if not future.done():
            future.cancel()
        if quarantine and self.quarantine_period:
            self._quarantined_until[key] = self._clock() + self.quarantine_period

    def fail_all(self, error: BaseException) -> None:
        pending = tuple(self._pending.values())
        self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(error)

    def is_quarantined(self, key: RequestKey) -> bool:
        self._expire_quarantines()
        return key in self._quarantined_until

    def _expire_quarantines(self) -> None:
        now = self._clock()
        expired = [key for key, until in self._quarantined_until.items() if until <= now]
        for key in expired:
            del self._quarantined_until[key]

