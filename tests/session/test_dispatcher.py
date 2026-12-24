import asyncio

from msp_async.protocol import MSPDirection, MSPFrame, MSPVersion
from msp_async.session import (
    FrameDispatcher,
    MSPHandlerResult,
    PendingRequests,
    UnknownRequestPolicy,
)


def test_handler_plain_bytes_and_overrides_generate_replies() -> None:
    async def scenario() -> None:
        replies: list[MSPFrame] = []

        async def send(frame: MSPFrame) -> None:
            replies.append(frame)

        dispatcher = FrameDispatcher(PendingRequests(), send)
        async def successful(frame: MSPFrame) -> bytes:
            return b"ok"

        async def overridden(frame: MSPFrame) -> MSPHandlerResult:
            return MSPHandlerResult(b"no", is_error=True, command=3, flags=9)

        dispatcher.register_request_handler(1, successful)
        dispatcher.register_request_handler(
            2,
            overridden,
            version=MSPVersion.V2,
        )
        dispatcher.dispatch(MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b""))
        dispatcher.dispatch(MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 2, b"", 4))
        await dispatcher.shutdown(cancel=False)
        assert replies == [
            MSPFrame(MSPVersion.V1, MSPDirection.REPLY, 1, b"ok"),
            MSPFrame(MSPVersion.V2, MSPDirection.ERROR, 3, b"no", 9),
        ]

    asyncio.run(scenario())


def test_unknown_error_policy_and_subscriptions_observe_frames() -> None:
    async def scenario() -> None:
        replies: list[MSPFrame] = []
        observed: list[MSPFrame] = []

        async def send(frame: MSPFrame) -> None:
            replies.append(frame)

        async def observe(frame: MSPFrame) -> None:
            observed.append(frame)

        dispatcher = FrameDispatcher(
            PendingRequests(), send, unknown_request_policy=UnknownRequestPolicy.ERROR
        )
        unsubscribe = dispatcher.subscribe_all(observe)
        request = MSPFrame(MSPVersion.V2, MSPDirection.REQUEST, 55, b"x", 7)
        dispatcher.dispatch(request)
        await dispatcher.shutdown(cancel=False)
        assert observed == [request]
        assert replies == [MSPFrame(MSPVersion.V2, MSPDirection.ERROR, 55, b"", 7)]
        unsubscribe()

    asyncio.run(scenario())


def test_slow_async_handler_does_not_hold_dispatch() -> None:
    async def scenario() -> None:
        release = asyncio.Event()
        replies: list[MSPFrame] = []

        async def handler(frame: MSPFrame) -> bytes:
            await release.wait()
            return b"done"

        async def send(frame: MSPFrame) -> None:
            replies.append(frame)

        dispatcher = FrameDispatcher(PendingRequests(), send)
        dispatcher.register_request_handler(1, handler)
        dispatcher.dispatch(MSPFrame(MSPVersion.V1, MSPDirection.REQUEST, 1, b""))
        assert dispatcher.active_callback_count == 1
        release.set()
        await dispatcher.shutdown(cancel=False)
        assert replies[0].payload == b"done"

    asyncio.run(scenario())
