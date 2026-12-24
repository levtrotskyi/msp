import asyncio

import pytest

from msp_async.protocol import MSPDirection, MSPFrame, MSPVersion
from msp_async.session import (
    DuplicatePendingRequestError,
    PendingRequests,
    RequestKey,
    RequestQuarantinedError,
)


def test_correlates_by_version_command_and_reply_direction() -> None:
    async def scenario() -> None:
        pending = PendingRequests()
        key = RequestKey(MSPVersion.V2, 0x1001)
        future = pending.register(key)
        assert not pending.resolve(
            MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 0x1001, b"")
        )
        assert not pending.resolve(
            MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 0x1001, b"")
        )
        reply = MSPFrame(MSPVersion.V2, MSPDirection.ERROR, 0x1001, b"bad")
        assert pending.resolve(reply)
        assert await future == reply

    asyncio.run(scenario())


def test_rejects_duplicate_and_global_outstanding_requests() -> None:
    async def scenario() -> None:
        pending = PendingRequests(single_outstanding=True)
        first = RequestKey(MSPVersion.V1, 1)
        future = pending.register(first)
        with pytest.raises(DuplicatePendingRequestError):
            pending.register(first)
        with pytest.raises(DuplicatePendingRequestError, match="global"):
            pending.register(RequestKey(MSPVersion.V1, 2))
        pending.abandon(first, future, quarantine=False)

    asyncio.run(scenario())


def test_timeout_quarantine_expires_and_late_reply_is_unmatched() -> None:
    async def scenario() -> None:
        now = [10.0]
        pending = PendingRequests(quarantine_period=2.0, clock=lambda: now[0])
        key = RequestKey(MSPVersion.V1, 101)
        future = pending.register(key)
        pending.abandon(key, future, quarantine=True)
        assert pending.is_quarantined(key)
        late = MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 101, b"late")
        assert not pending.resolve(late)
        with pytest.raises(RequestQuarantinedError):
            pending.register(key)
        now[0] = 12.0
        new_future = pending.register(key)
        pending.abandon(key, new_future, quarantine=False)

    asyncio.run(scenario())

